def normalize_csv(csv_text: str) -> str:
    """Trim the whitespace around every field and use '\\n' line endings.

    Text inside double quotes, including its commas and spaces, is left alone.
    """
    text = csv_text.replace("\r\n", "\n").replace("\r", "\n")
    cleaned = []
    field = ""
    in_quotes = False
    for char in text:
        if char in ",\n" and not in_quotes:
            cleaned.append(field.strip() + char)
            field = ""
            continue
        # A quote opens a field, closes it, or is one half of an escaped "".
        if char == '"' and (in_quotes or not field.strip() or field.endswith('"')):
            in_quotes = not in_quotes
        field += char
    cleaned.append(field.strip())
    return "".join(cleaned)
