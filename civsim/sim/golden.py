"""Golden numbers: how rule-bot runs on fixed worlds and seeds turn out, compared with a recorded baseline.

The hash check (`scripts/hashcheck.py`) says *whether* old worlds play differently. This says *how much*, and covers
the worlds with new mechanics on (which the hash check leaves out, because they're meant to change): deaths,
births, buildings, recipes known, trades, rejected actions and how often each kind of event happens, averaged over
seeds. A change that makes everyone starve, or stops anyone building, shows up here even when every test passes.

    python -m civsim.sim.golden                  # run the suite, compare with scripts/golden.json (~1 min)
    python -m civsim.sim.golden --record         # accept the current numbers as the new baseline
    python -m civsim.sim.golden --only society   # one world

A number has moved when it changed by more than --tolerance (default 25%) *and* by more than 2 in absolute terms.
Exit code = the number of moved numbers.
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BASELINE = ROOT / "scripts" / "golden.json"
SEEDS = (1, 2, 3)

# name -> (world source, turns); a dict source is generator options (seed 7, as the test worlds)
SUITE = {
    "base": ("civsim/world/base.json", 400),
    "evo": ("tests/worlds/evo.json", 600),
    "realm-pair": ("worlds/realm-pair.json", 300),
    "kindling": ({"fire": True}, 400),
    "society": ({"geo": True, "fire": True, "build": True, "society": True, "ages": True, "width": 64, "height": 48,
                 "founders": 8, "bands": 2}, 300),
    "realms-like": ({"geo": True, "fire": True, "build": True, "magic": True, "create": True, "arcana": True,
                     "peoples": True, "strongholds": True, "society": True, "ages": True, "width": 72, "height": 54,
                     "founders": 6, "bands": 3}, 300),
    "tech": ({"geo": True, "fire": True, "build": True, "magic": True, "create": True, "arcana": True, "peoples": True,
              "society": True, "ages": True, "hunger": False, "tech": True, "width": 72, "height": 54, "founders": 6,
              "bands": 3}, 600),
    "evo-day": ({"evo": True}, 960),            # E6: the evolution world with real days (civsim.evo.worldgen --day)
    "day": ({"geo": True, "fire": True, "build": True, "society": True, "ages": True, "day": True, "width": 64,
             "height": 48, "founders": 8, "bands": 2}, 960),
}
EVENTS = ("built", "crafted", "ate", "gathered", "talked", "learned_recipe", "trade_completed", "born", "died",
          "discovered", "starving", "ignited", "settlement_founded", "site_founded", "monument_finished", "wrote",
          "art_made", "action_rejected", "studied", "era_reached", "idea_lost", "skill_up", "meal", "activity_started",
          "field_grew", "spoiled")


def world_for(name: str, seed: int):
    from civsim.world.world import World
    src, _ = SUITE[name]
    if isinstance(src, dict) and src.get("evo"):
        from civsim.evo import worldgen
        return World(worldgen.generate(worldgen.WORLD_DEFAULT, seed=7, name=name, day=True), seed=seed)
    if isinstance(src, dict):
        from civsim.world.gen import generate
        return World(json.loads(json.dumps(generate(seed=7, name=name, **src))), seed=seed)
    return World.from_file(ROOT / src, seed=seed)


def measure(name: str, seed: int) -> dict:
    from collections import Counter

    from civsim.sim.runner import build_minds, step
    w = world_for(name, seed)
    minds = build_minds(w, "rule")
    start = len(w.people)
    known0 = sum(len(p.known_recipes) for p in w.people.values())
    kinds = Counter()
    t0 = time.perf_counter()
    for _ in range(SUITE[name][1]):
        kinds.update(e["kind"] for e in step(w, minds))
        if not w.living_ids():
            break
    alive = [w.people[p] for p in w.living_ids()]
    ok = sum(v["ok"] for st in w.stats.values() for v in st.values())
    bad = sum(v["rejected"] for st in w.stats.values() for v in st.values())
    return {"alive": len(alive), "ever_lived": len(w.people), "started": start,
            "deaths": sum(not p.alive for p in w.people.values()),
            "buildings": len(w.buildings),
            "recipes_per_living": round(sum(len(p.known_recipes) for p in alive) / max(1, len(alive)), 2),
            "recipes_learned": sum(len(p.known_recipes) for p in w.people.values()) - known0,
            "rejected_pct": round(100 * bad / max(1, ok + bad), 2),
            "turns": w.turn, "seconds": round(time.perf_counter() - t0, 2),
            **{f"ev:{k}": kinds.get(k, 0) for k in EVENTS}}


def _job(args):
    return args, measure(*args)


def suite(only=None, seeds=SEEDS, workers: int = 4) -> dict:
    names = [n for n in SUITE if not only or n in only]
    jobs = [(n, s) for n in names for s in seeds]
    per: dict = {n: [] for n in names}
    with ProcessPoolExecutor(max_workers=workers) as pool:
        for (n, _s), m in pool.map(_job, jobs):
            per[n].append(m)
    return {n: {k: round(statistics.mean(m[k] for m in ms), 2) for k in ms[0]} for n, ms in per.items()}


def compare(base: dict, now: dict, tolerance: float = 0.25, floor: float = 2.0) -> list[str]:
    moved = []
    for name, nums in now.items():
        if name not in base:
            moved.append(f"{name}: not in the baseline (record it)")
            continue
        for k, v in nums.items():
            if k == "seconds":
                continue
            was = base[name].get(k)
            if was is None:
                continue
            if abs(v - was) > floor and abs(v - was) > tolerance * max(abs(was), 1e-9):
                moved.append(f"{name} {k}: {was} -> {v}")
    return moved


def table(base: dict, now: dict) -> str:
    keys = ["alive", "deaths", "buildings", "recipes_per_living", "rejected_pct", "ev:trade_completed",
            "ev:learned_recipe", "ev:born", "seconds"]
    lines = ["world".ljust(12) + "".join(k.replace("ev:", "")[:14].rjust(15) for k in keys)]
    for name, nums in now.items():
        b = base.get(name, {})
        cells = [(f"{b[k]}->{nums[k]}" if k in b and b[k] != nums[k] and k != "seconds" else f"{nums[k]}") for k in keys]
        lines.append(name.ljust(12) + "".join(c.rjust(15) for c in cells))
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--record", action="store_true", help="write the numbers as the new baseline")
    ap.add_argument("--only", nargs="*", default=None, help="only these worlds: " + ", ".join(SUITE))
    ap.add_argument("--tolerance", type=float, default=0.25)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--baseline", default=str(BASELINE))
    a = ap.parse_args(argv)
    t0 = time.perf_counter()
    now = suite(a.only, workers=a.workers)
    path = Path(a.baseline)
    base = json.loads(path.read_text()) if path.exists() else {}
    print(table(base, now))
    print(f"({time.perf_counter() - t0:.0f} s; seeds {list(SEEDS)})")
    if a.record:
        path.write_text(json.dumps({**base, **now}, indent=1, sort_keys=True) + "\n")
        print(f"recorded {path}")
        return 0
    moved = compare(base, now, a.tolerance)
    for m in moved:
        print("MOVED", m)
    if not moved:
        print("no number moved beyond the tolerance")
    return len(moved)


if __name__ == "__main__":
    sys.exit(main())
