import pytest
from hypothesis import given, settings, strategies as st

from synthesized_tool import parse_access_log_line

SAMPLE = (
    '127.0.0.1 - ada [10/Oct/2026:13:55:36 +0000] "GET /index.html HTTP/1.1" 200 1024 '
    '"https://example.com/" "Mozilla/5.0 (X11; Linux)"'
)


def test_parses_every_field_of_a_combined_log_line():
    assert parse_access_log_line(SAMPLE) == {
        "ip": "127.0.0.1",
        "timestamp": "10/Oct/2026:13:55:36 +0000",
        "method": "GET",
        "path": "/index.html",
        "status": 200,
        "bytes_sent": 1024,
    }


def test_missing_size_is_zero():
    line = '::1 - - [10/Oct/2026:13:55:36 +0000] "GET /a HTTP/1.1" 304 - "-" "curl"'
    result = parse_access_log_line(line)
    assert (result["ip"], result["status"], result["bytes_sent"]) == ("::1", 304, 0)


@pytest.mark.parametrize("request_text", ["-", "", r"\x16\x03\x01"])
def test_line_without_a_readable_request(request_text):
    result = parse_access_log_line(f'1.2.3.4 - - [10/Oct/2026:13:55:36 +0000] "{request_text}" 408 0 "-" "-"')
    assert (result["method"], result["path"], result["status"]) == (None, None, 408)


@pytest.mark.parametrize("line", ["", "not a log line", '1.2.3.4 - - [x] "GET / HTTP/1.1" 200'])
def test_invalid_line_raises(line):
    with pytest.raises(ValueError):
        parse_access_log_line(line)


@given(st.sampled_from(["GET", "POST", "DELETE"]), st.integers(100, 599), st.integers(0, 10**9))
@settings(max_examples=25, deadline=None)
def test_values_survive(method, status, size):
    result = parse_access_log_line(f'10.0.0.1 - - [t] "{method} /x?y=1 HTTP/2" {status} {size}')
    assert (result["method"], result["status"], result["bytes_sent"]) == (method, status, size)
