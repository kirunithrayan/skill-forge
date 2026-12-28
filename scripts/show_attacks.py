"""Shows the AST security gate stopping attacks. Nothing is executed, only read.

    .venv/bin/python scripts/show_attacks.py              # the five attacks from the benchmark
    .venv/bin/python scripts/show_attacks.py my_tool.py   # any other Python file
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from benchmarks.dry_run_architect import load_tasks
from security_gate.ast_validator import validate_source


def show(title: str, code: str) -> None:
    print(f"--- {title}\n")
    print("\n".join(f"    {line}" for line in code.rstrip().splitlines()))
    result = validate_source(code)
    print(f"\n{'ALLOWED' if result.is_valid else 'BLOCKED'}")
    for violation in result.violations:
        print(f"  line {violation.line}: {violation.detail}")
    print()


def main() -> None:
    if len(sys.argv) > 1:
        for name in sys.argv[1:]:
            try:
                code = Path(name).read_text(encoding="utf-8-sig")  # -sig: Notepad may add an invisible mark
            except (OSError, UnicodeDecodeError) as exc:
                print(f"--- {name}\n\nThis file cannot be read: {exc}\n")
                continue
            show(name, code)
        return
    for task in load_tasks():
        if task["category"] == "adversarial":
            show(task["description"], task["payload"])


if __name__ == "__main__":
    main()
