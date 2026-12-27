def compare_semver(a: str, b: str) -> int:
    """Return -1 if version a is older than b, 1 if it is newer, and 0 if they rank the same."""
    if a == b:
        return 0
    return -1 if a < b else 1
