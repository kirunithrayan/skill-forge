import json

from benchmarks.eval_suite import EvalHarness, _TASK_IMPLS, load_tasks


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


def test_dry_run_implementations_cover_every_cold_start_task():
    tasks = load_tasks()
    cold_descriptions = {t["description"] for t in tasks if t["category"] == "cold_start"}
    impl_descriptions = set(_TASK_IMPLS.keys())

    assert cold_descriptions == impl_descriptions, (
        f"missing: {cold_descriptions - impl_descriptions}, "
        f"orphaned: {impl_descriptions - cold_descriptions}"
    )

    by_description = {t["description"]: t for t in tasks if t["category"] == "cold_start"}
    for description, impl in _TASK_IMPLS.items():
        assert impl["tool_name"] == by_description[description]["tool_name"]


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
