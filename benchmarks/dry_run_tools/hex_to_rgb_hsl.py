import re


def hex_to_rgb_hsl(hex_color: str) -> dict[str, dict[str, float]]:
    """Convert '#RRGGBB' to RGB (0-255) and HSL (hue in degrees, the others in percent)."""
    if not re.fullmatch(r"#?[0-9A-Fa-f]{6}", hex_color):
        raise ValueError(f"Expected a colour like '#3498DB', got {hex_color!r}")
    red, green, blue = bytes.fromhex(hex_color.removeprefix("#"))

    r, g, b = red / 255, green / 255, blue / 255
    high, low = max(r, g, b), min(r, g, b)
    spread = high - low
    lightness = (high + low) / 2
    hue = saturation = 0.0  # a shade of grey has neither
    if spread:
        saturation = spread / (1 - abs(2 * lightness - 1))
        if high == r:
            hue = (g - b) / spread % 6
        elif high == g:
            hue = (b - r) / spread + 2
        else:
            hue = (r - g) / spread + 4

    return {
        "rgb": {"r": red, "g": green, "b": blue},
        "hsl": {"h": round(hue * 60, 1), "s": round(saturation * 100, 1), "l": round(lightness * 100, 1)},
    }
