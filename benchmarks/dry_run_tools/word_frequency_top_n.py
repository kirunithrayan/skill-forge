import re
from collections import Counter


# For Python, the vowel signs of Tamil, Hindi and other Indian scripts are no letters (\w).
LETTER = r"[\w\u0300-\u036f\u0900-\u0963\u0966-\u0dff]"


def word_frequency_top_n(text: str, n: int) -> list[dict[str, str | int]]:
    """Return the n most common words of a text with their counts, ignoring upper and lower case."""
    if n < 0:
        raise ValueError(f"n must not be negative, got {n}")
    # An apostrophe belongs to a word only between letters, as in "don't".
    words = re.findall(rf"{LETTER}+(?:'{LETTER}+)*", text.lower().replace("’", "'"))
    return [{"word": word, "count": count} for word, count in Counter(words).most_common(n)]
