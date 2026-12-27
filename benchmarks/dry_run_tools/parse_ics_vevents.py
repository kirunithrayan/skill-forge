import re

# NAME:value or NAME;PARAM=x;PARAM="quoted: text":value
_PROPERTY = re.compile(r'([A-Za-z0-9-]+)(?:;(?:"[^"]*"|[^":])*)?:(.*)')
_FIELDS = {"SUMMARY": "summary", "DTSTART": "start", "DTEND": "end"}


def _unescape(text: str) -> str:
    return re.sub(r"\\([\\;,nN])", lambda m: "\n" if m[1] in "nN" else m[1], text)


def parse_ics_vevents(ics_text: str) -> list[dict[str, str]]:
    """List the events of an .ics calendar as dicts with summary, start and end."""
    # A long line is continued on the next one after a space or tab.
    text = re.sub(r"\r?\n[ \t]", "", ics_text)
    events = []
    open_blocks = []  # an event may contain other blocks, such as an alarm
    event = {}
    for line in re.split(r"\r?\n", text):
        match = _PROPERTY.fullmatch(line.strip())
        if match is None:
            continue
        name, value = match[1].upper(), match[2]
        if name == "BEGIN":
            open_blocks.append(value.upper())
            if value.upper() == "VEVENT":
                event = {"summary": "", "start": "", "end": ""}
        elif name == "END":
            if open_blocks and open_blocks.pop() == "VEVENT":
                events.append(event)
        elif name in _FIELDS and open_blocks and open_blocks[-1] == "VEVENT":
            event[_FIELDS[name]] = _unescape(value)
    return events
