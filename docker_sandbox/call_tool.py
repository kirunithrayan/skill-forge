"""Describes or calls a forged tool. Runs inside the sandbox container, never on the host.

runner.py puts this file next to the tool, together with a request.json:

    {"function": "int_to_roman"}                             what does it take and return?
    {"function": "int_to_roman", "arguments": {"value": 7}}  call it

The answer is one line of JSON: {"parameters": ..., "output_schema": ...}, {"result": "VII"}
or {"error": "value must be between 1 and 3999"}.
"""

import asyncio
import functools
import inspect
import json
import os
from typing import Any, Callable, get_type_hints

from pydantic import TypeAdapter
from pydantic_core import to_jsonable_python
from typing_extensions import TypedDict

MAX_ANSWER_BYTES = 1_000_000


def load(function_name: str) -> Callable:
    import synthesized_tool

    function = getattr(synthesized_tool, function_name)
    if inspect.isfunction(function):
        return function

    # E.g. the object that @lru_cache returns. Pydantic needs an ordinary function.
    @functools.wraps(function)
    def call(*args, **kwargs):
        return function(*args, **kwargs)

    return call


def describe(function: Callable) -> dict:
    """The JSON schemas that tell an MCP client how to use the tool."""
    returns = get_type_hints(function, include_extras=True).get("return", Any)
    answer = TypedDict("answer", {"result": returns})
    return {
        "parameters": TypeAdapter(function).json_schema(),
        "output_schema": TypeAdapter(answer).json_schema(mode="serialization"),
    }


def call(function: Callable, arguments: dict) -> dict:
    result = TypeAdapter(function).validate_python(arguments)  # checks them, then calls the function
    if inspect.iscoroutine(result):
        result = asyncio.run(result)
    return {"result": to_jsonable_python(result)}


def answer(request: dict) -> bytes:
    try:
        function = load(request["function"])
        reply = call(function, request["arguments"]) if "arguments" in request else describe(function)
        data = json.dumps(reply, allow_nan=False, ensure_ascii=False).encode()
        if len(data) > MAX_ANSWER_BYTES:
            raise ValueError(f"the result is too big ({len(data):,} bytes, allowed are {MAX_ANSWER_BYTES:,})")
        return data
    except BaseException as exc:  # also SystemExit
        # Tools raise ValueError to explain what is wrong with the input. Others need their name: KeyError: 'x'
        text = str(exc) if isinstance(exc, ValueError) else f"{type(exc).__name__}: {exc}"
        return json.dumps({"error": text}).encode()


if __name__ == "__main__":
    # The tool may print something; only the answer must reach stdout.
    stdout = os.dup(1)
    os.dup2(2, 1)
    with open("request.json", encoding="utf-8") as file:
        reply = answer(json.load(file))
    with os.fdopen(stdout, "wb") as file:
        file.write(reply)
