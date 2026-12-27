import pytest
from hypothesis import given, settings, strategies as st

from synthesized_tool import is_anagram


@pytest.mark.parametrize("a, b, expected", [
    ("listen", "silent", True),
    ("Dormitory", "Dirty Room", True),
    ("a\tb\nc", "c b a", True),
    ("hello", "world", False),
    ("aab", "abb", False),
    ("abc", "abcd", False),
])
def test_known_pairs(a, b, expected):
    assert is_anagram(a, b) is expected


@given(st.text(alphabet="abc ", max_size=10), st.randoms())
@settings(max_examples=25, deadline=None)
def test_shuffling_keeps_an_anagram_and_adding_a_letter_breaks_it(text, random):
    shuffled = list(text.upper())
    random.shuffle(shuffled)
    assert is_anagram(text, "".join(shuffled)) is True
    assert is_anagram(text, "".join(shuffled) + "z") is False
