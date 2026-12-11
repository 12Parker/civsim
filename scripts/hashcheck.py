"""Old worlds must play out exactly as before: 600 rule-bot turns, seed 3, compared with fixed hashes.

    python scripts/hashcheck.py        # prints "ok" per world; exit code = number changed

Run it after any change to world rules, generation or randomness. A new mechanic must default to off, so these
worlds (which don't turn it on) keep their hashes. If a change is meant to alter them, say so and update BASELINE.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from civsim.sim.runner import build_minds, run  # noqa: E402
from civsim.world.gen import generate  # noqa: E402
from civsim.world.world import World  # noqa: E402
from tests.conftest import EVO, HEX  # noqa: E402

BASELINE = {"hex": "eb4c7b0b283a7299", "frontier": "c594acd482a76334", "fantasy": "b8944d319d081d54",
            "kindling": "ebfae87a1ab62b1e", "evo": "d5dc8fdcd1f7ae34"}
WORLDS = {"hex": HEX, "frontier": None, "fantasy": {"magic": True}, "kindling": {"fire": True}, "evo": EVO}


def main() -> int:
    bad = 0
    for name, src in WORLDS.items():
        if isinstance(src, dict) or src is None:
            w = World(json.loads(json.dumps(generate(seed=7, name=name, **(src or {})))), seed=3)
        else:
            w = World.from_file(src, seed=3)
        run(w, build_minds(w, "rule"), 600)
        h = w.state_hash()[:16]
        ok = h == BASELINE[name]
        bad += not ok
        print(name, h, "ok" if ok else f"CHANGED (was {BASELINE[name]})")
    return bad


if __name__ == "__main__":
    sys.exit(main())
