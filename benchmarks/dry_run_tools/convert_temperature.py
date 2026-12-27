_UNITS = {"C": "C", "CELSIUS": "C", "F": "F", "FAHRENHEIT": "F", "K": "K", "KELVIN": "K"}


def _unit(name: str) -> str:
    unit = _UNITS.get(name.strip().lstrip("°").upper())
    if unit is None:
        raise ValueError(f"Unknown temperature unit {name!r}: use Celsius, Fahrenheit or Kelvin (or C, F, K)")
    return unit


def convert_temperature(value: float, from_unit: str, to_unit: str) -> float:
    """Convert a temperature between Celsius, Fahrenheit and Kelvin (or C, F and K)."""
    source, target = _unit(from_unit), _unit(to_unit)
    celsius = {"C": value, "F": (value - 32) * 5 / 9, "K": value - 273.15}[source]
    if celsius < -273.15 - 1e-9:  # a little room for rounding
        raise ValueError(f"{value} {from_unit} is below absolute zero")
    if source == target:
        return value
    return {"C": celsius, "F": celsius * 9 / 5 + 32, "K": celsius + 273.15}[target]
