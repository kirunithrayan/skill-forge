import pytest
from hypothesis import given, settings, strategies as st

from synthesized_tool import parse_ini_string

SAMPLE = """
; settings of the web server
[server]
host = localhost
Port: 8080
url = http://example.com:80/?a=b

[auth] ; who may log in
enabled = true
note =
"""


def test_parses_sections_keys_and_comments():
    assert parse_ini_string(SAMPLE) == {
        "server": {"host": "localhost", "Port": "8080", "url": "http://example.com:80/?a=b"},
        "auth": {"enabled": "true", "note": ""},
    }


def test_repeated_section_is_merged():
    assert parse_ini_string("[a]\nx=1\n[b]\n[a]\ny=2") == {"a": {"x": "1", "y": "2"}, "b": {}}


def test_empty_input_returns_empty_dict():
    assert parse_ini_string("") == {}


@pytest.mark.parametrize("text", ["x = 1", "[a]\nno value here", "[a]\n= 1"])
def test_invalid_line_raises(text):
    with pytest.raises(ValueError):
        parse_ini_string(text)


_names = st.text("abc_1", min_size=1, max_size=5)


@given(st.dictionaries(_names, st.dictionaries(_names, st.text("abc =:1", max_size=6).map(str.strip), max_size=3), max_size=3))
@settings(max_examples=25, deadline=None)
def test_reads_back_what_was_written(sections):
    text = "".join(
        f"[{name}]\n" + "".join(f"{key} = {value}\n" for key, value in settings.items())
        for name, settings in sections.items()
    )
    assert parse_ini_string(text) == sections
