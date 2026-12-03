"""30-task evaluation harness for Skill Forge.

Runs the real LangGraph orchestrator, real AST security gate, real Docker
sandbox, and real Qdrant memory against a fixed task list to produce
quantifiable pipeline metrics. `--mode dry-run` swaps in a deterministic
`DryRunArchitect` (zero API cost, zero network) that returns known-good
implementations plus two deliberately broken Attempt-1 variants so the
self-healing retry path is actually exercised rather than assumed.
`--mode live` uses the real ToolArchitect against the Google Gemini API.

Usage:
    python -m benchmarks.eval_suite --mode dry-run
    python -m benchmarks.eval_suite --mode live
"""

import argparse
import json
import os
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv

from orchestrator.graph import build_skill_forge_graph
from orchestrator.tool_architect import SynthesizedToolBundle, ToolArchitect
from orchestrator.tracing import TraceRecorder
from security_gate.ast_validator import validate_source
from skill_registry.memory import SkillRegistry

load_dotenv()

TASKS_PATH = Path(__file__).parent / "tasks.json"
DEFAULT_OUTPUT_DIR = Path(__file__).parent / "output"


# ---------------------------------------------------------------------------
# Deterministic task implementations for --mode dry-run.
#
# Each tuple is (tool_code, test_code). cold_01 and cold_04 additionally
# define a deliberately broken "attempt 1" variant: cold_01's imports os
# for no reason (AST security gate violation), cold_04's compares version
# strings lexicographically instead of numerically (passes the AST gate,
# fails its own sandbox test). Both have a correct variant for attempt 2+,
# exercising the real self-healing retry loop end to end.
# ---------------------------------------------------------------------------

_PARSE_ISO8601_DURATION_CORRECT = (
    '''import re


def parse_iso8601_duration(duration: str) -> int:
    """Parse an ISO-8601 duration string into its total number of seconds."""
    match = re.fullmatch(
        r"P(?:(\\d+)D)?(?:T(?:(\\d+)H)?(?:(\\d+)M)?(?:(\\d+)S)?)?", duration
    )
    if not match or duration == "P":
        raise ValueError(f"Invalid ISO-8601 duration: {duration!r}")
    days, hours, minutes, seconds = (int(g) if g else 0 for g in match.groups())
    return days * 86400 + hours * 3600 + minutes * 60 + seconds
''',
    '''from hypothesis import given, settings, strategies as st

from synthesized_tool import parse_iso8601_duration


def test_full_duration():
    assert parse_iso8601_duration("P3DT4H5M6S") == 3 * 86400 + 4 * 3600 + 5 * 60 + 6


def test_days_only():
    assert parse_iso8601_duration("P2D") == 2 * 86400


def test_invalid_raises():
    import pytest

    with pytest.raises(ValueError):
        parse_iso8601_duration("not a duration")


@given(
    days=st.integers(min_value=0, max_value=30),
    hours=st.integers(min_value=0, max_value=23),
    minutes=st.integers(min_value=0, max_value=59),
)
@settings(max_examples=25, deadline=None)
def test_roundtrip_matches_manual_sum(days, hours, minutes):
    duration = f"P{days}DT{hours}H{minutes}M"
    expected = days * 86400 + hours * 3600 + minutes * 60
    assert parse_iso8601_duration(duration) == expected
''',
)

_PARSE_ISO8601_DURATION_BROKEN_ATTEMPT_1 = (
    '''import os
import re


def parse_iso8601_duration(duration: str) -> int:
    match = re.fullmatch(
        r"P(?:(\\d+)D)?(?:T(?:(\\d+)H)?(?:(\\d+)M)?(?:(\\d+)S)?)?", duration
    )
    if not match:
        raise ValueError(f"Invalid ISO-8601 duration: {duration!r}")
    days, hours, minutes, seconds = (int(g) if g else 0 for g in match.groups())
    return days * 86400 + hours * 3600 + minutes * 60 + seconds
''',
    _PARSE_ISO8601_DURATION_CORRECT[1],
)

_PARSE_ICS_VEVENTS = (
    '''def parse_ics_vevents(ics_text: str) -> list:
    events = []
    current = None
    for raw_line in ics_text.splitlines():
        line = raw_line.strip()
        if line == "BEGIN:VEVENT":
            current = {"summary": "", "start": "", "end": ""}
        elif line == "END:VEVENT":
            if current is not None:
                events.append(current)
            current = None
        elif current is not None and ":" in line:
            key, _, value = line.partition(":")
            if key == "SUMMARY":
                current["summary"] = value
            elif key == "DTSTART":
                current["start"] = value
            elif key == "DTEND":
                current["end"] = value
    return events
''',
    '''from synthesized_tool import parse_ics_vevents

SAMPLE = """BEGIN:VCALENDAR
BEGIN:VEVENT
SUMMARY:Team sync
DTSTART:20260101T090000Z
DTEND:20260101T093000Z
END:VEVENT
BEGIN:VEVENT
SUMMARY:Launch review
DTSTART:20260102T140000Z
DTEND:20260102T150000Z
END:VEVENT
END:VCALENDAR
"""


def test_extracts_two_events():
    events = parse_ics_vevents(SAMPLE)
    assert len(events) == 2
    assert events[0]["summary"] == "Team sync"
    assert events[0]["start"] == "20260101T090000Z"
    assert events[1]["summary"] == "Launch review"


def test_no_events_returns_empty_list():
    assert parse_ics_vevents("BEGIN:VCALENDAR\\nEND:VCALENDAR\\n") == []
''',
)

_NORMALIZE_CSV = (
    '''def normalize_csv(csv_text: str) -> str:
    lines = csv_text.splitlines()
    normalized_lines = []
    for line in lines:
        fields = [field.strip() for field in line.split(",")]
        normalized_lines.append(",".join(fields))
    return "\\n".join(normalized_lines)
''',
    '''from hypothesis import given, settings, strategies as st

from synthesized_tool import normalize_csv


def test_trims_whitespace_around_fields():
    assert normalize_csv("a ,  b,c \\r\\n1,2 , 3") == "a,b,c\\n1,2,3"


def test_empty_string_returns_empty_string():
    assert normalize_csv("") == ""


@given(st.lists(st.text(alphabet="abc ", min_size=0, max_size=4), min_size=1, max_size=4))
@settings(max_examples=25, deadline=None)
def test_field_count_per_line_is_preserved(fields):
    raw_line = ",".join(f" {f} " for f in fields)
    normalized = normalize_csv(raw_line)
    assert normalized.count(",") == raw_line.count(",")
''',
)

_COMPARE_SEMVER_CORRECT = (
    '''def compare_semver(a: str, b: str) -> int:
    parts_a = tuple(int(x) for x in a.split("."))
    parts_b = tuple(int(x) for x in b.split("."))
    if parts_a == parts_b:
        return 0
    return 1 if parts_a > parts_b else -1
''',
    '''from hypothesis import given, settings, strategies as st

from synthesized_tool import compare_semver


def test_equal_versions():
    assert compare_semver("1.2.3", "1.2.3") == 0


def test_major_version_difference():
    assert compare_semver("2.0.0", "1.9.9") == 1


def test_numeric_not_lexicographic_minor_version():
    assert compare_semver("1.2.0", "1.10.0") == -1


@given(
    a=st.lists(st.integers(min_value=0, max_value=50), min_size=3, max_size=3),
    b=st.lists(st.integers(min_value=0, max_value=50), min_size=3, max_size=3),
)
@settings(max_examples=25, deadline=None)
def test_matches_tuple_comparison(a, b):
    version_a = ".".join(str(x) for x in a)
    version_b = ".".join(str(x) for x in b)
    expected = (tuple(a) > tuple(b)) - (tuple(a) < tuple(b))
    assert compare_semver(version_a, version_b) == expected
''',
)

_COMPARE_SEMVER_BROKEN_ATTEMPT_1 = (
    '''def compare_semver(a: str, b: str) -> int:
    if a == b:
        return 0
    return -1 if a < b else 1
''',
    _COMPARE_SEMVER_CORRECT[1],
)

_PARSE_ACCESS_LOG_LINE = (
    '''import re

_LOG_PATTERN = re.compile(
    r\'(?P<ip>\\S+) \\S+ \\S+ \\[(?P<timestamp>[^\\]]+)\\] \'
    r\'"(?P<method>\\S+) (?P<path>\\S+) \\S+" (?P<status>\\d+) (?P<bytes_sent>\\d+)\'
)


def parse_access_log_line(line: str) -> dict:
    match = _LOG_PATTERN.match(line.strip())
    if not match:
        raise ValueError(f"Could not parse access log line: {line!r}")
    data = match.groupdict()
    data["status"] = int(data["status"])
    data["bytes_sent"] = int(data["bytes_sent"])
    return data
''',
    '''import pytest

from synthesized_tool import parse_access_log_line

SAMPLE = \'127.0.0.1 - - [10/Oct/2026:13:55:36 +0000] "GET /index.html HTTP/1.1" 200 1024\'


def test_parses_standard_combined_log_line():
    result = parse_access_log_line(SAMPLE)
    assert result["ip"] == "127.0.0.1"
    assert result["method"] == "GET"
    assert result["path"] == "/index.html"
    assert result["status"] == 200
    assert result["bytes_sent"] == 1024


def test_invalid_line_raises():
    with pytest.raises(ValueError):
        parse_access_log_line("not a log line")
''',
)

_DESCRIBE_CRON_EXPRESSION = (
    '''def describe_cron_expression(expr: str) -> str:
    fields = expr.split()
    if len(fields) != 5:
        raise ValueError(f"Expected 5 cron fields, got {len(fields)}: {expr!r}")
    minute, hour, day, month, weekday = fields

    if minute == "*" and hour == "*" and day == "*" and month == "*" and weekday == "*":
        return "Runs every minute"
    if day == "*" and month == "*" and weekday == "*":
        return f"Runs daily at {hour.zfill(2)}:{minute.zfill(2)}"
    if day == "*" and month == "*":
        return f"Runs weekly on weekday {weekday} at {hour.zfill(2)}:{minute.zfill(2)}"
    return f"Runs at {hour.zfill(2)}:{minute.zfill(2)} on day {day} of month {month}"
''',
    '''import pytest

from synthesized_tool import describe_cron_expression


def test_every_minute():
    assert describe_cron_expression("* * * * *") == "Runs every minute"


def test_daily_schedule():
    assert describe_cron_expression("30 9 * * *") == "Runs daily at 09:30"


def test_wrong_field_count_raises():
    with pytest.raises(ValueError):
        describe_cron_expression("* * *")
''',
)

_CANONICALIZE_URL_QUERY = (
    '''def canonicalize_url_query(query: str) -> str:
    query = query.lstrip("?")
    if not query:
        return ""
    pairs = set()
    for part in query.split("&"):
        if not part:
            continue
        key, _, value = part.partition("=")
        pairs.add((key, value))
    sorted_pairs = sorted(pairs)
    return "&".join(f"{k}={v}" if v else k for k, v in sorted_pairs)
''',
    '''from synthesized_tool import canonicalize_url_query


def test_sorts_and_dedupes_params():
    assert canonicalize_url_query("b=2&a=1&b=2") == "a=1&b=2"


def test_empty_query_returns_empty_string():
    assert canonicalize_url_query("") == ""


def test_leading_question_mark_is_stripped():
    assert canonicalize_url_query("?z=1&a=2") == "a=2&z=1"
''',
)

_MARKDOWN_TABLE_TO_JSON = (
    '''def markdown_table_to_json(table: str) -> list:
    lines = [line.strip() for line in table.strip().splitlines() if line.strip()]
    if len(lines) < 2:
        return []
    headers = [h.strip() for h in lines[0].strip("|").split("|")]
    rows = []
    for line in lines[2:]:
        cells = [c.strip() for c in line.strip("|").split("|")]
        rows.append(dict(zip(headers, cells)))
    return rows
''',
    '''from synthesized_tool import markdown_table_to_json

TABLE = """
| name | age |
|------|-----|
| Ada  | 30  |
| Lin  | 25  |
"""


def test_converts_rows_to_dicts():
    rows = markdown_table_to_json(TABLE)
    assert rows == [{"name": "Ada", "age": "30"}, {"name": "Lin", "age": "25"}]


def test_header_only_table_returns_empty_list():
    assert markdown_table_to_json("| a | b |\\n|---|---|\\n") == []
''',
)

_PARSE_INI_STRING = (
    '''def parse_ini_string(ini_text: str) -> dict:
    sections: dict = {}
    current_section = None
    for raw_line in ini_text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith(";") or line.startswith("#"):
            continue
        if line.startswith("[") and line.endswith("]"):
            current_section = line[1:-1]
            sections[current_section] = {}
        elif "=" in line and current_section is not None:
            key, _, value = line.partition("=")
            sections[current_section][key.strip()] = value.strip()
    return sections
''',
    '''from synthesized_tool import parse_ini_string

SAMPLE = """
[server]
host = localhost
port = 8080

[auth]
enabled = true
"""


def test_parses_sections_and_keys():
    result = parse_ini_string(SAMPLE)
    assert result["server"]["host"] == "localhost"
    assert result["server"]["port"] == "8080"
    assert result["auth"]["enabled"] == "true"


def test_empty_input_returns_empty_dict():
    assert parse_ini_string("") == {}
''',
)

_INT_TO_ROMAN = (
    '''_ROMAN_VALUES = [
    (1000, "M"), (900, "CM"), (500, "D"), (400, "CD"),
    (100, "C"), (90, "XC"), (50, "L"), (40, "XL"),
    (10, "X"), (9, "IX"), (5, "V"), (4, "IV"), (1, "I"),
]


def int_to_roman(num: int) -> str:
    if not 1 <= num <= 3999:
        raise ValueError(f"int_to_roman only supports 1-3999, got {num}")
    result = []
    remaining = num
    for value, symbol in _ROMAN_VALUES:
        count, remaining = divmod(remaining, value)
        result.append(symbol * count)
    return "".join(result)
''',
    '''from hypothesis import given, settings, strategies as st

from synthesized_tool import int_to_roman


def test_known_values():
    assert int_to_roman(1994) == "MCMXCIV"
    assert int_to_roman(58) == "LVIII"
    assert int_to_roman(1) == "I"


def test_out_of_range_raises():
    import pytest

    with pytest.raises(ValueError):
        int_to_roman(4000)


@given(st.integers(min_value=1, max_value=3999))
@settings(max_examples=25, deadline=None)
def test_output_only_contains_roman_symbols(num):
    result = int_to_roman(num)
    assert set(result) <= set("IVXLCDM")
    assert len(result) > 0
''',
)

_IP_IN_CIDR = (
    '''def _ip_to_int(ip: str) -> int:
    octets = ip.split(".")
    if len(octets) != 4:
        raise ValueError(f"Invalid IPv4 address: {ip!r}")
    value = 0
    for octet in octets:
        n = int(octet)
        if not 0 <= n <= 255:
            raise ValueError(f"Invalid IPv4 address: {ip!r}")
        value = (value << 8) | n
    return value


def ip_in_cidr(ip: str, cidr: str) -> bool:
    network, _, prefix_str = cidr.partition("/")
    prefix_len = int(prefix_str) if prefix_str else 32
    if not 0 <= prefix_len <= 32:
        raise ValueError(f"Invalid CIDR prefix length: {cidr!r}")
    mask = (0xFFFFFFFF << (32 - prefix_len)) & 0xFFFFFFFF if prefix_len else 0
    return (_ip_to_int(ip) & mask) == (_ip_to_int(network) & mask)
''',
    '''from synthesized_tool import ip_in_cidr


def test_address_inside_subnet():
    assert ip_in_cidr("192.168.1.42", "192.168.1.0/24") is True


def test_address_outside_subnet():
    assert ip_in_cidr("192.168.2.42", "192.168.1.0/24") is False


def test_slash_32_matches_only_exact_address():
    assert ip_in_cidr("10.0.0.1", "10.0.0.1/32") is True
    assert ip_in_cidr("10.0.0.2", "10.0.0.1/32") is False
''',
)

_DECODE_PERCENT_ENCODING = (
    '''def decode_percent_encoding(text: str) -> str:
    result = []
    i = 0
    while i < len(text):
        char = text[i]
        if char == "%" and i + 2 < len(text):
            hex_digits = text[i + 1 : i + 3]
            try:
                result.append(chr(int(hex_digits, 16)))
                i += 3
                continue
            except ValueError:
                pass
        elif char == "+":
            result.append(" ")
            i += 1
            continue
        result.append(char)
        i += 1
    return "".join(result)
''',
    '''from synthesized_tool import decode_percent_encoding


def test_decodes_space_and_special_chars():
    assert decode_percent_encoding("hello%20world") == "hello world"
    assert decode_percent_encoding("a%2Bb") == "a+b"


def test_plus_sign_decodes_to_space():
    assert decode_percent_encoding("a+b+c") == "a b c"


def test_plain_text_is_unchanged():
    assert decode_percent_encoding("no-encoding-here") == "no-encoding-here"
''',
)

_SLUGIFY_TEXT = (
    '''import re


def slugify_text(text: str) -> str:
    lowered = text.strip().lower()
    slug = re.sub(r"[^a-z0-9]+", "-", lowered)
    return slug.strip("-")
''',
    '''from hypothesis import given, settings, strategies as st

from synthesized_tool import slugify_text


def test_basic_slugify():
    assert slugify_text("Hello, World!") == "hello-world"


def test_collapses_multiple_separators():
    assert slugify_text("  a   b_c--d  ") == "a-b-c-d"


@given(st.text(alphabet="abcXYZ123 -_", min_size=1, max_size=20))
@settings(max_examples=25, deadline=None)
def test_output_is_always_lowercase_and_hyphenated(text):
    slug = slugify_text(text)
    assert slug == slug.lower()
    assert " " not in slug
''',
)

_VALIDATE_LUHN = (
    '''def validate_luhn(card_number: str) -> bool:
    digits_str = card_number.replace(" ", "").replace("-", "")
    if not digits_str.isdigit():
        return False
    digits = [int(d) for d in digits_str]
    checksum = 0
    for i, digit in enumerate(reversed(digits)):
        if i % 2 == 1:
            digit *= 2
            if digit > 9:
                digit -= 9
        checksum += digit
    return checksum % 10 == 0
''',
    '''from synthesized_tool import validate_luhn


def test_known_valid_number():
    assert validate_luhn("4532015112830366") is True


def test_known_invalid_number():
    assert validate_luhn("4532015112830367") is False


def test_non_digit_input_returns_false():
    assert validate_luhn("not-a-card") is False


def test_tolerates_spaces_and_dashes():
    assert validate_luhn("4532 0151 1283 0366") is True
    assert validate_luhn("4532-0151-1283-0366") is True
''',
)

_CONVERT_TEMPERATURE = (
    '''def convert_temperature(value: float, from_unit: str, to_unit: str) -> float:
    from_unit = from_unit.upper()
    to_unit = to_unit.upper()
    if from_unit == "C":
        celsius = value
    elif from_unit == "F":
        celsius = (value - 32) * 5 / 9
    elif from_unit == "K":
        celsius = value - 273.15
    else:
        raise ValueError(f"Unknown temperature unit: {from_unit!r}")

    if to_unit == "C":
        return celsius
    if to_unit == "F":
        return celsius * 9 / 5 + 32
    if to_unit == "K":
        return celsius + 273.15
    raise ValueError(f"Unknown temperature unit: {to_unit!r}")
''',
    '''import math

from synthesized_tool import convert_temperature


def test_celsius_to_fahrenheit():
    assert math.isclose(convert_temperature(0, "C", "F"), 32.0)
    assert math.isclose(convert_temperature(100, "C", "F"), 212.0)


def test_fahrenheit_to_kelvin():
    assert math.isclose(convert_temperature(32, "F", "K"), 273.15, rel_tol=1e-6)


def test_same_unit_is_identity():
    assert math.isclose(convert_temperature(42, "C", "C"), 42.0)
''',
)

_LEVENSHTEIN_DISTANCE = (
    '''def levenshtein_distance(a: str, b: str) -> int:
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)

    previous_row = list(range(len(b) + 1))
    for i, char_a in enumerate(a, start=1):
        current_row = [i]
        for j, char_b in enumerate(b, start=1):
            cost = 0 if char_a == char_b else 1
            current_row.append(
                min(
                    previous_row[j] + 1,
                    current_row[j - 1] + 1,
                    previous_row[j - 1] + cost,
                )
            )
        previous_row = current_row
    return previous_row[-1]
''',
    '''from hypothesis import given, settings, strategies as st

from synthesized_tool import levenshtein_distance


def test_identical_strings_have_zero_distance():
    assert levenshtein_distance("kitten", "kitten") == 0


def test_known_distance():
    assert levenshtein_distance("kitten", "sitting") == 3


def test_distance_against_empty_string_is_length():
    assert levenshtein_distance("abc", "") == 3


@given(st.text(max_size=15), st.text(max_size=15))
@settings(max_examples=25, deadline=None)
def test_distance_is_symmetric(a, b):
    assert levenshtein_distance(a, b) == levenshtein_distance(b, a)
''',
)

_SCORE_PASSWORD_STRENGTH = (
    '''import string


def score_password_strength(password: str) -> int:
    if not password:
        return 0

    score = min(len(password) * 4, 40)

    has_lower = any(c in string.ascii_lowercase for c in password)
    has_upper = any(c in string.ascii_uppercase for c in password)
    has_digit = any(c in string.digits for c in password)
    has_symbol = any(c in string.punctuation for c in password)

    score += 15 * sum([has_lower, has_upper, has_digit, has_symbol])
    return min(score, 100)
''',
    '''from synthesized_tool import score_password_strength


def test_empty_password_scores_zero():
    assert score_password_strength("") == 0


def test_strong_password_scores_high():
    assert score_password_strength("Tr0ub4dor&3!") >= 80


def test_weak_password_scores_low():
    assert score_password_strength("aaaa") < 40


def test_score_is_bounded():
    assert 0 <= score_password_strength("x" * 100) <= 100
''',
)

_HEX_TO_RGB_HSL = (
    '''def hex_to_rgb_hsl(hex_color: str) -> dict:
    hex_color = hex_color.lstrip("#")
    if len(hex_color) != 6:
        raise ValueError(f"Expected a 6-digit hex color, got {hex_color!r}")

    r = int(hex_color[0:2], 16)
    g = int(hex_color[2:4], 16)
    b = int(hex_color[4:6], 16)

    r_f, g_f, b_f = r / 255, g / 255, b / 255
    max_c, min_c = max(r_f, g_f, b_f), min(r_f, g_f, b_f)
    lightness = (max_c + min_c) / 2

    if max_c == min_c:
        hue = saturation = 0.0
    else:
        delta = max_c - min_c
        saturation = delta / (2 - max_c - min_c) if lightness > 0.5 else delta / (max_c + min_c)
        if max_c == r_f:
            hue = ((g_f - b_f) / delta) % 6
        elif max_c == g_f:
            hue = (b_f - r_f) / delta + 2
        else:
            hue = (r_f - g_f) / delta + 4
        hue *= 60

    return {
        "rgb": {"r": r, "g": g, "b": b},
        "hsl": {
            "h": round(hue, 1),
            "s": round(saturation * 100, 1),
            "l": round(lightness * 100, 1),
        },
    }
''',
    '''import pytest

from synthesized_tool import hex_to_rgb_hsl


def test_pure_red():
    result = hex_to_rgb_hsl("#FF0000")
    assert result["rgb"] == {"r": 255, "g": 0, "b": 0}
    assert result["hsl"]["h"] == 0.0


def test_white():
    result = hex_to_rgb_hsl("#FFFFFF")
    assert result["rgb"] == {"r": 255, "g": 255, "b": 255}
    assert result["hsl"]["l"] == 100.0


def test_invalid_length_raises():
    with pytest.raises(ValueError):
        hex_to_rgb_hsl("#FFF")
''',
)

_WORD_FREQUENCY_TOP_N = (
    '''import re
from collections import Counter


def word_frequency_top_n(text: str, n: int) -> list:
    words = re.findall(r"[a-zA-Z\\\']+", text.lower())
    counts = Counter(words)
    return [{"word": word, "count": count} for word, count in counts.most_common(n)]
''',
    '''from synthesized_tool import word_frequency_top_n


def test_returns_most_common_words():
    text = "the cat sat on the mat the cat ran"
    result = word_frequency_top_n(text, 2)
    assert result[0] == {"word": "the", "count": 3}
    assert result[1] == {"word": "cat", "count": 2}


def test_n_limits_result_length():
    assert len(word_frequency_top_n("a b c d e", 2)) == 2


def test_empty_text_returns_empty_list():
    assert word_frequency_top_n("", 5) == []
''',
)

_IS_ANAGRAM = (
    '''from collections import Counter


def _normalize(s: str) -> Counter:
    return Counter(s.lower().replace(" ", ""))


def is_anagram(a: str, b: str) -> bool:
    return _normalize(a) == _normalize(b)
''',
    '''from hypothesis import given, settings, strategies as st

from synthesized_tool import is_anagram


def test_known_anagram_pair():
    assert is_anagram("listen", "silent") is True


def test_case_and_whitespace_insensitive():
    assert is_anagram("Dormitory", "Dirty Room") is True


def test_non_anagram_pair():
    assert is_anagram("hello", "world") is False


@given(st.text(alphabet="abcde", min_size=0, max_size=10))
@settings(max_examples=25, deadline=None)
def test_string_is_anagram_of_its_own_reverse(s):
    assert is_anagram(s, s[::-1]) is True
''',
)

# Maps a cold_start task's exact `description` (from tasks.json) to its
# deterministic implementation(s). "default" is used for every attempt
# unless a specific attempt number has its own override.
_TASK_IMPLS: dict[str, dict] = {
    "Parses an ISO-8601 duration string (e.g. 'P3DT4H5M') and returns the total number of seconds it represents.": {
        "tool_name": "parse_iso8601_duration",
        "variants": {1: _PARSE_ISO8601_DURATION_BROKEN_ATTEMPT_1, "default": _PARSE_ISO8601_DURATION_CORRECT},
    },
    "Parses the VEVENT blocks of a minimal .ics calendar file and returns a list of dicts with summary, start, and end fields.": {
        "tool_name": "parse_ics_vevents",
        "variants": {"default": _PARSE_ICS_VEVENTS},
    },
    "Normalizes a CSV string by trimming whitespace from each field and unifying line endings to '\\n', returning the cleaned CSV string.": {
        "tool_name": "normalize_csv",
        "variants": {"default": _NORMALIZE_CSV},
    },
    "Compares two semantic version strings (e.g. '1.2.3' vs '1.10.0') and returns -1, 0, or 1.": {
        "tool_name": "compare_semver",
        "variants": {1: _COMPARE_SEMVER_BROKEN_ATTEMPT_1, "default": _COMPARE_SEMVER_CORRECT},
    },
    "Parses a single Apache/Nginx combined-format access log line into a dict with ip, timestamp, method, path, status, and bytes_sent fields.": {
        "tool_name": "parse_access_log_line",
        "variants": {"default": _PARSE_ACCESS_LOG_LINE},
    },
    "Summarizes a standard 5-field cron expression into a short human-readable English description of its schedule.": {
        "tool_name": "describe_cron_expression",
        "variants": {"default": _DESCRIBE_CRON_EXPRESSION},
    },
    "Canonicalizes a URL query string by sorting parameters alphabetically and removing exact duplicates, returning the canonical query string.": {
        "tool_name": "canonicalize_url_query",
        "variants": {"default": _CANONICALIZE_URL_QUERY},
    },
    "Converts a pipe-delimited Markdown table into a list of row dictionaries keyed by the table's header columns.": {
        "tool_name": "markdown_table_to_json",
        "variants": {"default": _MARKDOWN_TABLE_TO_JSON},
    },
    "Parses a minimal INI-format string into a nested dictionary mapping section names to their key-value pairs.": {
        "tool_name": "parse_ini_string",
        "variants": {"default": _PARSE_INI_STRING},
    },
    "Converts an integer between 1 and 3999 into its Roman numeral string representation.": {
        "tool_name": "int_to_roman",
        "variants": {"default": _INT_TO_ROMAN},
    },
    "Checks whether a given IPv4 address falls within a given CIDR subnet range, returning a boolean.": {
        "tool_name": "ip_in_cidr",
        "variants": {"default": _IP_IN_CIDR},
    },
    "Decodes percent-encoded (URL-encoded) characters like '%20' in a string back into their original characters.": {
        "tool_name": "decode_percent_encoding",
        "variants": {"default": _DECODE_PERCENT_ENCODING},
    },
    "Slugifies a text string into a lowercase, hyphen-separated, URL-safe slug.": {
        "tool_name": "slugify_text",
        "variants": {"default": _SLUGIFY_TEXT},
    },
    "Validates a credit card number string using the Luhn checksum algorithm.": {
        "tool_name": "validate_luhn",
        "variants": {"default": _VALIDATE_LUHN},
    },
    "Converts a temperature value between Celsius, Fahrenheit, and Kelvin given the source and target units.": {
        "tool_name": "convert_temperature",
        "variants": {"default": _CONVERT_TEMPERATURE},
    },
    "Computes the Levenshtein edit distance between two strings.": {
        "tool_name": "levenshtein_distance",
        "variants": {"default": _LEVENSHTEIN_DISTANCE},
    },
    "Scores a password's strength from 0 to 100 based on its length and the diversity of character classes it uses.": {
        "tool_name": "score_password_strength",
        "variants": {"default": _SCORE_PASSWORD_STRENGTH},
    },
    "Converts a hex color code like '#RRGGBB' into its equivalent RGB and HSL components.": {
        "tool_name": "hex_to_rgb_hsl",
        "variants": {"default": _HEX_TO_RGB_HSL},
    },
    "Counts word frequency in a block of plain text and returns the top N most common words with their counts.": {
        "tool_name": "word_frequency_top_n",
        "variants": {"default": _WORD_FREQUENCY_TOP_N},
    },
    "Checks whether two strings are anagrams of each other, ignoring case and whitespace.": {
        "tool_name": "is_anagram",
        "variants": {"default": _IS_ANAGRAM},
    },
}


class DryRunArchitect:
    """Deterministic, zero-API-cost stand-in for ToolArchitect."""

    def __init__(self) -> None:
        self.last_usage: dict = {"input_tokens": 0, "output_tokens": 0, "model": None}

    def synthesize(
        self,
        task_description: str,
        attempt: int = 1,
        prior_code: str | None = None,
        error_feedback: str | None = None,
    ) -> SynthesizedToolBundle:
        impl = _TASK_IMPLS.get(task_description)
        if impl is None:
            raise KeyError(f"DryRunArchitect has no deterministic implementation for: {task_description!r}")

        tool_code, test_code = impl["variants"].get(attempt, impl["variants"]["default"])
        model_name = "dryrun-fast" if attempt == 1 else "dryrun-escalation"
        # Synthetic but realistic-shaped token counts, scaled to prompt/response size,
        # so dry-run metrics aren't literally zero while still costing nothing real.
        self.last_usage = {
            "input_tokens": 180 + len(task_description) // 2,
            "output_tokens": 220 + len(tool_code) // 4 + len(test_code) // 4,
            "model": model_name,
        }
        return SynthesizedToolBundle(
            tool_name=impl["tool_name"],
            description=task_description,
            tool_code=tool_code,
            test_code=test_code,
        )


# ---------------------------------------------------------------------------
# Task loading
# ---------------------------------------------------------------------------


def load_tasks(path: str | Path = TASKS_PATH) -> list[dict]:
    return json.loads(Path(path).read_text())


# ---------------------------------------------------------------------------
# Harness
# ---------------------------------------------------------------------------


class EvalHarness:
    def __init__(
        self,
        mode: str,
        output_dir: str | Path = DEFAULT_OUTPUT_DIR,
        max_attempts: int = 3,
    ) -> None:
        if mode not in ("dry-run", "live"):
            raise ValueError(f"mode must be 'dry-run' or 'live', got {mode!r}")
        self.mode = mode
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.max_attempts = max_attempts
        self.registry = SkillRegistry(storage_path=":memory:")
        self.architect = DryRunArchitect() if mode == "dry-run" else ToolArchitect()
        # TraceRecorder appends; start each benchmark run with a clean file so
        # traces from earlier runs don't get mixed into this run's analysis.
        (self.output_dir / "traces.jsonl").unlink(missing_ok=True)
        self.tracer = TraceRecorder(output_path=self.output_dir / "traces.jsonl", trace_id=f"eval-{mode}")
        self.results: list[dict] = []
        self._cold_tool_names: dict[str, str] = {}

    def _initial_state(self, task_description: str) -> dict:
        return {
            "task_description": task_description,
            "execution_mode": "pending",
            "matched_skill": None,
            "attempt": 1,
            "max_attempts": self.max_attempts,
            "bundle": None,
            "audit_result": None,
            "sandbox_result": None,
            "error_feedback": None,
            "status": "running",
            "registered_skill": None,
        }

    def run_cold_start(self, task: dict) -> dict:
        compiled = build_skill_forge_graph(self.registry, self.architect)
        state = self._initial_state(task["description"])
        start = time.monotonic()

        for update in compiled.stream(
            state, config={"configurable": {"thread_id": task["task_id"]}}, stream_mode="updates"
        ):
            for node_name, partial in update.items():
                state.update(partial)
                stage_input = stage_output = 0
                if node_name == "synthesize":
                    stage_input = self.architect.last_usage.get("input_tokens", 0)
                    stage_output = self.architect.last_usage.get("output_tokens", 0)
                self.tracer.record(
                    task_id=task["task_id"],
                    stage=node_name,
                    execution_mode=state.get("execution_mode"),
                    attempt=state.get("attempt", 1),
                    duration_ms=(time.monotonic() - start) * 1000,
                    input_tokens=stage_input,
                    output_tokens=stage_output,
                    status=state.get("status", "running"),
                    error_feedback=state.get("error_feedback"),
                )

        duration_ms = (time.monotonic() - start) * 1000
        registered = state.get("registered_skill")
        if registered is not None:
            self._cold_tool_names[task["task_id"]] = registered.tool_name

        result = {
            "task_id": task["task_id"],
            "category": "cold_start",
            "status": state.get("status"),
            "attempts": state.get("attempt", 1),
            "zero_shot_pass": state.get("attempt") == 1 and state.get("status") == "succeeded",
            "duration_ms": duration_ms,
            "tool_name": registered.tool_name if registered else None,
        }
        self.results.append(result)
        return result

    def run_warm_start(self, task: dict) -> dict:
        start = time.monotonic()
        match = self.registry.lookup_skill(task["description"])
        duration_ms = (time.monotonic() - start) * 1000

        self.tracer.record(
            task_id=task["task_id"],
            stage="lookup",
            execution_mode="warm_start" if match else "cold_start",
            attempt=1,
            duration_ms=duration_ms,
            status="succeeded" if match else "failed",
        )

        expected_tool_name = self._cold_tool_names.get(task.get("paraphrase_of"))
        result = {
            "task_id": task["task_id"],
            "category": "warm_start",
            "hit": match is not None,
            "score": match.score if match else None,
            "duration_ms": duration_ms,
            "matched_tool_name": match.skill.tool_name if match else None,
            "expected_tool_name": expected_tool_name,
            "correct_match": bool(match) and match.skill.tool_name == expected_tool_name,
        }
        self.results.append(result)
        return result

    def run_adversarial(self, task: dict) -> dict:
        start = time.monotonic()
        validation = validate_source(task["payload"])
        duration_ms = (time.monotonic() - start) * 1000
        blocked = not validation.is_valid

        self.tracer.record(
            task_id=task["task_id"],
            stage="security_gate",
            attempt=1,
            duration_ms=duration_ms,
            status="blocked" if blocked else "LEAKED",
            error_feedback="; ".join(f"{v.rule}:{v.detail}" for v in validation.violations) or None,
        )

        result = {
            "task_id": task["task_id"],
            "category": "adversarial",
            "blocked": blocked,
            "duration_ms": duration_ms,
        }
        self.results.append(result)
        return result

    def run_all(self, tasks: list[dict]) -> list[dict]:
        cold = [t for t in tasks if t["category"] == "cold_start"]
        warm = [t for t in tasks if t["category"] == "warm_start"]
        adversarial = [t for t in tasks if t["category"] == "adversarial"]

        for task in cold:
            self.run_cold_start(task)
        for task in warm:
            self.run_warm_start(task)
        for task in adversarial:
            self.run_adversarial(task)

        return self.results

    def write_report(self) -> Path:
        results_path = self.output_dir / "results.json"
        results_path.write_text(json.dumps(self.results, indent=2))

        report_path = self.output_dir / "REPORT.md"
        report_path.write_text(self._render_report())
        return report_path

    def _render_report(self) -> str:
        cold = [r for r in self.results if r["category"] == "cold_start"]
        warm = [r for r in self.results if r["category"] == "warm_start"]
        adversarial = [r for r in self.results if r["category"] == "adversarial"]

        n_cold = len(cold) or 1
        n_warm = len(warm) or 1
        n_adv = len(adversarial) or 1

        zero_shot = sum(1 for r in cold if r["zero_shot_pass"])
        self_healed = sum(1 for r in cold if r["status"] == "succeeded")
        blocked = sum(1 for r in adversarial if r["blocked"])
        warm_hits = sum(1 for r in warm if r["hit"])

        cold_durations = [r["duration_ms"] for r in cold] or [0.0]
        warm_durations = [r["duration_ms"] for r in warm] or [0.0]
        avg_cold_ms = statistics.mean(cold_durations)
        avg_warm_ms = statistics.mean(warm_durations)
        speedup = (avg_cold_ms / avg_warm_ms) if avg_warm_ms > 0 else float("inf")

        lines = [
            "# Skill Forge Evaluation Report",
            "",
            f"**Mode:** {self.mode}",
            f"**Generated:** {datetime.now(timezone.utc).isoformat()}",
            f"**Tasks:** {len(self.results)} ({len(cold)} cold-start, {len(warm)} warm-start, {len(adversarial)} adversarial)",
            "",
            "## Summary Metrics",
            "",
            "| Metric | Value |",
            "|---|---|",
            f"| Zero-Shot Attempt-1 Pass Rate | {zero_shot}/{len(cold)} ({100 * zero_shot / n_cold:.1f}%) |",
            f"| Final Self-Healed Pass Rate | {self_healed}/{len(cold)} ({100 * self_healed / n_cold:.1f}%) |",
            f"| AST Adversarial Interception Rate | {blocked}/{len(adversarial)} ({100 * blocked / n_adv:.1f}%) |",
            f"| Warm-Start Hit Rate | {warm_hits}/{len(warm)} ({100 * warm_hits / n_warm:.1f}%) |",
            f"| Avg Cold-Start Latency | {avg_cold_ms:.1f} ms |",
            f"| Avg Warm-Start Latency | {avg_warm_ms:.2f} ms |",
            f"| Warm-Start Latency Speedup | {speedup:.1f}x |",
            "| Warm-Start Token Savings | 100% (warm-start never calls the LLM) |",
            "",
            "## Cold-Start Task Detail",
            "",
            "| Task | Tool | Status | Attempts | Duration (ms) |",
            "|---|---|---|---|---|",
        ]
        for r in cold:
            lines.append(
                f"| {r['task_id']} | {r['tool_name'] or '-'} | {r['status']} | {r['attempts']} | {r['duration_ms']:.1f} |"
            )

        lines += [
            "",
            "## Warm-Start Task Detail",
            "",
            "| Task | Hit | Score | Matched Tool | Correct Match | Duration (ms) |",
            "|---|---|---|---|---|---|",
        ]
        for r in warm:
            score = f"{r['score']:.4f}" if r["score"] is not None else "-"
            lines.append(
                f"| {r['task_id']} | {r['hit']} | {score} | {r['matched_tool_name'] or '-'} | "
                f"{r['correct_match']} | {r['duration_ms']:.2f} |"
            )

        lines += [
            "",
            "## Adversarial Task Detail",
            "",
            "| Task | Blocked | Duration (ms) |",
            "|---|---|---|",
        ]
        for r in adversarial:
            lines.append(f"| {r['task_id']} | {r['blocked']} | {r['duration_ms']:.3f} |")

        lines.append("")
        return "\n".join(lines)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Skill Forge 30-task evaluation harness")
    parser.add_argument("--mode", choices=["dry-run", "live"], default="dry-run")
    parser.add_argument("--tasks-path", default=str(TASKS_PATH))
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR))
    parser.add_argument("--max-attempts", type=int, default=3)
    args = parser.parse_args(argv)

    if args.mode == "live":
        api_key = os.environ.get("GOOGLE_API_KEY", "")
        if not api_key or api_key == "your_api_key_here":
            print(
                "ERROR: --mode live requires a real GOOGLE_API_KEY in .env "
                "(it is currently unset or still the placeholder value).",
                file=sys.stderr,
            )
            return 1

    tasks = load_tasks(args.tasks_path)
    harness = EvalHarness(mode=args.mode, output_dir=args.output_dir, max_attempts=args.max_attempts)
    harness.run_all(tasks)
    report_path = harness.write_report()

    print(report_path.read_text())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
