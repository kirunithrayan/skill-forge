"""FastAPI SSE bridge exposing the Skill Forge pipeline to the dashboard.

Wraps a SkillForgeMCPServer so the frontend can watch the LangGraph
orchestrator run stage-by-stage over Server-Sent Events, inspect and
approve forged skills (the HITL gate), and unload them live.
"""

import os
import uuid
from typing import Annotated, Iterator

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import EventSourceResponse
from pydantic import BaseModel, StringConstraints
from starlette.concurrency import iterate_in_threadpool

from mcp_server.server import SkillForgeMCPServer
from orchestrator.graph import new_run, run_config
from skill_registry.memory import SkillRecord, SkillRegistry

ALLOWED_ORIGINS = ["http://localhost:5173", "http://127.0.0.1:5173"]

# SKILL_FORGE_ARCHITECT=offline swaps Gemini for the benchmark's deterministic
# DryRunArchitect (no network, no API key). Everything else -- AST gate, Docker
# sandbox, Qdrant memory, hot-load -- still runs for real. It only knows the
# benchmark task descriptions in benchmarks/tasks.json.
ARCHITECT_MODE = os.environ.get("SKILL_FORGE_ARCHITECT", "gemini").strip().lower()


def _default_server() -> SkillForgeMCPServer:
    if ARCHITECT_MODE == "offline":
        from benchmarks.dry_run_architect import DryRunArchitect

        # Separate memory so offline-built skills never mix with live Gemini ones.
        return SkillForgeMCPServer(
            SkillRegistry("qdrant_storage_offline"), architect=DryRunArchitect()
        )
    if ARCHITECT_MODE == "gemini":
        return SkillForgeMCPServer(SkillRegistry())
    raise ValueError(f"SKILL_FORGE_ARCHITECT must be 'gemini' or 'offline', not '{ARCHITECT_MODE}'")


class ForgeRequest(BaseModel):
    task_description: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)
    ]
    force_new: bool = False  # build a new tool even if a saved one matches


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


def _forge_events(server: SkillForgeMCPServer, req: ForgeRequest) -> Iterator[dict]:
    """Run the pipeline and describe every step of it as an event for the dashboard."""
    state = new_run(req.task_description, force_new=req.force_new)
    skill, loaded = None, False
    try:
        # "tasks" announces a stage before it runs, "updates" reports what it changed.
        for kind, chunk in server.build_graph().stream(
            state, config=run_config(str(uuid.uuid4())), stream_mode=["tasks", "updates"]
        ):
            if kind == "tasks":
                if "input" in chunk and chunk["name"] != "fail":
                    yield {
                        "type": "stage_started",
                        "node": chunk["name"],
                        "attempt": state["attempt"],
                        "max_attempts": state["max_attempts"],
                    }
                continue

            for node, changes in chunk.items():
                attempt = state["attempt"]  # a failed stage already counts up to the next one
                state = {**state, **changes}
                yield {
                    "type": "stage",
                    "node": node,
                    "execution_mode": state["execution_mode"],
                    "attempt": attempt,
                    "max_attempts": state["max_attempts"],
                    "error_feedback": state["error_feedback"],
                }

        if state["status"] == "succeeded":
            skill = state["registered_skill"] or state["matched_skill"]
            if not server.is_live(skill.tool_name):  # a reused skill may have been unloaded
                server.hot_load_skill(skill)
            loaded = True
    except Exception as exc:
        state = {**state, "status": "failed", "error_feedback": f"Unexpected error: {exc}"}

    yield {
        "type": "done",
        "status": state["status"],
        "execution_mode": state["execution_mode"],
        "tool_name": skill.tool_name if loaded else None,
        "match_score": state["match_score"],
        "attempt": state["attempt"],
        "max_attempts": state["max_attempts"],
        "loaded": loaded,
        "error_feedback": state["error_feedback"],
    }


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
        record = server.registry.get_skill(tool_name)
        if record is None:
            raise HTTPException(status_code=404, detail=f"Skill '{tool_name}' not found")
        try:
            server.hot_load_skill(record)
        except Exception as exc:
            raise HTTPException(status_code=409, detail=f"'{tool_name}' cannot be loaded: {exc}") from exc
        server.registry.approve_skill(tool_name)
        return _skill_payload(server, server.registry.get_skill(tool_name))

    @app.delete("/api/skills/{tool_name}")
    def delete_skill(tool_name: str) -> dict:
        unloaded = server.unload_skill(tool_name)
        return {"tool_name": tool_name, "unloaded": unloaded}

    @app.post("/api/forge/stream", response_class=EventSourceResponse)
    async def forge_stream(req: ForgeRequest):
        # The graph is synchronous (LLM call, Docker run). Step it in a worker
        # thread so the event loop keeps serving /api/skills etc. mid-forge.
        async for event in iterate_in_threadpool(_forge_events(server, req)):
            yield event

    return app


def __getattr__(name: str) -> FastAPI:
    """Build `app` when uvicorn asks for it (api.app:app), not when a test imports this file.

    Opening the real skill memory locks it, so a plain import must not do that.
    """
    if name != "app":
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    globals()["app"] = create_app()
    return globals()["app"]
