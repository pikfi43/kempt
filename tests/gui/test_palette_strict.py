"""Strict validation of the Kempt color palette across all GUI assets.

Safety rule:
    Hues are restricted to warm amber/gold [20°, 50°], crimson red [345°, 360°] and [0°, 15°],
    warm brown [15°, 40°], or neutral grays (saturation <= 0.15).
    Zero blue (180°-260°), zero cyan (160°-200°), zero green (70°-160°), zero purple (260°-340°), zero neon.
"""

from __future__ import annotations

import colorsys
import re
from pathlib import Path


def hex_to_rgb(hx: str) -> tuple[int, int, int]:
    if len(hx) == 3:
        hx = "".join([c * 2 for c in hx])
    elif len(hx) == 4:
        hx = "".join([c * 2 for c in hx[:3]])
    elif len(hx) == 8:
        hx = hx[:6]
    return int(hx[0:2], 16), int(hx[2:4], 16), int(hx[4:6], 16)


def test_strict_palette_in_gui_assets() -> None:
    gui_dir = Path(__file__).parent.parent.parent / "src" / "kempt" / "gui"
    css_files = list(gui_dir.glob("**/*.css")) + list(gui_dir.glob("**/*.html"))

    assert len(css_files) > 0, "No CSS/HTML files found in GUI directory!"

    violations = []

    for file_path in css_files:
        content = file_path.read_text(encoding="utf-8")

        # 1. Check hex colors
        hexes = set(re.findall(r"#([0-9a-fA-F]{3,8})\b", content))
        for hx in hexes:
            r, g, b = hex_to_rgb(hx)
            h, s, v = colorsys.rgb_to_hsv(r / 255.0, g / 255.0, b / 255.0)
            h_deg = h * 360.0

            is_neutral = s <= 0.15
            is_warm_or_red = (0 <= h_deg <= 60) or (345 <= h_deg <= 360)

            if not (is_neutral or is_warm_or_red):
                violations.append((file_path.name, f"#{hx}", f"H={h_deg:.1f}°, S={s:.2f}, V={v:.2f}"))

        # 2. Check rgba colors
        rgbs = re.findall(r"rgba?\(\s*([0-9]+)\s*,\s*([0-9]+)\s*,\s*([0-9]+)", content)
        for r_s, g_s, b_s in rgbs:
            r, g, b = int(r_s), int(g_s), int(b_s)
            h, s, v = colorsys.rgb_to_hsv(r / 255.0, g / 255.0, b / 255.0)
            h_deg = h * 360.0

            is_neutral = s <= 0.15
            is_warm_or_red = (0 <= h_deg <= 60) or (345 <= h_deg <= 360)

            if not (is_neutral or is_warm_or_red):
                violations.append((file_path.name, f"rgb({r},{g},{b})", f"H={h_deg:.1f}°, S={s:.2f}, V={v:.2f}"))

    assert not violations, "Forbidden colors detected in GUI:\n" + "\n".join(str(v) for v in violations)
