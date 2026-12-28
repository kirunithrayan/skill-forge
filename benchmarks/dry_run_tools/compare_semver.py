import re

_NUMBER = r"(?:0|[1-9]\d*)"  # no leading zeros
_PART = rf"(?:{_NUMBER}|\d*[A-Za-z-][0-9A-Za-z-]*)"
_SEMVER = re.compile(
    rf"({_NUMBER})\.({_NUMBER})\.({_NUMBER})"
    rf"(?:-({_PART}(?:\.{_PART})*))?"  # pre-release, e.g. -beta.1
    r"(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?",  # build, e.g. +build.5
    re.ASCII,
)


def _sort_key(version: str) -> tuple:
    match = _SEMVER.fullmatch(version)
    if match is None:
        raise ValueError(f"Not a semantic version like 1.2.3 or 1.2.3-beta.1: {version!r}")
    release = tuple(int(number) for number in match.group(1, 2, 3))
    if match[4] is None:
        return release, True, ()  # 1.0.0 is newer than 1.0.0-beta
    # Numbers compare as numbers, and are older than words.
    pre_release = tuple(
        (0, int(part), "") if part.isdigit() else (1, 0, part) for part in match[4].split(".")
    )
    return release, False, pre_release


def compare_semver(a: str, b: str) -> int:
    """Return -1 if version a is older than b, 1 if it is newer, and 0 if they rank the same."""
    key_a, key_b = _sort_key(a), _sort_key(b)
    return (key_a > key_b) - (key_a < key_b)
