import pytest
from hypothesis import given, settings, strategies as st

from synthesized_tool import int_to_roman


@pytest.mark.parametrize("number, numeral", [
    (1, "I"), (4, "IV"), (9, "IX"), (14, "XIV"), (40, "XL"), (58, "LVIII"), (90, "XC"),
    (400, "CD"), (1994, "MCMXCIV"), (3999, "MMMCMXCIX"),
])
def test_known_values(number, numeral):
    assert int_to_roman(number) == numeral


@pytest.mark.parametrize("number", [0, -1, 4000])
def test_out_of_range_raises(number):
    with pytest.raises(ValueError):
        int_to_roman(number)


@given(st.integers(min_value=1, max_value=3999))
@settings(max_examples=25, deadline=None)
def test_numeral_adds_up_to_the_number(number):
    values = [{"I": 1, "V": 5, "X": 10, "L": 50, "C": 100, "D": 500, "M": 1000}[s] for s in int_to_roman(number)]
    # A smaller symbol before a larger one is subtracted.
    total = sum(-v if v < following else v for v, following in zip(values, values[1:] + [0]))
    assert total == number
