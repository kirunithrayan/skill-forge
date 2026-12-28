import pytest
from hypothesis import given, settings, strategies as st

from synthesized_tool import describe_cron_expression


@pytest.mark.parametrize("expression, description", [
    ("* * * * *", "Runs every minute"),
    ("*/5 * * * *", "Runs every 5th minute"),
    ("0 * * * *", "Runs at minute 0 past every hour"),
    ("0 */2 * * *", "Runs at minute 0 past every 2nd hour"),
    ("*/11 * * * *", "Runs every 11th minute"),
    ("*/21 9-9 * * *", "Runs every 21st minute past every hour from 9 through 9"),
    ("* 5 * * *", "Runs every minute past hour 5"),
    ("30 9 * * *", "Runs daily at 09:30"),
    ("0 9,17 * * *", "Runs daily at 09:00 and 17:00"),
    ("0 9 * * 1", "Runs at 09:00 on Monday"),
    ("0 0 1 * *", "Runs at 00:00 on day 1 of the month"),
    ("0 9 1 * MON", "Runs at 09:00 on day 1 of the month or on Monday"),
    ("0 9 */2 * 1", "Runs at 09:00 on every 2nd day of the month and only on Monday"),
    ("0 0 * 6 *", "Runs daily at 00:00 in June"),
    ("*/15 9-17 * * 1-5",
     "Runs every 15th minute past every hour from 9 through 17 on every weekday from Monday through Friday"),
])
def test_common_schedules(expression, description):
    assert describe_cron_expression(expression) == description


@pytest.mark.parametrize("expression", [
    "", "* * *", "60 * * * *", "0 24 * * *", "0 0 0 * *", "0 0 * 13 *", "0 0 * * 8",
    "a * * * *", "*/0 * * * *", "9-5 * * * *", "1- * * * *", "5/10 * * * *", "-1 * * * *",
])
def test_invalid_expression_raises(expression):
    with pytest.raises(ValueError):
        describe_cron_expression(expression)


@given(st.integers(0, 59), st.integers(0, 23))
@settings(max_examples=25, deadline=None)
def test_any_fixed_time_is_shown_as_a_clock_time(minute, hour):
    assert describe_cron_expression(f"{minute} {hour} * * *") == f"Runs daily at {hour:02}:{minute:02}"
