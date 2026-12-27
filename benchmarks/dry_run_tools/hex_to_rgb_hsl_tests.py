import pytest
from hypothesis import given, settings, strategies as st

from synthesized_tool import hex_to_rgb_hsl


@pytest.mark.parametrize("color, rgb, hsl", [
    ("#FF0000", (255, 0, 0), (0, 100, 50)),
    ("#00ff00", (0, 255, 0), (120, 100, 50)),
    ("0000FF", (0, 0, 255), (240, 100, 50)),
    ("#FFFFFF", (255, 255, 255), (0, 0, 100)),
    ("#000000", (0, 0, 0), (0, 0, 0)),
    ("#3498DB", (52, 152, 219), (204.1, 69.9, 53.1)),
    ("#E67E22", (230, 126, 34), (28.2, 79.7, 51.8)),
    ("#2ECC71", (46, 204, 113), (145.4, 63.2, 49.0)),
    ("#FF0080", (255, 0, 128), (329.9, 100, 50)),
])
def test_known_colors(color, rgb, hsl):
    result = hex_to_rgb_hsl(color)
    assert tuple(result["rgb"].values()) == rgb
    assert tuple(result["hsl"].values()) == hsl


@pytest.mark.parametrize("color", ["", "#FFF", "#GGGGGG", "-1-1-1", "##FFFFFF", "#FFFFFFF"])
def test_invalid_color_raises(color):
    with pytest.raises(ValueError):
        hex_to_rgb_hsl(color)


@given(st.integers(0, 255), st.integers(0, 255), st.integers(0, 255))
@settings(max_examples=25, deadline=None)
def test_rgb_and_ranges_for_any_color(red, green, blue):
    result = hex_to_rgb_hsl(f"#{red:02x}{green:02x}{blue:02x}")
    assert result["rgb"] == {"r": red, "g": green, "b": blue}
    assert 0 <= result["hsl"]["h"] < 360
    assert 0 <= result["hsl"]["s"] <= 100
    assert result["hsl"]["l"] == pytest.approx((max(red, green, blue) + min(red, green, blue)) / 5.1, abs=0.06)
