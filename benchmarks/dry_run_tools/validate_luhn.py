import re


def validate_luhn(card_number: str) -> bool:
    """Check a card number with the Luhn checksum. Spaces and dashes between digits are fine."""
    digits = re.sub(r"[ -]", "", card_number)
    if not re.fullmatch(r"[0-9]{12,19}", digits):
        return False
    total = 0
    for position, digit in enumerate(int(d) for d in reversed(digits)):
        if position % 2 == 1:  # every second digit from the right counts double
            digit = digit * 2 - 9 if digit > 4 else digit * 2
        total += digit
    return total % 10 == 0
