"""Ground textures and sky light for the walk view (H1): CC0 files from Poly Haven in viewer/assets/textures.

Sources and licence are in viewer/assets/textures/SOURCES.md. The live server serves the files; a replay page
embeds them only when asked (--textures, about 6.5 MB), and otherwise the walk view draws procedural ground.
"""
from __future__ import annotations

import base64
import json
from pathlib import Path

DIR = Path(__file__).resolve().parents[2] / "viewer" / "assets" / "textures"
PLACEHOLDER = "/*__TEXTURES__*/null"
LAYERS = ["leafy_grass", "forrest_ground_01", "brown_mud_dry", "rocky_terrain_02", "coast_sand_01", "snow_02"]
FILES = [f"{l}_{k}.jpg" for l in LAYERS for k in ("diff", "nor")] + ["sky_partly_cloudy_1k.hdr"]
TYPES = {".jpg": "image/jpeg", ".hdr": "application/octet-stream"}


def available() -> bool:
    return all((DIR / f).exists() for f in FILES)


def fill(html: str, mode: str) -> str:
    """mode "embed": data URLs in the page; "fetch": the page loads /assets/textures/...; "none": procedural."""
    if mode == "embed" and available():
        blob = json.dumps({f: f"data:{TYPES[Path(f).suffix]};base64," + base64.b64encode((DIR / f).read_bytes()).decode()
                           for f in FILES}, separators=(",", ":"))
    elif mode == "fetch" and available():
        blob = '"FETCH"'
    else:
        blob = "null"
    return html.replace(PLACEHOLDER, blob)


def served() -> dict:
    """{url path: (bytes, content type)}; only these exact paths are served."""
    return {f"/assets/textures/{f}": ((DIR / f).read_bytes(), TYPES[Path(f).suffix]) for f in FILES} if available() else {}
