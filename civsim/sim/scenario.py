"""Scenario files: a small set-up, a number of turns, and what should have happened (Cataclysm DDA's JSON test
data, OpenTTD's regression scenarios).

    python -m civsim.sim.scenario scenarios/                     # run every scenario, pass/fail each
    python -m civsim.sim.scenario scenarios/hut.json -v          # one, with what happened
    python -m civsim.sim.scenario scenarios/hut.json --checkpoint runs/scn
        # also save the set-up as a checkpoint; watch it with
        # python -m civsim.sim.server --data runs/scn --resume --backend rule --tick 0.5

A scenario (JSON):

    {"about": "Ada has the wood and stone for a hut and builds it",
     "world": "base",                    # "base", a world file path, or {"gen": {generator options}}
     "seed": 1,
     "patch": {"body": {"hunger": false}},       # merged into the world spec (optional)
     "people": [{"id": "ada", "name": "Ada", "pos": [2, 1], "known_recipes": ["hut"],
                 "inventory": {"wood": 6, "stone": 2}}],       # replaces the world's people (optional)
     "god": [{"turn": 5, "do": "food", "pos": [2, 2], "amount": 5}],   # god commands before that turn
     "turns": 30, "backend": "rule",
     "expect": [{"event": "built", "actor": "ada", "data": {"type": "hut"}},    # at least once (or "at_least": n)
                {"no_event": "died"}, {"alive": ["ada"]},
                {"has": {"ada": {"stone_axe": 1}}}, {"knows": {"bram": ["stone_axe"]}},
                {"before_turn": 20, "event": "ate", "actor": "ada"}]}

Everything a scenario does goes through the world's own rules (god commands are checked like actions), so a
scenario is reproducible from the file alone.
"""
from __future__ import annotations

import argparse
import copy
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BASE = ROOT / "civsim" / "world" / "base.json"


def merge(a: dict, b: dict) -> dict:
    out = dict(a)
    for k, v in b.items():
        out[k] = merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else copy.deepcopy(v)
    return out


def spec_of(scn: dict, here: Path | None = None) -> dict:
    src = scn.get("world", "base")
    if isinstance(src, dict) and "gen" in src:
        from civsim.world.gen import generate
        spec = json.loads(json.dumps(generate(**src["gen"])))
    else:
        path = BASE if src == "base" else Path(src)
        if not path.is_absolute() and not path.exists() and here is not None:
            path = here / path
        if not path.exists():
            path = ROOT / src
        spec = json.loads(path.read_text())
    spec = merge(spec, scn.get("patch", {}))
    if "people" in scn:
        spec["people"] = copy.deepcopy(scn["people"])
    return spec


def setup(scn: dict, here: Path | None = None):
    from civsim.sim.runner import build_minds
    from civsim.world.world import World
    w = World(spec_of(scn, here), seed=scn.get("seed", 1))
    return w, build_minds(w, scn.get("backend", "rule"))


def play(scn: dict, here: Path | None = None) -> tuple:
    """Run a scenario; returns (world, events with their turns, results [(ok, text)])."""
    from civsim.sim.runner import step
    from civsim.world import god
    w, minds = setup(scn, here)
    events = []
    gods = sorted(scn.get("god", []), key=lambda c: c.get("turn", 0))
    for _ in range(scn.get("turns", 50)):
        for cmd in [c for c in gods if c.get("turn", 0) == w.turn]:
            cmd = {k: v for k, v in cmd.items() if k != "turn"}
            err = god.validate(w, cmd)
            if err:
                raise ValueError(f"god command {cmd} at turn {w.turn}: {err}")
            god.apply(w, cmd)
        turn = w.turn
        events += [dict(e, turn=e.get("turn", turn)) for e in step(w, minds)]
        if not w.living_ids():
            break
    return w, events, [judge(w, events, x) for x in scn.get("expect", [])]


def _matches(e: dict, x: dict) -> bool:
    if e["kind"] != (x.get("event") or x.get("no_event")):
        return False
    if "actor" in x and e.get("actor") != x["actor"]:
        return False
    if "before_turn" in x and e["turn"] >= x["before_turn"]:
        return False
    return all(e.get("data", {}).get(k) == v for k, v in x.get("data", {}).items())


def judge(w, events: list, x: dict) -> tuple[bool, str]:
    if "event" in x:
        n = sum(_matches(e, x) for e in events)
        need = x.get("at_least", 1)
        what = f"{x['event']}" + (f" by {x['actor']}" if "actor" in x else "") + (f" {x['data']}" if x.get("data") else "") \
            + (f" before turn {x['before_turn']}" if "before_turn" in x else "")
        return n >= need, f"{what}: {n} (need {need})"
    if "no_event" in x:
        n = sum(_matches(e, x) for e in events)
        return n == 0, f"no {x['no_event']}: {n}"
    if "alive" in x:
        dead = [p for p in x["alive"] if not w.people[p].alive]
        return not dead, f"alive {x['alive']}" + (f": {dead} died" if dead else "")
    if "has" in x:
        short = [f"{p} {it} {w.people[p].inventory.get(it, 0)}<{n}" for p, items in x["has"].items()
                 for it, n in items.items() if w.people[p].inventory.get(it, 0) < n]
        return not short, f"has {x['has']}" + (f": {short}" if short else "")
    if "knows" in x:
        miss = [f"{p} lacks {r}" for p, rs in x["knows"].items() for r in rs if r not in w.people[p].known_recipes]
        return not miss, f"knows {x['knows']}" + (f": {miss}" if miss else "")
    raise ValueError(f"unknown expectation {x}")


def find(paths) -> list[Path]:
    out = []
    for p in map(Path, paths):
        out += sorted(p.glob("*.json")) if p.is_dir() else [p]
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Run scenario files.")
    ap.add_argument("paths", nargs="*", default=[str(ROOT / "scenarios")])
    ap.add_argument("-v", "--verbose", action="store_true", help="list each expectation and the events by kind")
    ap.add_argument("--checkpoint", default=None, metavar="DIR",
                    help="save the set-up (turn 0) as a checkpoint in DIR, to watch in the server with --resume")
    a = ap.parse_args(argv)
    failed = 0
    for path in find(a.paths):
        scn = json.loads(path.read_text())
        if a.checkpoint:
            from civsim.sim import checkpoint
            from civsim.sim.runner import LLMOptions
            w, minds = setup(scn, path.parent)
            out = checkpoint.save(checkpoint.checkpoint_path(Path(a.checkpoint), w.turn), w, minds,
                                  scn.get("backend", "rule"), LLMOptions())
            print(f"saved {out}")
        try:
            w, events, results = play(scn, path.parent)
        except Exception as e:                      # a broken set-up fails this scenario, not the whole run
            failed += 1
            print(f"FAIL {path.name}: {type(e).__name__}: {e}")
            continue
        ok = all(r[0] for r in results)
        failed += not ok
        print(f"{'ok  ' if ok else 'FAIL'} {path.name}: {scn.get('about', '')} ({w.turn} turns)")
        for good, text in results:
            if a.verbose or not good:
                print(f"     {'+' if good else '-'} {text}")
        if a.verbose:
            from collections import Counter
            print("     events:", dict(Counter(e["kind"] for e in events).most_common(12)))
    return failed


if __name__ == "__main__":
    sys.exit(main())
