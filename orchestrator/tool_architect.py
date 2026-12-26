"""Tool Architect: LLM-driven synthesis of typed MCP tools and fuzz tests.

Generates a self-contained Python tool module plus a pytest/Hypothesis fuzz
test suite from a natural-language task description. Uses Gemini Flash-Lite
on the first attempt and escalates to Gemini Flash on retries, feeding back
the prior attempt's exact AST violations or sandbox traceback so the model
can fix the specific failure rather than guessing. If the escalation model is
overloaded, out of quota or too slow, the same attempt falls back to
Flash-Lite. Both models are on Google's free API tier.
"""

import httpx
from dotenv import load_dotenv
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_google_genai.chat_models import GoogleAPIError, GoogleRateLimitError
from pydantic import BaseModel, Field

from security_gate.ast_validator import ALLOWED_IMPORTS, BLOCKED_NAMES

load_dotenv()

FAST_MODEL = "gemini-3.5-flash-lite"
ESCALATION_MODEL = "gemini-3.8-flash"

# Fail fast instead of silently retrying for minutes when the network or the
# free-tier quota is gone: a failed call becomes a failed attempt, which the
# orchestrator's self-healing loop already handles.
REQUEST_TIMEOUT_S = 60
MAX_CLIENT_RETRIES = 1

# The escalation model has a fallback, so don't wait as long for it.
ESCALATION_TIMEOUT_S = 25

# "This model can't answer right now" errors: server overload/deadline (5xx),
# used-up quota (429), client-side timeout. Anything else (e.g. a bad API key)
# would fail on the fallback model too, so it is raised as is.
MODEL_UNAVAILABLE_ERRORS = (GoogleAPIError, GoogleRateLimitError, httpx.TimeoutException)


class SynthesizedToolBundle(BaseModel):
    tool_name: str = Field(
        description="A valid snake_case Python identifier matching the main function's name."
    )
    description: str = Field(
        description="A concise single-sentence capability summary, used for Qdrant vector indexing."
    )
    tool_code: str = Field(
        description=(
            "A self-contained Python module defining the typed function, optional Pydantic v2 "
            "helper models, and a clear docstring. A plain Python callable only — no @mcp.tool() "
            "decorator and no module-level server code, so pytest can call it directly and "
            "FastMCP can wrap it dynamically later."
        )
    )
    test_code: str = Field(
        description=(
            "A pytest suite importing the target function (and any models) from `synthesized_tool`, "
            "containing standard edge-case unit tests plus at least one @given(...) Hypothesis "
            "property test decorated with @settings(max_examples=25, deadline=None)."
        )
    )


def _system_prompt() -> str:
    allowed = ", ".join(sorted(ALLOWED_IMPORTS))
    forbidden = ", ".join(sorted(BLOCKED_NAMES))
    return f"""You are the Tool Architect for Skill Forge, a self-evolving MCP tool synthesis system.

Given a natural-language task description, generate a SynthesizedToolBundle:

1. tool_code: a self-contained Python module with a single typed function implementing the
   task, optionally using Pydantic v2 models for structured input/output, with a docstring.
   Do NOT include @mcp.tool() decorators, server setup, or module-level execution code — this
   file is imported directly by pytest and later wrapped by FastMCP.
2. test_code: a pytest suite importing the function (and any models) from `synthesized_tool`,
   with edge-case unit tests, and at least one Hypothesis property test decorated with
   @given(...) and @settings(max_examples=25, deadline=None).

Hard constraints on both tool_code and test_code:
- Only import from this exact allowlist: {allowed}
- Never call or reference: {forbidden}
- No local file I/O (no open(), no reading/writing files) and no other unsafe system access.
- Handle empty, None, or malformed inputs gracefully — raise a clear ValueError or return a
  sensible default rather than letting the function crash uncaught.
- tool_name must be a valid snake_case Python identifier and must match the main function's name.
"""


def _user_prompt(
    task_description: str,
    prior_code: str | None,
    error_feedback: str | None,
) -> str:
    if prior_code is None and error_feedback is None:
        return f"Task: {task_description}"
    return f"""Task: {task_description}

Your previous attempt failed. Here is the code you generated:

```python
{prior_code}
```

Here is the exact failure (AST security gate violations or pytest/sandbox traceback):

{error_feedback}

Fix the code so it satisfies the task and passes validation. Do not repeat the same mistake."""


class ToolArchitect:
    def __init__(self) -> None:
        self.last_usage: dict = {"input_tokens": 0, "output_tokens": 0, "model": None}

    def synthesize(
        self,
        task_description: str,
        attempt: int = 1,
        prior_code: str | None = None,
        error_feedback: str | None = None,
    ) -> SynthesizedToolBundle:
        messages = [
            ("system", _system_prompt()),
            ("human", _user_prompt(task_description, prior_code, error_feedback)),
        ]
        if attempt == 1:
            return self._call(FAST_MODEL, REQUEST_TIMEOUT_S, messages)
        try:
            return self._call(ESCALATION_MODEL, ESCALATION_TIMEOUT_S, messages)
        except MODEL_UNAVAILABLE_ERRORS:
            return self._call(FAST_MODEL, REQUEST_TIMEOUT_S, messages)

    def _call(self, model_name: str, timeout_s: int, messages: list) -> SynthesizedToolBundle:
        llm = ChatGoogleGenerativeAI(
            model=model_name,
            max_tokens=4096,
            timeout=timeout_s,
            max_retries=MAX_CLIENT_RETRIES,
        )
        structured_llm = llm.with_structured_output(SynthesizedToolBundle, include_raw=True)
        result = structured_llm.invoke(messages)

        # include_raw=True returns {"raw": AIMessage, "parsed": ..., "parsing_error": ...}
        # on the real ChatGoogleGenerativeAI path (same langchain-core contract as every
        # other provider). Mocked test doubles return the bundle directly, so fall back
        # to zeroed usage rather than assuming the wrapped shape.
        if isinstance(result, dict) and "parsed" in result:
            bundle = result["parsed"]
            if bundle is None:
                raise ValueError(f"Tool Architect failed to parse a structured response: {result.get('parsing_error')}")
            raw = result.get("raw")
            usage = getattr(raw, "usage_metadata", None) or {}
        else:
            bundle = result
            usage = {}

        self.last_usage = {
            "input_tokens": usage.get("input_tokens", 0),
            "output_tokens": usage.get("output_tokens", 0),
            "model": model_name,
        }
        return bundle
