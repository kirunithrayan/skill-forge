def canonicalize_url_query(query: str) -> str:
    """Sort the parameters of a URL query string and drop exact repeats: 'b=2&a=1&b=2' -> 'a=1&b=2'."""
    parameters = {part for part in query.removeprefix("?").split("&") if part}

    def name_then_value(parameter: str) -> tuple[str, str]:
        name, _, value = parameter.partition("=")
        return name, value

    return "&".join(sorted(sorted(parameters), key=name_then_value))
