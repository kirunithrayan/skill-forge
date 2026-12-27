import re

_SECTION = re.compile(r"\[([^\]]+)\]\s*(?:[;#].*)?")
_SETTING = re.compile(r"([^=:]+?)\s*[=:]\s*(.*)")


def parse_ini_string(ini_text: str) -> dict[str, dict[str, str]]:
    """Read INI text into {section: {key: value}}. Lines starting with ; or # are comments."""
    sections = {}
    current = None
    for line_number, raw_line in enumerate(ini_text.splitlines(), start=1):
        line = raw_line.strip()
        if not line or line[0] in ";#":
            continue
        if header := _SECTION.fullmatch(line):
            current = sections.setdefault(header[1].strip(), {})
        elif (setting := _SETTING.fullmatch(line)) and current is not None:
            current[setting[1]] = setting[2]
        else:
            problem = "is not a 'key = value' line" if setting is None else "comes before the first [section]"
            raise ValueError(f"Line {line_number} {problem}: {line!r}")
    return sections
