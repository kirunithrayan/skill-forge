import pytest
from hypothesis import given, settings, strategies as st

from synthesized_tool import validate_luhn


@pytest.mark.parametrize("number", [
    "4532015112830366", "4532 0151 1283 0366", "4532-0151-1283-0366", "378282246310005", "6011111111111117",
])
def test_valid_numbers(number):
    assert validate_luhn(number) is True


@pytest.mark.parametrize("number", ["4532015112830367", "not-a-card", "", "0", "²" * 16, "4532015112830366a"])
def test_invalid_numbers(number):
    assert validate_luhn(number) is False


@given(st.integers(0, 15), st.integers(1, 9))
@settings(max_examples=25, deadline=None)
def test_one_wrong_digit_is_always_noticed(position, change):
    digits = [int(d) for d in "4532015112830366"]
    digits[position] = (digits[position] + change) % 10
    assert validate_luhn("".join(map(str, digits))) is False
