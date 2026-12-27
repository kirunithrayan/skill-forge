import re
from collections import Counter


def word_frequency_top_n(text: str, n: int) -> list[dict[str, str | int]]:
    """Return the n most common words of a text with their counts, ignoring upper and lower case."""
    if n < 0:
        raise ValueError(f"n must not be negative, got {n}")
    # An apostrophe belongs to a word only between letters, as in "don't".
    words = re.findall(r"\w+(?:'\w+)*", text.lower().replace("’", "'"))
    return [{"word": word, "count": count} for word, count in Counter(words).most_common(n)]
