_MONTHS = "January February March April May June July August September October November December".split()
_WEEKDAYS = "Sunday Monday Tuesday Wednesday Thursday Friday Saturday Sunday".split()  # 0 and 7 are Sunday


def _number(text: str, low: int, high: int, names: list[str]) -> int:
    short_names = [name[:3].upper() for name in names]
    if text.upper() in short_names:
        return low + short_names.index(text.upper())
    if not (text.isascii() and text.isdigit() and low <= int(text) <= high):
        raise ValueError(f"Invalid cron value {text!r}: expected a number from {low} to {high}")
    return int(text)


def _ordinal(number: int) -> str:
    ending = "th" if 10 < number % 100 < 14 else {1: "st", 2: "nd", 3: "rd"}.get(number % 10, "th")
    return f"{number}{ending}"


def _describe(field: str, unit: str, low: int, high: int, names: list[str]) -> str:
    """'5' -> 'minute 5', '*/5' -> 'every 5th minute', '1-5' -> 'every minute from 1 through 5'."""
    phrases = []
    for part in field.split(","):
        values, has_step, step_text = part.partition("/")
        step = _number(step_text, 1, high, []) if has_step else 1
        every = f"every {unit}" if step == 1 else f"every {_ordinal(step)} {unit}"
        if values == "*":
            phrases.append(every)
            continue
        numbers = [_number(value, low, high, names) for value in values.split("-")]
        labels = [names[number - low] if names else str(number) for number in numbers]
        if len(numbers) == 2 and numbers[0] <= numbers[1]:
            phrases.append(f"{every} from {labels[0]} through {labels[1]}")
        elif len(numbers) == 1 and not has_step:
            phrases.append(labels[0] if names else f"{unit} {labels[0]}")
        else:
            raise ValueError(f"Invalid cron field: {part!r}")
    return " and ".join(phrases)


def describe_cron_expression(expr: str) -> str:
    """Describe a 5-field cron schedule in English, e.g. '30 9 * * *' -> 'Runs daily at 09:30'."""
    fields = expr.split()
    if len(fields) != 5:
        raise ValueError(f"Expected 5 cron fields, got {len(fields)}: {expr!r}")
    minute, hour, day, month, weekday = fields
    minutes = _describe(minute, "minute", 0, 59, [])
    hours = _describe(hour, "hour", 0, 23, [])

    if minute.isdigit() and hour.replace(",", "").isdigit():
        time = "at " + " and ".join(f"{int(h):02}:{int(minute):02}" for h in hour.split(","))
        if day == weekday == "*":
            time = "daily " + time
    elif minute.startswith("*") and hour == "*":
        time = minutes
    else:
        time = f"{minutes if minute.startswith('*') else 'at ' + minutes} past {hours}"

    # When both are given, cron runs on a day that matches either of them. But if one starts with
    # a star, like */2, the day must match both.
    joined_by = " and only " if day[0] == "*" or weekday[0] == "*" else " or "
    days = []
    if day != "*":
        days.append(f"on {_describe(day, 'day', 1, 31, [])} of the month")
    if weekday != "*":
        days.append(f"on {_describe(weekday, 'weekday', 0, 7, _WEEKDAYS)}")
    description = " ".join(["Runs", time, joined_by.join(days)]).strip()
    return description if month == "*" else f"{description} in {_describe(month, 'month', 1, 12, _MONTHS)}"
