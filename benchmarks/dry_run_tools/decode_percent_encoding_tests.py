import pytest
from hypothesis import given, settings, strategies as st

from synthesized_tool import decode_percent_encoding


@pytest.mark.parametrize("encoded, decoded", [
    ("hello%20world", "hello world"),
    ("a%2Bb", "a+b"),
    ("a+b+c", "a b c"),
    ("caf%C3%A9", "café"),
    ("%e2%82%ac5", "€5"),
    ("no-encoding-here", "no-encoding-here"),
    ("", ""),
])
def test_known_values(encoded, decoded):
    assert decode_percent_encoding(encoded) == decoded


@pytest.mark.parametrize("text", ["100%", "% 1", "%zz", "%4"])
def test_incomplete_codes_are_left_alone(text):
    assert decode_percent_encoding(text) == text


@given(st.text(alphabet="az %+&é€😀", max_size=10))
@settings(max_examples=25, deadline=None)
def test_decodes_any_encoded_text(text):
    encoded = "".join(f"%{byte:02X}" for byte in text.encode("utf-8"))
    assert decode_percent_encoding(encoded) == text
