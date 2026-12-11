"""K6 of docs/creation-plan.md: the big world, with everything on (read from the file; loading it takes ~10 s)."""
import json
from pathlib import Path

WORLD = Path(__file__).resolve().parents[1] / "worlds" / "expanse.json"


def test_the_expanse_is_big_creative_and_kept_light():
    d = json.loads(WORLD.read_text())
    c = d["chunks"]
    assert (c["width"], c["height"]) == (512, 384) and c["version"] == 2 and c["lazy"] and c["active_margin"] == 0
    assert len(d["people"]) == 54 and len({p["band"] for p in d["people"]}) == 6
    assert d["body"]["hunger"] is False and d["designs"] and d["monuments"] and d["works"] and d["magic"]
    assert len(d["landmarks"]) >= 15 and len(d["caves"]["systems"]) >= 2
    assert "map" not in d and WORLD.stat().st_size < 1_000_000           # the land lives in the seed
