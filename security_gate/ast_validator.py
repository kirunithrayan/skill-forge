"""Deterministic AST security gate for synthesized MCP tool code.

Parses source with Python's ast module and never executes it. Five rules:

1. Imports    - only allowlisted modules, and only their public functions.
                (uuid itself does `import os`, so `from uuid import os` must fail.)
2. Names      - no eval, exec, open, ... and no unusual __dunder__ names.
3. Attributes - nothing that leads from an ordinary object back into the
                interpreter, e.g. ().__class__.__bases__ or generator.gi_frame.
4. Modules    - may only be used directly, as in `json.loads(...)`. Storing or
                passing the module itself would hide from rule 1 what is taken
                out of it.
5. Strings    - Python runs some strings as code (annotations, str.format
                templates), so those are checked as code too.

`check_tool` adds what a module needs to become an MCP tool: a usable name and
one function with ordinary named parameters.

This is a strong filter, not a mathematical proof - Python is too dynamic for
that. So code that passes still only ever runs inside the Docker sandbox
(docker_sandbox/runner.py), and a human reads and approves it.
"""

import ast
import importlib
import keyword
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from types import ModuleType
from typing import Literal

CapabilityLease = Literal["pure_compute", "network_read"]

# Third-party modules listed here must also be installed in Dockerfile.sandbox.
ALLOWED_IMPORTS = frozenset({
    "typing", "typing_extensions", "pydantic", "math", "json", "re", "statistics",
    "datetime", "decimal", "collections", "itertools", "functools", "dataclasses",
    "enum", "string", "uuid", "httpx", "__future__",
})

ALLOWED_SUBMODULES = frozenset({
    "collections.abc", "json.decoder", "json.encoder", "pydantic.alias_generators",
    "pydantic.config", "pydantic.dataclasses", "pydantic.fields",
    "pydantic.functional_serializers", "pydantic.functional_validators",
    "pydantic.networks", "pydantic.types",
})

NETWORK_IMPORTS = frozenset({"httpx"})

# Public parts of allowed modules that open files or run strings as code.
BLOCKED_MEMBERS = {
    "typing": {"get_type_hints", "ForwardRef"},
    "typing_extensions": {"get_type_hints", "ForwardRef", "evaluate_forward_ref", "get_annotations"},
    "string": {"Formatter"},
    "dataclasses": {"make_dataclass"},
    "enum": {"global_enum"},
    "functools": {"update_wrapper"},
    "pydantic": {"ImportString", "create_model", "AliasPath",
                 "FilePath", "DirectoryPath", "NewPath", "SocketPath"},
    "httpx": {"NetRCAuth", "create_ssl_context", "main"},
}

BLOCKED_NAMES = frozenset({
    "eval", "exec", "compile", "open", "__import__", "__builtins__",
    "getattr", "setattr", "delattr", "globals", "locals", "vars", "breakpoint",
    "SystemExit", "KeyboardInterrupt",  # a tool has no business ending the program
})

# Useless in a server and harmful there, but also ordinary variable names, so
# only a call to the builtin itself is refused.
BLOCKED_CALLS = frozenset({"input", "exit", "quit", "help"})

BLOCKED_ATTRIBUTES = frozenset({
    # From an object to its class tree, globals, code or module.
    "__subclasses__", "__bases__", "__base__", "__mro__", "__globals__", "__builtins__",
    "__code__", "__closure__", "__dict__", "__getattribute__", "__self__", "__module__",
    "__annotations__", "__reduce__", "__reduce_ex__", "__loader__", "__spec__", "__import__",
    # Stack frames, reachable from generators, coroutines and exceptions.
    "__traceback__", "tb_frame", "tb_next", "gi_frame", "gi_code", "gi_yieldfrom",
    "cr_frame", "cr_code", "cr_await", "ag_frame", "ag_code", "ag_await",
    "f_back", "f_builtins", "f_code", "f_globals", "f_locals",
    # Deprecated pydantic loaders: one opens files, the other can unpickle.
    "parse_file", "parse_raw",
})

# Every other __dunder__ is refused, so a new Python version can't add a hole.
SAFE_DUNDERS = frozenset("""
    __name__ __qualname__ __doc__ __all__ __version__ __author__ __debug__ __slots__
    __class__ __members__ __cause__ __context__ __init__ __new__ __post_init__ __call__
    __setattr__ __delattr__ __str__ __repr__ __format__ __bool__ __hash__ __len__ __iter__
    __next__ __reversed__ __contains__ __getitem__ __setitem__ __delitem__ __missing__
    __enter__ __exit__ __aenter__ __aexit__ __aiter__ __anext__ __await__
    __eq__ __ne__ __lt__ __le__ __gt__ __ge__ __int__ __float__ __complex__ __index__
    __round__ __trunc__ __floor__ __ceil__ __neg__ __pos__ __abs__ __invert__
    __add__ __sub__ __mul__ __matmul__ __truediv__ __floordiv__ __mod__ __divmod__ __pow__
    __lshift__ __rshift__ __and__ __xor__ __or__
    __radd__ __rsub__ __rmul__ __rmatmul__ __rtruediv__ __rfloordiv__ __rmod__ __rdivmod__
    __rpow__ __rlshift__ __rrshift__ __rand__ __rxor__ __ror__
    __iadd__ __isub__ __imul__ __imatmul__ __itruediv__ __ifloordiv__ __imod__ __ipow__
    __ilshift__ __irshift__ __iand__ __ixor__ __ior__
""".split())

# The server's own tools; a forged tool must not replace them.
RESERVED_TOOL_NAMES = frozenset({"list_forged_skills", "forge_and_register_tool"})

_DANGEROUS_DUNDERS = frozenset(n for n in BLOCKED_NAMES | BLOCKED_ATTRIBUTES if n.startswith("__"))


@dataclass
class Violation:
    line: int
    rule: str
    detail: str


@dataclass
class ValidationResult:
    is_valid: bool
    capability_lease: CapabilityLease
    violations: list[Violation] = field(default_factory=list)


def _is_blocked_dunder(name: str) -> bool:
    return len(name) > 4 and name.startswith("__") and name.endswith("__") and name not in SAFE_DUNDERS


def _attribute_problem(name: str) -> str | None:
    """Why a tool may not use `something.name`, or None if it may."""
    if name in BLOCKED_ATTRIBUTES:
        return f"access to '{name}' is a known sandbox-escape vector"
    if _is_blocked_dunder(name):
        return f"'{name}' is not on the list of special names a tool may use"
    return None


def _is_allowed_module(path: str) -> bool:
    return path in ALLOWED_IMPORTS or path in ALLOWED_SUBMODULES


def _member_problem(module_name: str, member: str) -> str | None:
    """Why a tool may not use `module_name.member`, or None if it may."""
    if member in BLOCKED_MEMBERS.get(module_name.split(".")[0], ()):
        return f"'{module_name}.{member}' can open files or run strings as code"
    module = importlib.import_module(module_name)  # always an allowlisted module, never tool code
    public_names = getattr(module, "__all__", None)
    if public_names is not None:
        is_public = member in public_names
    else:
        is_public = (
            not member.startswith("_")
            and hasattr(module, member)
            and not isinstance(getattr(module, member), ModuleType)
        )
    return None if is_public else f"'{member}' is not a public function or class of '{module_name}'"


def _bound_names(node: ast.AST) -> list[str]:
    """Names this node creates or changes, other than by importing."""
    match node:
        case ast.Name(id=name, ctx=ast.Store() | ast.Del()):
            return [name]
        case ast.arg(arg=name):
            return [name]
        case ast.FunctionDef(name=name) | ast.AsyncFunctionDef(name=name) | ast.ClassDef(name=name):
            return [name]
        case ast.ExceptHandler(name=str(name)) | ast.MatchAs(name=str(name)) | ast.MatchStar(name=str(name)):
            return [name]
        case ast.MatchMapping(rest=str(name)):
            return [name]
    return []


def _as_call_expression(text: str) -> ast.AST | None:
    """Parse text if it is a Python expression that would call something when run."""
    try:
        tree = ast.parse(text.strip(), mode="eval")
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return None
    return tree if any(isinstance(n, ast.Call) for n in ast.walk(tree)) else None


class _SecurityVisitor(ast.NodeVisitor):
    def __init__(self, tree: ast.AST) -> None:
        self.violations: list[Violation] = []
        self.imported_modules: set[str] = set()
        # What the file's names stand for. Collected first, because code may use
        # a name on an earlier line than the import that defines it.
        self.modules: dict[str, set[str]] = defaultdict(set)  # {"dt": {"datetime"}}
        self.imported_members: set[str] = set()               # from json import loads
        self.literals: dict[str, list[str]] = defaultdict(list)  # NAME = "text"
        self.times_bound: Counter[str] = Counter()
        self.docstrings: set[ast.AST] = set()
        for node in ast.walk(tree):
            self._collect(node)

    def _collect(self, node: ast.AST) -> None:
        self.times_bound.update(_bound_names(node))
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and ast.get_docstring(node):
            self.docstrings.add(node.body[0].value)
        match node:
            case ast.Import(names=aliases):
                for alias in aliases:
                    if _is_allowed_module(alias.name):
                        root = alias.name.split(".")[0]
                        self.modules[alias.asname or root].add(alias.name if alias.asname else root)
            case ast.ImportFrom(module=str(module), names=aliases):
                for alias in aliases:
                    path = f"{module}.{alias.name}"
                    if path in ALLOWED_SUBMODULES:
                        self.modules[alias.asname or alias.name].add(path)
                    else:
                        self.imported_members.add(alias.asname or alias.name)
            case ast.Assign(targets=targets, value=ast.Constant(value=str(text))):
                for target in targets:
                    if isinstance(target, ast.Name):
                        self.literals[target.id].append(text)

    def _report(self, node: ast.AST, rule: str, detail: str) -> None:
        self.violations.append(Violation(getattr(node, "lineno", 0), rule, detail))

    def _modules_of(self, node: ast.AST) -> set[str]:
        """The modules an expression stands for: `json`, `collections.abc`, ..."""
        if isinstance(node, ast.Name):
            return self.modules.get(node.id, set())
        if isinstance(node, ast.Attribute):
            paths = {f"{module}.{node.attr}" for module in self._modules_of(node.value)}
            return paths & ALLOWED_SUBMODULES
        return set()

    def _literal_texts(self, node: ast.AST) -> list[str] | None:
        """Every value a string expression can have, or None if that isn't known."""
        match node:
            case ast.Constant(value=str(text)):
                return [text]
            case ast.Name(id=name) if name in self.literals:
                texts = self.literals[name]
                return texts if len(texts) == self.times_bound[name] else None
            case ast.BinOp(left=left, op=ast.Add(), right=right):
                lefts, rights = self._literal_texts(left), self._literal_texts(right)
                if lefts and rights and len(lefts) * len(rights) <= 100:
                    return [a + b for a in lefts for b in rights]
        return None

    # --- Rule 1: imports ---

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            self.imported_modules.add(alias.name.split(".")[0])
            if not _is_allowed_module(alias.name):
                self._report(node, "disallowed_import", f"import of '{alias.name}' is not on the allowlist")
            self._check_import_alias(node, alias)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        module = "." * node.level + (node.module or "")
        self.imported_modules.add(module.split(".")[0])
        for alias in node.names:
            self._check_import_alias(node, alias)
            if not _is_allowed_module(module):
                self._report(node, "disallowed_import", f"import from '{module}' is not on the allowlist")
            elif alias.name == "*":
                self._report(node, "disallowed_import", f"import the names you need from '{module}' instead of '*'")
            elif f"{module}.{alias.name}" not in ALLOWED_SUBMODULES:
                problem = _member_problem(module, alias.name)
                if problem:
                    self._report(node, "disallowed_import", problem)

    def _check_import_alias(self, node: ast.AST, alias: ast.alias) -> None:
        if alias.asname and _is_blocked_dunder(alias.asname):
            self._report(node, "blocked_name", f"reference to blocked name '{alias.asname}'")

    # --- Rule 2: names (and rule 4: modules) ---

    def visit(self, node: ast.AST) -> None:
        for name in _bound_names(node):
            if name in self.modules:
                self._report(node, "module_as_value", f"'{name}' is an imported module; use another variable name")
            elif name in _DANGEROUS_DUNDERS:
                self._report(node, "blocked_name", f"reference to blocked name '{name}'")
        super().visit(node)

    def visit_Name(self, node: ast.Name) -> None:
        if node.id in BLOCKED_NAMES or _is_blocked_dunder(node.id):
            self._report(node, "blocked_name", f"reference to blocked name '{node.id}'")
        elif node.id in self.modules and isinstance(node.ctx, ast.Load):
            self._report_module_as_value(node, node.id)

    def visit_Call(self, node: ast.Call) -> None:
        if isinstance(node.func, ast.Name) and node.func.id in BLOCKED_CALLS and not self.times_bound[node.func.id]:
            self._report(node, "blocked_name", f"call to '{node.func.id}()' makes no sense in a server tool")
        self.generic_visit(node)

    def visit_keyword(self, node: ast.keyword) -> None:
        if node.arg and _is_blocked_dunder(node.arg):
            self._report(node, "blocked_name", f"reference to blocked name '{node.arg}'")
        self.generic_visit(node)

    def _report_module_as_value(self, node: ast.AST, name: str) -> None:
        self._report(
            node, "module_as_value",
            f"module '{name}' may only be used directly, as in {name}.something(...); do not store or pass it",
        )

    # --- Rule 3: attributes ---

    def visit_Attribute(self, node: ast.Attribute) -> None:
        if problem := _attribute_problem(node.attr):
            self._report(node, "blocked_attribute", problem)
        if isinstance(node.ctx, (ast.Store, ast.Del)):
            self._check_not_imported(node)

        if self._modules_of(node):  # reached on its own, not as part of a longer a.b.c
            self._report_module_as_value(node, ast.unparse(node))
            return
        modules = self._modules_of(node.value)
        for module in sorted(modules):
            problem = _member_problem(module, node.attr)
            if problem:
                self._report(node, "blocked_attribute", problem)
        if not modules:
            if node.attr in ("format", "format_map"):
                self._check_format_template(node)
            self.visit(node.value)

    def _check_not_imported(self, node: ast.Attribute) -> None:
        root: ast.AST = node
        while isinstance(root, ast.Attribute):
            root = root.value
        if isinstance(root, ast.Name) and (root.id in self.modules or root.id in self.imported_members):
            self._report(node, "blocked_attribute", f"'{ast.unparse(node)}' would change an imported module for everyone")

    def visit_MatchClass(self, node: ast.MatchClass) -> None:
        for attr in node.kwd_attrs:
            if problem := _attribute_problem(attr):
                self._report(node, "blocked_attribute", problem)
        self.generic_visit(node)

    # --- Rule 5: strings that Python runs as code ---

    def visit_Constant(self, node: ast.Constant) -> None:
        if isinstance(node.value, str) and node not in self.docstrings:
            self._check_text(node, node.value)

    def visit_BinOp(self, node: ast.BinOp) -> None:
        for text in self._literal_texts(node) or []:  # "__glo" + "bals__"
            self._check_text(node, text)
        self.generic_visit(node)

    def _check_text(self, node: ast.AST, text: str) -> None:
        for name in sorted(_DANGEROUS_DUNDERS.intersection(re.findall(r"\w+", text))):
            self._report(node, "unsafe_string", f"string contains '{name}'")
        expression = _as_call_expression(text)
        if expression is not None:
            already_reported = len(self.violations)
            self.visit(expression)
            for violation in self.violations[already_reported:]:
                violation.line = node.lineno
                violation.detail += " (inside a string)"

    def _check_format_template(self, node: ast.Attribute) -> None:
        texts = self._literal_texts(node.value)
        if texts is None:
            self._report(
                node, "unsafe_string",
                f".{node.attr}() is only allowed on a fixed string, because a template can read any "
                "attribute; use an f-string, or string.Template for templates supplied at runtime",
            )
            return
        for word in sorted({w for text in texts for w in re.findall(r"\w+", text)}):
            if _attribute_problem(word):
                self._report(node, "unsafe_string", f"format template reads '{word}'")


def _syntax_error(line: int | None, detail: str) -> ValidationResult:
    return ValidationResult(False, "pure_compute", [Violation(line or 0, "syntax_error", detail)])


def validate_source(source: str) -> ValidationResult:
    """Check that code is safe to run. Never raises on bad input."""
    try:
        tree = ast.parse(source)
        visitor = _SecurityVisitor(tree)
        visitor.visit(tree)
    except SyntaxError as exc:
        return _syntax_error(exc.lineno, str(exc))
    except (ValueError, RecursionError, MemoryError) as exc:
        # Null bytes, invalid characters, or nesting deeper than Python can parse.
        return _syntax_error(0, f"source cannot be parsed: {type(exc).__name__}")

    violations = list({(v.line, v.rule, v.detail): v for v in visitor.violations}.values())
    return ValidationResult(
        is_valid=not violations,
        capability_lease="network_read" if visitor.imported_modules & NETWORK_IMPORTS else "pure_compute",
        violations=violations,
    )


def _public_functions(source: str) -> dict[str, ast.FunctionDef | ast.AsyncFunctionDef]:
    return {
        node.name: node
        for node in ast.parse(source).body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and not node.name.startswith("_")
    }


def find_entrypoint(tool_name: str, source: str) -> str | None:
    """The function to expose: the one named tool_name, else the module's only public one."""
    functions = _public_functions(source)
    if tool_name in functions:
        return tool_name
    return next(iter(functions)) if len(functions) == 1 else None


def check_tool(tool_name: str, source: str, function: str = "") -> ValidationResult:
    """validate_source, plus: could the MCP server expose this module as `tool_name`?

    `function` is only needed if the main function has another name than the tool.
    """
    result = validate_source(source)
    if any(v.rule == "syntax_error" for v in result.violations):
        return result

    # tool_name becomes a file name, so this also keeps paths out.
    if not tool_name.isidentifier() or keyword.iskeyword(tool_name):
        result.violations.append(Violation(
            0, "tool_name", f"tool_name must be a valid snake_case Python identifier, got '{tool_name}'"
        ))
    elif tool_name in RESERVED_TOOL_NAMES:
        result.violations.append(Violation(
            0, "tool_name", f"'{tool_name}' is a built-in tool of the server; choose another name"
        ))

    functions = _public_functions(source)
    entrypoint = find_entrypoint(function or tool_name, source)
    if entrypoint is None:
        found = ", ".join(functions) or "none"
        result.violations.append(Violation(
            0, "entrypoint", f"tool_code must define a public function named '{function or tool_name}' (found: {found})"
        ))
    else:
        arguments = functions[entrypoint].args
        if arguments.vararg or arguments.kwarg or arguments.posonlyargs:
            result.violations.append(Violation(
                functions[entrypoint].lineno, "entrypoint",
                f"'{entrypoint}' must use ordinary named parameters; MCP does not support "
                "*args, **kwargs or positional-only parameters",
            ))

    result.is_valid = not result.violations
    return result
