import pytest
from hypothesis import given, settings, strategies as st

from synthesized_tool import levenshtein_distance


@pytest.mark.parametrize("a, b, distance", [
    ("kitten", "sitting", 3), ("flaw", "lawn", 2), ("kitten", "kitten", 0),
    ("abc", "", 3), ("", "abcd", 4), ("", "", 0), ("café", "cafe", 1),
])
def test_known_distances(a, b, distance):
    assert levenshtein_distance(a, b) == distance


_words = st.text(alphabet="abc", max_size=8)


@given(_words, _words, _words)
@settings(max_examples=25, deadline=None)
def test_behaves_like_a_distance(a, b, c):
    assert levenshtein_distance(a, b) == levenshtein_distance(b, a)
    assert (levenshtein_distance(a, b) == 0) == (a == b)
    assert levenshtein_distance(a, c) <= levenshtein_distance(a, b) + levenshtein_distance(b, c)
