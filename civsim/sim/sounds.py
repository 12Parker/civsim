"""Q2 of docs/quality-plan.md: CC0 ambient loops in viewer/assets/sounds (sources in SOURCES.md).

The live server serves them by name; replay pages don't embed them (the viewer synthesises stand-ins), which keeps
replays small.
"""
from __future__ import annotations

from pathlib import Path

DIR = Path(__file__).resolve().parents[2] / "viewer" / "assets" / "sounds"
BEDS = ("wind", "rain", "birds", "night", "surf")


def served() -> dict:
    """{url path: (bytes, content type)} for the live server; only these exact paths are served."""
    return {f"/assets/sounds/{name}.mp3": ((DIR / f"{name}.mp3").read_bytes(), "audio/mpeg")
            for name in BEDS if (DIR / f"{name}.mp3").exists()}
