import pytest
from hypothesis import given, settings, strategies as st

from synthesized_tool import parse_iso8601_duration


def test_full_duration():
    assert parse_iso8601_duration("P3DT4H5M6S") == 3 * 86400 + 4 * 3600 + 5 * 60 + 6


@pytest.mark.parametrize("duration, seconds", [("P2D", 172800), ("P2W", 1209600), ("PT90M", 5400), ("PT0S", 0)])
def test_partial_durations(duration, seconds):
    assert parse_iso8601_duration(duration) == seconds


@pytest.mark.parametrize("duration", ["", "P", "PT", "P1DT", "PT5", "3D", "P1Y", "PT0.5S", "P-1D", "P1D\n", "not a duration"])
def test_unsupported_duration_raises(duration):
    with pytest.raises(ValueError):
        parse_iso8601_duration(duration)


@given(st.integers(0, 30), st.integers(0, 23), st.integers(0, 59), st.integers(0, 59))
@settings(max_examples=25, deadline=None)
def test_matches_manual_sum(days, hours, minutes, seconds):
    duration = f"P{days}DT{hours}H{minutes}M{seconds}S"
    assert parse_iso8601_duration(duration) == days * 86400 + hours * 3600 + minutes * 60 + seconds
