"""Lightweight JSONL execution tracing for the Skill Forge orchestrator.

Writes one structured record per pipeline stage to a local JSONL file —
no external collector, SDK, or running server required. If an OTEL or
Phoenix collector endpoint is configured in the environment, logs that
an external sink is available as a future export hook; TraceRecorder
itself never depends on those packages or reaches the network.
"""

import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

DEFAULT_TRACE_PATH = "benchmarks/traces.jsonl"


def external_collector_hint() -> str | None:
    otlp = os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT")
    phoenix = os.environ.get("PHOENIX_COLLECTOR_ENDPOINT")
    if otlp:
        return f"OTEL_EXPORTER_OTLP_ENDPOINT={otlp}"
    if phoenix:
        return f"PHOENIX_COLLECTOR_ENDPOINT={phoenix}"
    return None


class TraceRecorder:
    def __init__(self, output_path: str | Path = DEFAULT_TRACE_PATH, trace_id: str = "default") -> None:
        self.output_path = Path(output_path)
        self.output_path.parent.mkdir(parents=True, exist_ok=True)
        self.trace_id = trace_id

        hint = external_collector_hint()
        if hint:
            logger.info(
                "External trace collector configured (%s) — local JSONL tracing to %s "
                "still runs independently; wiring an OTEL/Phoenix exporter is a future hook, "
                "not performed by TraceRecorder.",
                hint,
                self.output_path,
            )

    def record(
        self,
        task_id: str,
        stage: str,
        execution_mode: str | None = None,
        attempt: int = 1,
        duration_ms: float = 0.0,
        input_tokens: int = 0,
        output_tokens: int = 0,
        status: str = "running",
        error_feedback: str | None = None,
    ) -> dict[str, Any]:
        entry = {
            "trace_id": self.trace_id,
            "task_id": task_id,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "stage": stage,
            "execution_mode": execution_mode,
            "attempt": attempt,
            "duration_ms": duration_ms,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "status": status,
            "error_feedback": error_feedback,
        }
        with self.output_path.open("a") as f:
            f.write(json.dumps(entry) + "\n")
        return entry
