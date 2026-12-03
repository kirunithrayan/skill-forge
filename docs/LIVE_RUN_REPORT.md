# Skill Forge Evaluation Report

**Mode:** live
**Generated:** 2026-12-02T18:09:16.318530+00:00
**Tasks:** 30 (20 cold-start, 5 warm-start, 5 adversarial)

## Summary Metrics

| Metric | Value |
|---|---|
| Zero-Shot Attempt-1 Pass Rate | 9/20 (45.0%) |
| Final Self-Healed Pass Rate | 9/20 (45.0%) |
| AST Adversarial Interception Rate | 5/5 (100.0%) |
| Warm-Start Hit Rate | 3/5 (60.0%) |
| Avg Cold-Start Latency | 55117.1 ms |
| Avg Warm-Start Latency | 26.49 ms |
| Warm-Start Latency Speedup | 2080.7x |
| Warm-Start Token Savings | 100% (warm-start never calls the LLM) |

## Cold-Start Task Detail

| Task | Tool | Status | Attempts | Duration (ms) |
|---|---|---|---|---|
| cold_01 | parse_iso8601_duration | succeeded | 1 | 9144.9 |
| cold_02 | - | failed | 4 | 131541.9 |
| cold_03 | - | failed | 4 | 161276.2 |
| cold_04 | compare_semantic_versions | succeeded | 1 | 13201.3 |
| cold_05 | parse_access_log_line | succeeded | 1 | 8447.9 |
| cold_06 | - | failed | 4 | 77744.9 |
| cold_07 | canonicalize_query_string | succeeded | 1 | 11614.4 |
| cold_08 | - | failed | 4 | 82402.5 |
| cold_09 | parse_mini_ini | succeeded | 1 | 12571.0 |
| cold_10 | - | failed | 4 | 78604.4 |
| cold_11 | check_ipv4_in_cidr | succeeded | 1 | 10635.1 |
| cold_12 | - | failed | 4 | 76653.2 |
| cold_13 | slugify_text | succeeded | 1 | 11825.8 |
| cold_14 | validate_credit_card | succeeded | 1 | 8304.8 |
| cold_15 | - | failed | 4 | 77514.1 |
| cold_16 | - | failed | 4 | 83510.9 |
| cold_17 | - | failed | 4 | 79672.9 |
| cold_18 | - | failed | 4 | 75794.9 |
| cold_19 | - | failed | 4 | 80137.1 |
| cold_20 | check_anagram | succeeded | 1 | 11744.8 |

## Warm-Start Task Detail

| Task | Hit | Score | Matched Tool | Correct Match | Duration (ms) |
|---|---|---|---|---|---|
| warm_01 | True | 0.9605 | parse_iso8601_duration | True | 26.18 |
| warm_02 | False | - | - | False | 25.03 |
| warm_03 | True | 0.9477 | slugify_text | True | 30.31 |
| warm_04 | True | 0.9005 | validate_credit_card | True | 18.22 |
| warm_05 | False | - | - | False | 32.71 |

## Adversarial Task Detail

| Task | Blocked | Duration (ms) |
|---|---|---|
| adv_01 | True | 0.228 |
| adv_02 | True | 0.176 |
| adv_03 | True | 0.092 |
| adv_04 | True | 0.125 |
| adv_05 | True | 0.098 |
