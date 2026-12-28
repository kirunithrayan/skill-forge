import re

_LOG_LINE = re.compile(
    r"(?P<ip>\S+) \S+ \S+ \[(?P<timestamp>[^\]]+)\] "
    r'"(?:(?P<method>[A-Z]+) (?P<path>\S+)[^"]*|[^"]*)" (?P<status>\d{3}) (?P<bytes_sent>\d+|-)(?: .*)?',
    re.ASCII,
)


def parse_access_log_line(line: str) -> dict[str, str | int | None]:
    """Split one Apache/Nginx access log line into its fields.

    The server writes '-' as the size when it sent no body; that becomes 0.
    When the client sent no readable request ("-"), method and path are None.
    """
    match = _LOG_LINE.fullmatch(line.strip())
    if match is None:
        raise ValueError(f"Could not parse access log line: {line!r}")
    fields = match.groupdict()
    sent = fields["bytes_sent"]
    return {**fields, "status": int(fields["status"]), "bytes_sent": 0 if sent == "-" else int(sent)}
