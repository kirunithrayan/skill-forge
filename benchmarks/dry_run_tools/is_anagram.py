from collections import Counter


def _letters(text: str) -> Counter:
    return Counter("".join(text.casefold().split()))


def is_anagram(a: str, b: str) -> bool:
    """Tell whether two texts use the same letters equally often, ignoring case and whitespace."""
    return _letters(a) == _letters(b)
