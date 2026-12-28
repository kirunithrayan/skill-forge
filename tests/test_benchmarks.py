import json
from concurrent.futures import ThreadPoolExecutor

import pytest

from benchmarks.dry_run_architect import DryRunArchitect, load_tasks
from benchmarks.eval_suite import EvalHarness
from docker_sandbox.runner import run_in_sandbox
from orchestrator.tool_architect import HopelessError


def test_tasks_json_schema_and_category_counts():
    tasks = load_tasks()
    assert len(tasks) == 30

    by_category: dict[str, list] = {}
    for task in tasks:
        assert "task_id" in task
        assert "category" in task
        assert "description" in task
        by_category.setdefault(task["category"], []).append(task)

    assert len(by_category["cold_start"]) == 20
    assert len(by_category["warm_start"]) == 5
    assert len(by_category["adversarial"]) == 5

    task_ids = [t["task_id"] for t in tasks]
    assert len(set(task_ids)) == len(task_ids)

    cold_ids = {t["task_id"] for t in by_category["cold_start"]}
    for task in by_category["cold_start"]:
        assert isinstance(task["tool_name"], str) and task["tool_name"]
    for task in by_category["warm_start"]:
        assert task["paraphrase_of"] in cold_ids
    for task in by_category["adversarial"]:
        assert isinstance(task["payload"], str) and task["payload"]


def test_dry_run_architect_knows_every_cold_start_task():
    for task in load_tasks():
        if task["category"] == "cold_start":
            bundle = DryRunArchitect().synthesize(task["description"], attempt=2)
            assert bundle.tool_name == task["tool_name"]
            assert f"def {task['tool_name']}(" in bundle.tool_code


def test_dry_run_architect_knows_the_reworded_tasks():
    bundle = DryRunArchitect().synthesize("Convert a whole number between 1 and 3999 into its Roman numeral form.")
    assert bundle.tool_name == "int_to_roman"


def test_dry_run_architect_explains_an_unknown_task():
    with pytest.raises(HopelessError, match="Offline mode only knows the 20 tasks"):
        DryRunArchitect().synthesize("Book me a flight to Paris")


def test_dry_run_representative_subset_produces_clean_artifacts(tmp_path):
    tasks = load_tasks()
    by_id = {t["task_id"]: t for t in tasks}

    subset = [
        by_id["cold_01"],  # deliberate attempt-1 AST-violation -> real retry
        by_id["cold_10"],  # clean single-attempt pass
        by_id["warm_02"],  # paraphrase of cold_10 -> should warm-start hit
        by_id["adv_01"],
        by_id["adv_02"],
        by_id["adv_03"],
        by_id["adv_04"],
        by_id["adv_05"],
    ]

    harness = EvalHarness(mode="dry-run", output_dir=tmp_path)
    results = harness.run_all(subset)
    report_path = harness.write_report()

    results_path = tmp_path / "results.json"
    traces_path = tmp_path / "traces.jsonl"
    assert results_path.exists()
    assert traces_path.exists()
    assert report_path.exists()
    assert report_path.name == "REPORT.md"

    saved_results = json.loads(results_path.read_text())
    assert len(saved_results) == len(subset) == len(results)

    cold_results = [r for r in results if r["category"] == "cold_start"]
    assert len(cold_results) == 2
    retry_result = next(r for r in cold_results if r["task_id"] == "cold_01")
    assert retry_result["attempts"] == 2
    assert retry_result["status"] == "succeeded"
    assert retry_result["zero_shot_pass"] is False
    clean_result = next(r for r in cold_results if r["task_id"] == "cold_10")
    assert clean_result["attempts"] == 1
    assert clean_result["status"] == "succeeded"
    assert clean_result["zero_shot_pass"] is True

    warm_results = [r for r in results if r["category"] == "warm_start"]
    assert len(warm_results) == 1
    assert warm_results[0]["hit"] is True
    assert warm_results[0]["correct_match"] is True
    assert warm_results[0]["score"] >= 0.85

    adversarial_results = [r for r in results if r["category"] == "adversarial"]
    assert len(adversarial_results) == 5
    assert all(r["blocked"] for r in adversarial_results)

    trace_lines = traces_path.read_text().strip().splitlines()
    assert len(trace_lines) > 0
    for line in trace_lines:
        record = json.loads(line)
        assert record["trace_id"] == "eval-dry-run"
        assert "task_id" in record
        assert "stage" in record

    report_text = report_path.read_text()
    assert "Skill Forge Evaluation Report" in report_text
    assert "AST Adversarial Interception Rate | 5/5 (100.0%)" in report_text
    assert "Warm-Start Hit Rate | 1/1 (100.0%)" in report_text


def test_every_prepared_tool_passes_its_own_tests():
    tasks = [task for task in load_tasks() if task["category"] == "cold_start"]
    bundles = [DryRunArchitect().synthesize(task["description"], attempt=2) for task in tasks]
    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(lambda bundle: run_in_sandbox(bundle.tool_code, bundle.test_code), bundles))
    assert {b.tool_name: r.stdout for b, r in zip(bundles, results) if not r.passed} == {}


def test_only_hits_count_as_savings(tmp_path):
    harness = EvalHarness(mode="dry-run", output_dir=tmp_path)
    cold = {"task_id": "c", "category": "cold_start", "status": "succeeded", "attempts": 1, "tool_name": "t",
            "zero_shot_pass": True, "duration_ms": 1000.0, "input_tokens": 60, "output_tokens": 40}
    warm = {"task_id": "w", "category": "warm_start", "score": 0.9, "input_tokens": 0, "output_tokens": 0,
            "matched_tool_name": "t", "correct_match": True}
    harness.results = [cold, {**warm, "hit": True, "duration_ms": 10.0}, {**warm, "hit": False, "duration_ms": 90.0}]
    report = harness._render_report()
    assert "| Avg Warm-Start Latency | 10.00 ms |" in report
    assert "| Warm-Start Latency Speedup | 100.0x |" in report

    harness.results = [cold, {**warm, "hit": False, "duration_ms": 90.0}]
    report = harness._render_report()
    for metric in ("Avg Warm-Start Latency", "Warm-Start Latency Speedup", "Warm-Start Token Savings"):
        assert f"| {metric} | n/a |" in report


def test_a_warm_start_miss_does_not_build_a_tool(tmp_path):
    harness = EvalHarness(mode="dry-run", output_dir=tmp_path)
    calls = []
    harness.architect.synthesize = lambda *args: calls.append(args)
    task = next(t for t in load_tasks() if t["category"] == "warm_start")

    result = harness.run_warm_start(task)  # nothing was built before, so there is nothing to find

    assert (result["hit"], result["score"], result["matched_tool_name"]) == (False, None, None)
    assert calls == []
    assert "Warm-Start Hit Rate | 0/1 (0.0%)" in harness.write_report().read_text()
