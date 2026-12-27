import pytest
from hypothesis import given, settings, strategies as st

from synthesized_tool import score_password_strength


@pytest.mark.parametrize("password, score", [
    ("", 0), ("aaaa", 31), ("aaaaaaaaaaaa", 55), ("aaaaaaaaaaaA", 70), ("aaaaaaaaaaA1", 85), ("Tr0ub4dor&3!", 100),
])
def test_known_scores(password, score):
    assert score_password_strength(password) == score


@given(st.text(alphabet="abAB12!é ", max_size=15), st.sampled_from("aA1!"))
@settings(max_examples=25, deadline=None)
def test_score_is_bounded_and_never_drops_when_adding_a_character(password, extra):
    assert 0 <= score_password_strength(password) <= score_password_strength(password + extra) <= 100
