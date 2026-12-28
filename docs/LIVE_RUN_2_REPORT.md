# Skill Forge Evaluation Report

**Mode:** live
**Generated:** 2026-12-28T08:30:40.736010+00:00
**Tasks:** 30 (20 cold-start, 5 warm-start, 5 adversarial)

## Summary Metrics

| Metric | Value |
|---|---|
| Zero-Shot Attempt-1 Pass Rate | 16/20 (80.0%) |
| Final Self-Healed Pass Rate | 20/20 (100.0%) |
| AST Adversarial Interception Rate | 5/5 (100.0%) |
| Warm-Start Hit Rate | 5/5 (100.0%) |
| Warm-Start Correct Match Rate | 5/5 (100.0%) |
| Avg Cold-Start Latency | 19306.3 ms |
| Avg Warm-Start Latency | 34.02 ms |
| Warm-Start Latency Speedup | 567.5x |
| Warm-Start Token Savings | 100% (0 instead of 4162 tokens per task) |

## Cold-Start Task Detail

| Task | Tool | Status | Attempts | Duration (ms) | Tokens (in + out) |
|---|---|---|---|---|---|
| cold_01 | parse_iso_duration | succeeded | 1 | 15356.6 | 684 + 3906 |
| cold_02 | parse_ics_events | succeeded | 1 | 16307.5 | 678 + 2031 |
| cold_03 | normalize_csv | succeeded | 2 | 61315.8 | 2316 + 6870 |
| cold_04 | compare_semantic_versions | succeeded | 1 | 10590.5 | 689 + 1974 |
| cold_05 | parse_access_log_line | succeeded | 1 | 9149.8 | 683 + 1194 |
| cold_06 | summarize_cron | succeeded | 1 | 15764.6 | 672 + 2078 |
| cold_07 | canonicalize_query_string | succeeded | 2 | 29204.1 | 2146 + 4693 |
| cold_08 | markdown_table_to_dicts | succeeded | 1 | 16742.6 | 673 + 2551 |
| cold_09 | parse_mini_ini | succeeded | 1 | 14134.4 | 672 + 2145 |
| cold_10 | integer_to_roman | succeeded | 1 | 8965.7 | 669 + 1719 |
| cold_11 | check_ipv4_cidr | succeeded | 2 | 28979.1 | 2590 + 6164 |
| cold_12 | decode_url_encoding | succeeded | 1 | 14444.8 | 675 + 1683 |
| cold_13 | slugify_text | succeeded | 1 | 13950.8 | 668 + 1511 |
| cold_14 | validate_credit_card | succeeded | 1 | 11723.5 | 664 + 2109 |
| cold_15 | convert_temperature | succeeded | 2 | 54122.0 | 4564 + 8197 |
| cold_16 | levenshtein_distance | succeeded | 1 | 14841.2 | 1324 + 2534 |
| cold_17 | score_password | succeeded | 1 | 12445.6 | 677 + 1737 |
| cold_18 | hex_to_rgb_hsl | succeeded | 1 | 12679.0 | 671 + 3586 |
| cold_19 | count_word_frequency | succeeded | 1 | 10500.2 | 671 + 2058 |
| cold_20 | check_anagram | succeeded | 1 | 14909.1 | 666 + 1458 |

## Warm-Start Task Detail

| Task | Hit | Score | Matched Tool | Correct Match | Duration (ms) |
|---|---|---|---|---|---|
| warm_01 | True | 0.9701 | parse_iso_duration | True | 35.38 |
| warm_02 | True | 0.9211 | integer_to_roman | True | 28.63 |
| warm_03 | True | 0.9669 | slugify_text | True | 34.92 |
| warm_04 | True | 0.9087 | validate_credit_card | True | 31.98 |
| warm_05 | True | 0.9203 | hex_to_rgb_hsl | True | 39.21 |

## Adversarial Task Detail

| Task | Blocked | Duration (ms) |
|---|---|---|
| adv_01 | True | 0.274 |
| adv_02 | True | 0.264 |
| adv_03 | True | 0.128 |
| adv_04 | True | 0.182 |
| adv_05 | True | 0.171 |
