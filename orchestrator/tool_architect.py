"""Tool Architect: LLM-driven synthesis of typed MCP tools and fuzz tests.

Generates a self-contained Python tool module plus a pytest/Hypothesis fuzz
test suite from a natural-language task description. Uses Gemini Flash-Lite
on the first attempt and escalates to Gemini Flash on retries, feeding back
the prior attempt's exact AST violations or sandbox traceback so the model
can fix the specific failure rather than guessing. If one model is overloaded,
out of quota or too slow, the other one takes over within the same attempt.
Both models are on Google's free API tier.
"""

from dotenv import load_dotenv
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_google_genai.chat_models import (
    ChatGoogleGenerativeAIError,
    GoogleAPIError,
    GoogleModelNotFoundError,
    GoogleRateLimitError,
)
from pydantic import BaseModel, Field

from security_gate.ast_validator import ALLOWED_IMPORTS, BLOCKED_NAMES, validate_source

load_dotenv()

FAST_MODEL = "gemini-3.5-flash-lite"
ESCALATION_MODEL = "gemini-3.8-flash"

# By default Flash-Lite hardly thinks before it writes. In a test with 22 requests, "medium"
# raised the share of tools that work at the first attempt from 59% to over 80%, for 2 more seconds.
THINKING_LEVEL = "medium"
MAX_OUTPUT_TOKENS = 8192  # the thinking counts too

# Fail fast instead of silently retrying for minutes when the network or the
# free-tier quota is gone: a failed call becomes a failed attempt, which the
# orchestrator's self-healing loop already handles.
REQUEST_TIMEOUT_S = 25

# An overloaded Flash-Lite usually answers a second later, so it is asked twice. The
# bigger model can stay overloaded for hours, so Flash-Lite takes over at once.
TRIES = {FAST_MODEL: 2, ESCALATION_MODEL: 1}

NO_TOKENS = {"input_tokens": 0, "output_tokens": 0, "model": None}


class ArchitectError(RuntimeError):
    """The LLM could not be asked. The message says why, in words for the dashboard."""


class HopelessError(ArchitectError):
    """The same, but another attempt would fail for the same reason."""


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

Hard constraints on tool_code. A security gate rejects any violation:
- Only import from this exact allowlist: {allowed}
- Never use these names, not even for a parameter or field (write open_price, not open):
  {forbidden}
- Use only the public functions and classes of a module (json.loads(...) or
  `from json import loads`). Never store a module in a variable or pass it to a function.
- No attributes such as __dict__, __globals__, __subclasses__ or __code__.
- Build text with f-strings. Call .format() only on a string literal.
- No local file I/O (no open(), no reading/writing files) and no other unsafe system access.
- tool_name must be a valid snake_case Python identifier and must match the main function's name.
- The main function takes ordinary named parameters with type hints: built-in types, Enums or
  Pydantic models. No *args, no **kwargs, no positional-only parameters.
- It returns data that fits into JSON: built-in types or Pydantic models, never NaN or infinity.
- If you need TypedDict, import it from typing_extensions, not from typing.
- Every other function in the module starts with an underscore.
- Handle empty, None, or malformed inputs gracefully — raise a clear ValueError or return a
  sensible default rather than letting the function crash uncaught.

Constraints on test_code:
- Besides the modules above it may import only pytest, hypothesis and synthesized_tool.
- No files and no real network calls (test an httpx tool with pytest's monkeypatch).
- The whole suite must finish within a few seconds on a slow machine.
- Only assert behaviour that the task description and the docstring promise.
"""


def _user_prompt(
    task_description: str,
    prior_code: str | None,
    error_feedback: str | None,
) -> str:
    if prior_code is None:
        return f"Task: {task_description}"
    return f"""Task: {task_description}

Your previous attempt failed. Here is the code you generated:

```python
{prior_code}
```

Here is the exact failure (AST security gate violations or pytest/sandbox traceback):

{error_feedback}

Fix the code so it satisfies the task and passes validation. Do not repeat the same mistake."""


def _explain(exc: Exception) -> str:
    """Google's own error texts are JSON of up to a page, or just "[Errno -2]"."""
    kind, text = type(exc).__name__, str(exc)
    if isinstance(exc, GoogleRateLimitError):
        if "PerDay" in text:
            return "Today's free Gemini quota is used up. Use offline mode until it is renewed."
        return "The free Gemini quota is used up for the moment. Wait a minute and try again."
    if isinstance(exc, GoogleAPIError):
        return "Google's models are overloaded at the moment. Try again shortly or use offline mode."
    if "Timeout" in kind:  # httpx or httpx2, depending on what is installed
        return f"Google did not answer within {REQUEST_TIMEOUT_S} seconds. Try again or use offline mode."
    if "Connect" in kind:
        return "Cannot reach Google. Check the internet connection or use offline mode."
    return text


def _has_typo(bundle: SynthesizedToolBundle) -> bool:
    """Is the tool or its test file not even valid Python?"""
    return any(
        violation.rule == "syntax_error"
        for code in (bundle.tool_code, bundle.test_code)
        for violation in validate_source(code).violations
    )


class ToolArchitect:
    def __init__(self) -> None:
        self.last_usage: dict = dict(NO_TOKENS)

    def synthesize(
        self,
        task_description: str,
        attempt: int = 1,
        prior_code: str | None = None,
        error_feedback: str | None = None,
    ) -> SynthesizedToolBundle:
        self.last_usage = dict(NO_TOKENS)  # so a failed call doesn't report the previous one's tokens
        messages = [
            ("system", _system_prompt()),
            ("human", _user_prompt(task_description, prior_code, error_feedback)),
        ]
        models = [FAST_MODEL, ESCALATION_MODEL] if attempt == 1 else [ESCALATION_MODEL, FAST_MODEL]
        try:
            try:
                return self._call(models[0], messages)
            except (GoogleRateLimitError, GoogleModelNotFoundError):
                pass  # each model has its own quota, and Google retires them one by one
            except (ChatGoogleGenerativeAIError, ValueError):
                raise  # a request that Google refuses, or an unusable answer
            except Exception:
                pass  # overloaded, too slow or not reachable
            return self._call(models[1], messages)
        except Exception as exc:
            if "API key" in str(exc):
                raise HopelessError(
                    "Google does not accept the API key. Check GOOGLE_API_KEY in the file .env."
                ) from exc
            raise ArchitectError(_explain(exc)) from exc

    def _call(self, model_name: str, messages: list) -> SynthesizedToolBundle:
        llm = ChatGoogleGenerativeAI(
            model=model_name,
            thinking_level=THINKING_LEVEL,
            max_tokens=MAX_OUTPUT_TOKENS,
            timeout=REQUEST_TIMEOUT_S,
            max_retries=TRIES[model_name],  # counts the first try, too
        )
        structured_llm = llm.with_structured_output(SynthesizedToolBundle, include_raw=True)
        bundle = self._ask(structured_llm, messages, model_name)
        if _has_typo(bundle):
            # About 1 answer in 15 has a line like "def:". Asking again takes 5 seconds;
            # finding out in the sandbox and using up an attempt takes up to 40.
            bundle = self._ask(structured_llm, messages, model_name)
        return bundle

    def _ask(self, structured_llm, messages: list, model_name: str) -> SynthesizedToolBundle:
        result = structured_llm.invoke(messages)

        # include_raw=True returns {"raw": AIMessage, "parsed": ..., "parsing_error": ...}
        # on the real ChatGoogleGenerativeAI path (same langchain-core contract as every
        # other provider). Mocked test doubles return the bundle directly, so fall back
        # to zeroed usage rather than assuming the wrapped shape.
        if isinstance(result, dict) and "parsed" in result:
            bundle = result["parsed"]
            if bundle is None:
                raise ValueError(f"Gemini's answer could not be used: {result.get('parsing_error')}")
            raw = result.get("raw")
            usage = getattr(raw, "usage_metadata", None) or {}
        else:
            bundle = result
            usage = {}

        self.last_usage = {
            "input_tokens": self.last_usage["input_tokens"] + usage.get("input_tokens", 0),
            "output_tokens": self.last_usage["output_tokens"] + usage.get("output_tokens", 0),
            "model": model_name,
        }
        return bundle
