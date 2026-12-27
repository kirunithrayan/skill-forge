import pytest
from hypothesis import given, settings, strategies as st

from synthesized_tool import convert_temperature


@pytest.mark.parametrize("value, from_unit, to_unit, expected", [
    (100, "Celsius", "Fahrenheit", 212),
    (-40, "F", "C", -40),
    (32, "f", "kelvin", 273.15),
    (0, "K", "°C", -273.15),
    (300, "Kelvin", "Fahrenheit", 80.33),
    (42, "C", "C", 42),
])
def test_known_values(value, from_unit, to_unit, expected):
    assert convert_temperature(value, from_unit, to_unit) == pytest.approx(expected)


@pytest.mark.parametrize("value, unit", [(1, "Rankine"), (1, ""), (-1, "K"), (-300, "C"), (-500, "F")])
def test_impossible_input_raises(value, unit):
    with pytest.raises(ValueError):
        convert_temperature(value, unit, "C")


@given(st.floats(-200, 5000), st.sampled_from("CFK"), st.sampled_from("CFK"))
@settings(max_examples=25, deadline=None)
def test_there_and_back_again(celsius, first, second):
    start = convert_temperature(celsius, "C", first)
    there = convert_temperature(start, first, second)
    assert convert_temperature(there, second, "C") == pytest.approx(celsius, abs=1e-6)
