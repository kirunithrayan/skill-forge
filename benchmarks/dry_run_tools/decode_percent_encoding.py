import re


def decode_percent_encoding(text: str) -> str:
    """Decode URL encoding: 'caf%C3%A9+bar' -> 'café bar'. A '%' without two hex digits is kept."""
    def decode(match: re.Match) -> str:
        # One character can take several bytes, so decode neighbouring codes together.
        return bytes.fromhex(match[0].replace("%", "")).decode("utf-8", errors="replace")

    return re.sub(r"(?:%[0-9A-Fa-f]{2})+", decode, text.replace("+", " "))
