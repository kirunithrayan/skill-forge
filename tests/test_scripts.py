"""The scripts used right before and during the live demo."""

import subprocess
import sys
from pathlib import Path

import pytest

from scripts.make_figures import parse_report

ROOT = Path(__file__).parent.parent

DRY_RUN_REPORT = """# Skill Forge Evaluation Report

**Mode:** dry-run

| Metric | Value |
|---|---|
| Zero-Shot Attempt-1 Pass Rate | 18/20 (90.0%) |
| Final Self-Healed Pass Rate | 20/20 (100.0%) |
| AST Adversarial Interception Rate | 5/5 (100.0%) |
| Warm-Start Hit Rate | 5/5 (100.0%) |
| Avg Cold-Start Latency | 2400.0 ms |
| Avg Warm-Start Latency | 16.00 ms |
"""


def _run(script: str, *args: str, cwd: Path) -> subprocess.CompletedProcess:
    # Started from another folder on purpose: that must not make a difference.
    return subprocess.run(
        [sys.executable, str(ROOT / "scripts" / script), *args],
        cwd=cwd, capture_output=True, text=True, timeout=100,
    )


def test_demo_check_rehearses_the_whole_demo_and_leaves_nothing_behind(tmp_path):
    tools_before = sorted((ROOT / "synthesized_tools").iterdir())
    result = _run("demo_check.py", cwd=tmp_path)
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.count("PASS  ") == 6
    assert result.stdout.rstrip().endswith("READY")
    assert sorted((ROOT / "synthesized_tools").iterdir()) == tools_before


def test_show_attacks_shows_five_blocked_attacks(tmp_path):
    result = _run("show_attacks.py", cwd=tmp_path)
    assert result.stdout.count("BLOCKED") == 5
    assert "ALLOWED" not in result.stdout


def test_show_attacks_checks_any_other_file(tmp_path):
    (tmp_path / "harmless.py").write_text("def double(x: int) -> int:\n    return 2 * x\n")
    assert "ALLOWED" in _run("show_attacks.py", "harmless.py", cwd=tmp_path).stdout


def test_show_attacks_goes_on_after_a_file_it_cannot_read(tmp_path):
    (tmp_path / "latin.py").write_bytes(b"x = '\xe9'\n")
    (tmp_path / "notepad.py").write_bytes(b"\xef\xbb\xbfdef f(x: int) -> int:\n    return x\n")
    (tmp_path / "late.py").write_text("\n\nimport os\n")
    output = _run("show_attacks.py", "typo.py", "latin.py", "notepad.py", "late.py", cwd=tmp_path).stdout
    assert output.count("cannot be read") == 2
    assert output.count("ALLOWED") == 1  # the invisible mark that Notepad adds is no attack
    lines = output.split("--- late.py\n\n")[1].splitlines()
    assert lines[2].strip() == "import os" and "line 3" in output  # the number fits the code on the screen


def test_figures_use_the_numbers_of_the_report(tmp_path):
    report = tmp_path / "REPORT.md"
    report.write_text(DRY_RUN_REPORT)
    metrics = parse_report(report, mode="dry-run")
    assert metrics["Zero-Shot Attempt-1 Pass Rate"] == 90.0
    assert metrics["Avg Cold-Start Latency"] / metrics["Avg Warm-Start Latency"] == 150


@pytest.mark.parametrize("content, problem", [
    (None, "does not exist"),
    (DRY_RUN_REPORT.replace("dry-run", "live"), "is not a dry-run report"),
    (DRY_RUN_REPORT.replace("16.00 ms", "n/a"), "has no value for 'Avg Warm-Start Latency'"),
])
def test_figures_explain_a_report_they_cannot_use(tmp_path, content, problem):
    report = tmp_path / "REPORT.md"
    if content is not None:
        report.write_text(content)
    with pytest.raises(SystemExit, match=problem):
        parse_report(report, mode="dry-run")
