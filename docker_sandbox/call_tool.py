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
from contextlib import suppress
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


def return_type(function: Callable) -> Any:
    return get_type_hints(function, include_extras=True).get("return", Any)


def describe(function: Callable) -> dict:
    """The JSON schemas that tell an MCP client how to use the tool."""
    answer = TypedDict("answer", {"result": return_type(function)})
    return {
        "parameters": TypeAdapter(function).json_schema(),
        "output_schema": TypeAdapter(answer).json_schema(mode="serialization"),
    }


def fit(result: Any, promised: TypeAdapter) -> Any:
    """The result as JSON data, in the type that the tool promised. Clients refuse anything else."""
    data = to_jsonable_python(result)  # only once: a generator is empty after the first time
    text = json.dumps(data)
    with suppress(Exception):  # a model may check its values with code of the tool, which can raise anything
        promised.validate_json(text, strict=True)
        return data  # it fits as it is
    with suppress(Exception):
        return to_jsonable_python(promised.validate_json(text))  # a Decimal is text in JSON, "2.68" becomes 2.68
    promised.validate_python(result)  # says what is wrong, except for a model that only its own code can fill
    return data


def call(function: Callable, arguments: dict) -> dict:
    # As JSON, because a strict model accepts "2026-12-27" for a date only if it comes from JSON.
    result = TypeAdapter(function).validate_json(json.dumps(arguments))  # checks them, then calls the function
    if inspect.iscoroutine(result):
        result = asyncio.run(result)
    return {"result": fit(result, TypeAdapter(return_type(function)))}


def answer(request: dict) -> bytes:
    try:
        function = load(request["function"])
        reply = call(function, request["arguments"]) if "arguments" in request else describe(function)
        data = json.dumps(reply, allow_nan=False, ensure_ascii=False).encode()
        if len(data) > MAX_ANSWER_BYTES:
            raise ValueError(f"the result is too big ({len(data):,} bytes, allowed are {MAX_ANSWER_BYTES:,})")
        # Docker cuts long output into pieces of 16 KB, which would break characters of more than one byte.
        return json.dumps(reply, allow_nan=False).encode()  # this writes them as \uXXXX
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
