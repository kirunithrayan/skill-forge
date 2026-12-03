"""FastAPI SSE bridge exposing the Skill Forge pipeline to the dashboard.

Wraps a SkillForgeMCPServer so the frontend can watch the LangGraph
orchestrator run stage-by-stage over Server-Sent Events, inspect and
approve forged skills (the HITL gate), and unload them live.
"""

import os
import uuid

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import EventSourceResponse
from pydantic import BaseModel
from starlette.concurrency import iterate_in_threadpool

from mcp_server.server import SkillForgeMCPServer
from orchestrator.graph import build_skill_forge_graph
from skill_registry.memory import SkillRecord, SkillRegistry

ALLOWED_ORIGINS = ["http://localhost:5173", "http://127.0.0.1:5173"]

# SKILL_FORGE_ARCHITECT=offline swaps Gemini for the benchmark's deterministic
# DryRunArchitect (no network, no API key). Everything else -- AST gate, Docker
# sandbox, Qdrant memory, hot-load -- still runs for real. It only knows the
# benchmark task descriptions in benchmarks/tasks.json.
ARCHITECT_MODE = os.environ.get("SKILL_FORGE_ARCHITECT", "gemini").lower()


def _default_server() -> SkillForgeMCPServer:
    if ARCHITECT_MODE == "offline":
        from benchmarks.eval_suite import DryRunArchitect

        # Separate memory so offline-built skills never mix with live Gemini ones.
        return SkillForgeMCPServer(
            SkillRegistry("qdrant_storage_offline"), architect=DryRunArchitect()
        )
    return SkillForgeMCPServer(SkillRegistry())


class ForgeRequest(BaseModel):
    task_description: str


def _skill_payload(server: SkillForgeMCPServer, record: SkillRecord) -> dict:
    return {
        "tool_name": record.tool_name,
        "description": record.description,
        "capability_lease": record.capability_lease,
        "approved": record.approved,
        "usage_count": record.usage_count,
        "source_code": record.source_code,
        "live": server.is_live(record.tool_name),
    }


def _find_skill(server: SkillForgeMCPServer, tool_name: str) -> SkillRecord | None:
    return next(
        (s for s in server.registry.list_skills() if s.tool_name == tool_name), None
    )


def create_app(server: SkillForgeMCPServer | None = None) -> FastAPI:
    if server is None:
        server = _default_server()
        server.sync_from_registry()

    app = FastAPI(title="Skill Forge API")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=ALLOWED_ORIGINS,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/api/health")
    def health() -> dict:
        return {"status": "ok", "architect": ARCHITECT_MODE}

    @app.get("/api/skills")
    def list_skills() -> list[dict]:
        return [_skill_payload(server, record) for record in server.registry.list_skills()]

    @app.post("/api/skills/{tool_name}/approve")
    def approve_skill(tool_name: str) -> dict:
        approved = server.registry.approve_skill(tool_name)
        if not approved:
            raise HTTPException(status_code=404, detail=f"Skill '{tool_name}' not found")

        record = _find_skill(server, tool_name)
        server.hot_load_skill(record)
        return _skill_payload(server, record)

    @app.delete("/api/skills/{tool_name}")
    def delete_skill(tool_name: str) -> dict:
        unloaded = server.unload_skill(tool_name)
        return {"tool_name": tool_name, "unloaded": unloaded}

    @app.post("/api/forge/stream", response_class=EventSourceResponse)
    async def forge_stream(req: ForgeRequest):
        compiled = build_skill_forge_graph(server.registry, server.architect)
        initial_state = {
            "task_description": req.task_description,
            "execution_mode": "pending",
            "matched_skill": None,
            "attempt": 1,
            "max_attempts": 3,
            "bundle": None,
            "audit_result": None,
            "sandbox_result": None,
            "error_feedback": None,
            "status": "running",
            "registered_skill": None,
        }
        current_state = dict(initial_state)
        thread_id = str(uuid.uuid4())

        try:
            # The graph is synchronous (LLM call, Docker run). Step it in a worker
            # thread so the event loop keeps serving /api/skills etc. mid-forge.
            updates = compiled.stream(
                initial_state,
                config={"configurable": {"thread_id": thread_id}},
                stream_mode="updates",
            )
            async for update in iterate_in_threadpool(updates):
                for node_name, partial in update.items():
                    current_state.update(partial)
                    yield {
                        "type": "stage",
                        "node": node_name,
                        "execution_mode": current_state.get("execution_mode"),
                        "attempt": current_state.get("attempt"),
                        "error_feedback": current_state.get("error_feedback"),
                    }

            skill = current_state.get("registered_skill") or current_state.get("matched_skill")
            loaded = False
            tool_name = None
            if current_state.get("status") == "succeeded" and skill is not None:
                server.hot_load_skill(skill)
                loaded = True
                tool_name = skill.tool_name
        except Exception as exc:
            current_state["status"] = "failed"
            current_state["error_feedback"] = f"Unexpected error: {exc}"
            skill = None
            loaded = False
            tool_name = None

        yield {
            "type": "done",
            "status": current_state.get("status"),
            "execution_mode": current_state.get("execution_mode"),
            "tool_name": tool_name,
            "attempt": current_state.get("attempt"),
            "loaded": loaded,
            "error_feedback": current_state.get("error_feedback"),
        }

    return app


app = create_app()
