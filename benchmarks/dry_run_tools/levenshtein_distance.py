def levenshtein_distance(a: str, b: str) -> int:
    """Count the fewest single-letter inserts, deletes and replacements that turn a into b."""
    previous = list(range(len(b) + 1))  # distance from "" to each beginning of b
    for i, char_a in enumerate(a, start=1):
        current = [i]
        for j, char_b in enumerate(b, start=1):
            current.append(min(
                previous[j] + 1,                        # delete char_a
                current[j - 1] + 1,                     # insert char_b
                previous[j - 1] + (char_a != char_b),   # keep or replace
            ))
        previous = current
    return previous[-1]
