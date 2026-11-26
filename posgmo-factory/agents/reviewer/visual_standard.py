# Visual-standard checks for generated frontend files.
# The values belong to each companyId (Frontend/company_visual_standards.json); a page
# serves any company, so what is checked is that it uses theme tokens, not which values.
# Reported as warnings so a style slip never blocks a working module.

from __future__ import annotations

import re

_HEX = re.compile(r"#(?:[0-9a-f]{6}|[0-9a-f]{3})\b", re.I)
_ROUND_BUTTON = re.compile(r"<IonButton\b(?:[^>{]|\{(?:[^{}]|\{[^{}]*\})*\})*?\bshape=[\"']round[\"']")
_RADIUS = re.compile(r"border-radius:\s*(\d+px)\b")
_COMPANY_STYLE = re.compile(r"companyId\s*={2,3}\s*\d+")
_FREE_RADII = {"0px", "999px"}
_NEUTRALS = {"#fff", "#ffffff", "#000", "#000000"}


def check_jsx(source: str) -> list[str]:
    found: list[str] = []
    if any("icon-only" not in source[m.end():].split("</IonButton>", 1)[0]
           for m in _ROUND_BUTTON.finditer(source)):
        found.append('shape="round" on a text IonButton — the shape comes from the company theme')
    if re.search(r"\bstyle=\{\{", source):
        found.append("Inline style={{…}} — move it to the module CSS")
    if _COMPANY_STYLE.search(source):
        found.append("Literal companyId comparison in the View — company differences come from theme tokens/features")
    return found


def check_css(source: str) -> list[str]:
    # Literals are fine as a var() fallback.
    css = re.sub(r"/\*.*?\*/", "", source, flags=re.S)
    css = re.sub(r"var\([^()]*\)", "var", css)
    found: list[str] = []
    radii = sorted(set(_RADIUS.findall(css)) - _FREE_RADII)
    if radii:
        found.append(f"Literal border-radius {radii} — use var(--app-radius-*, fallback)")
    # Only declaration values: a selector like #add is not a color.
    values = " ".join(re.findall(r":([^;{}]*)(?=[;}])", css))
    hexes = sorted({h.lower() for h in _HEX.findall(values)} - _NEUTRALS)
    if hexes:
        found.append(f"Literal colors {hexes} — use theme tokens (var(--ion-color-*))")
    if re.search(r"font-family:(?!\s*(?:inherit|var))(?![^;}]*mono)", css):
        found.append("Page-level font-family — the font comes from the company theme")
    return found
