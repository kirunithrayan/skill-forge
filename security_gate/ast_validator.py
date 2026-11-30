"""Deterministic AST security gate for synthesized MCP tool code.

Parses source with Python's ast module and never executes it. Enforces an
import allowlist, blocks dangerous builtins, and blocks the dunder attribute
chains (e.g. ().__class__.__bases__) commonly used to escape eval/exec
sandboxes without referencing a blocked name directly.
"""

import ast
from dataclasses import dataclass, field
from typing import Literal

CapabilityLease = Literal["pure_compute", "network_read"]

ALLOWED_IMPORTS = frozenset({
    "typing", "pydantic", "math", "json", "re", "statistics", "datetime",
    "decimal", "collections", "itertools", "functools", "dataclasses",
    "enum", "string", "uuid", "fastmcp", "httpx",
})

NETWORK_IMPORTS = frozenset({"httpx"})

BLOCKED_NAMES = frozenset({
    "eval", "exec", "compile", "open", "__import__", "__builtins__",
    "getattr", "setattr", "delattr",
})

BLOCKED_ATTRIBUTES = frozenset({
    "__subclasses__", "__bases__", "__globals__", "__builtins__",
    "__code__", "__closure__", "__getattribute__", "__mro__", "__dict__",
})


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


class _SecurityVisitor(ast.NodeVisitor):
    def __init__(self) -> None:
        self.violations: list[Violation] = []
        self.imported_modules: set[str] = set()

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            root = alias.name.split(".")[0]
            self.imported_modules.add(root)
            if root not in ALLOWED_IMPORTS:
                self.violations.append(Violation(
                    node.lineno, "disallowed_import",
                    f"import of '{alias.name}' is not on the allowlist",
                ))
        self.generic_visit(node)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        root = (node.module or "").split(".")[0]
        self.imported_modules.add(root)
        if root not in ALLOWED_IMPORTS:
            self.violations.append(Violation(
                node.lineno, "disallowed_import",
                f"import from '{node.module}' is not on the allowlist",
            ))
        self.generic_visit(node)

    def visit_Name(self, node: ast.Name) -> None:
        if node.id in BLOCKED_NAMES:
            self.violations.append(Violation(
                node.lineno, "blocked_name",
                f"reference to blocked name '{node.id}'",
            ))
        self.generic_visit(node)

    def visit_Attribute(self, node: ast.Attribute) -> None:
        if node.attr in BLOCKED_ATTRIBUTES:
            self.violations.append(Violation(
                node.lineno, "blocked_attribute",
                f"access to '{node.attr}' is a known sandbox-escape vector",
            ))
        self.generic_visit(node)


def validate_source(source: str) -> ValidationResult:
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        return ValidationResult(
            is_valid=False,
            capability_lease="pure_compute",
            violations=[Violation(exc.lineno or 0, "syntax_error", str(exc))],
        )

    visitor = _SecurityVisitor()
    visitor.visit(tree)

    seen = set()
    deduped: list[Violation] = []
    for v in visitor.violations:
        key = (v.line, v.rule, v.detail)
        if key not in seen:
            seen.add(key)
            deduped.append(v)

    lease: CapabilityLease = (
        "network_read" if visitor.imported_modules & NETWORK_IMPORTS else "pure_compute"
    )
    return ValidationResult(
        is_valid=len(deduped) == 0,
        capability_lease=lease,
        violations=deduped,
    )
