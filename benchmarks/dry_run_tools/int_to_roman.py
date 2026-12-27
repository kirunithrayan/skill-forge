_SYMBOLS = [
    (1000, "M"), (900, "CM"), (500, "D"), (400, "CD"),
    (100, "C"), (90, "XC"), (50, "L"), (40, "XL"),
    (10, "X"), (9, "IX"), (5, "V"), (4, "IV"), (1, "I"),
]


def int_to_roman(num: int) -> str:
    """Convert an integer from 1 to 3999 to a Roman numeral, e.g. 1994 -> 'MCMXCIV'."""
    if not 1 <= num <= 3999:
        raise ValueError(f"Roman numerals only cover 1 to 3999, got {num}")
    numeral = ""
    for value, symbol in _SYMBOLS:
        count, num = divmod(num, value)
        numeral += symbol * count
    return numeral
