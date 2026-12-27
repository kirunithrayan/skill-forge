import os
import re

_DURATION = re.compile(
    r"P(?:(\d+)W|(?=[\dT])(?:(\d+)D)?(?:T(?=\d)(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?)",
    re.ASCII,
)


def parse_iso8601_duration(duration: str) -> int:
    """Return the total seconds in an ISO-8601 duration such as 'P3DT4H5M' or 'P2W'.

    Years and months have no fixed length in seconds, so they are not accepted.
    """
    match = _DURATION.fullmatch(duration)
    if match is None:
        raise ValueError(
            f"Unsupported duration {duration!r}: expected weeks (P2W) or whole "
            "days, hours, minutes and seconds (P3DT4H5M6S)"
        )
    weeks, days, hours, minutes, seconds = (int(part or 0) for part in match.groups())
    return (weeks * 7 + days) * 86400 + hours * 3600 + minutes * 60 + seconds
