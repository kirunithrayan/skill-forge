import pytest
from hypothesis import given, settings, strategies as st

from synthesized_tool import word_frequency_top_n


def test_returns_most_common_words_first():
    assert word_frequency_top_n("The cat sat on the mat, the cat ran.", 2) == [
        {"word": "the", "count": 3},
        {"word": "cat", "count": 2},
    ]


def test_accents_apostrophes_and_numbers():
    text = "Café café 'quoted' don't don’t 2024"
    assert word_frequency_top_n(text, 10) == [
        {"word": "café", "count": 2},
        {"word": "don't", "count": 2},
        {"word": "quoted", "count": 1},
        {"word": "2024", "count": 1},
    ]


def test_words_with_combining_marks_stay_whole():
    assert word_frequency_top_n("தமிழ் மொழி, தமிழ்!", 1) == [{"word": "தமிழ்", "count": 2}]
    assert word_frequency_top_n("हिन्दी भाषा। हिन्दी", 1) == [{"word": "हिन्दी", "count": 2}]


def test_no_words_or_no_results():
    assert word_frequency_top_n("", 5) == []
    assert word_frequency_top_n("... ' ' !", 5) == []
    assert word_frequency_top_n("a b", 0) == []
    with pytest.raises(ValueError):
        word_frequency_top_n("a b", -1)


@given(st.lists(st.sampled_from(["red", "green", "blue"]), max_size=20), st.integers(0, 4))
@settings(max_examples=25, deadline=None)
def test_counts_are_right_for_any_text(words, n):
    result = word_frequency_top_n(" ".join(words), n)
    assert len(result) == min(n, len(set(words)))
    assert all(entry["count"] == words.count(entry["word"]) for entry in result)
    assert [e["count"] for e in result] == sorted(map(words.count, set(words)), reverse=True)[:n]
