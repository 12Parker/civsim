"""L1 of docs/longrun-plan.md: a soak test. Run a world with rule bots for a long time and watch what grows.

    python -m civsim.sim.soak --world worlds/realms.json --turns 100000 --every 1000 --out runs/soak.jsonl

Every `every` turns it writes one JSON line: wall time per turn, peak memory, population, births and deaths,
generations, recipes per person, buildings, animals, events by kind, and the size of every list, dict and set
reachable from the world and the minds (a few levels down, by attribute path; for minds the total and the
largest). Anything that only grows shows up there without being named in advance. With `--checkpoint-every`
it saves checkpoints and proves it can load the latest one. `--report` prints what grew and what collapsed.
"""
from __future__ import annotations

import argparse
import json
import resource
import sys
import time
from collections import Counter
from pathlib import Path

DEPTH = 3
SKIP = {"spec", "rng", "grid", "recipes", "_terrain", "tilestore"}     # fixed data, or not ours to size


def sizes(obj, prefix: str = "", depth: int = DEPTH, out: dict | None = None, seen: set | None = None) -> dict:
    """{attribute path: length} for the containers reachable from obj (dataclasses and plain objects followed)."""
    out = {} if out is None else out
    seen = set() if seen is None else seen
    if depth < 0 or id(obj) in seen:
        return out
    seen.add(id(obj))
    if isinstance(obj, (list, tuple, set, frozenset, dict)):
        out[prefix or "."] = len(obj)
        if depth and isinstance(obj, dict) and obj and len(obj) <= 64:          # small dicts of containers
            for k, v in obj.items():
                if isinstance(k, str) and not k.isdigit() and hasattr(v, "__len__") and not isinstance(v, str):
                    sizes(v, f"{prefix}.{k}", depth - 1, out, seen)
        return out
    attrs = getattr(obj, "__dict__", None)
    if attrs is None:
        return out
    for k, v in attrs.items():
        if k in SKIP or isinstance(v, (str, bytes, int, float, bool)) or v is None:
            continue
        sizes(v, f"{prefix}.{k}" if prefix else k, depth - 1, out, seen)
    return out


def mind_sizes(minds) -> dict:
    """Per attribute path: total over all minds and the largest one."""
    total, top = Counter(), Counter()
    for m in list(minds.values()):
        for k, n in sizes(m, depth=DEPTH).items():
            total[k] += n
            top[k] = max(top[k], n)
    return {k: [total[k], top[k]] for k in sorted(total)}


def rss_mb() -> float | None:
    """Memory in use now (the peak alone hides whether it comes back down)."""
    import os
    import subprocess
    try:
        return round(int(subprocess.check_output(["ps", "-o", "rss=", "-p", str(os.getpid())])) / 1e3, 1)
    except Exception:
        return None


def peak_mb() -> float:
    r = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return r / 1e6 if sys.platform == "darwin" else r / 1e3          # bytes on macOS, KB on Linux


class Counting:
    """A turn logger that only counts events by kind."""
    light_every = 0

    def __init__(self):
        self.kinds = Counter()

    def turn(self, turn, obs, actions, events, h, minds=None, snapshot=None):
        for e in events:
            self.kinds[e["kind"]] += 1


def sample(world, minds, log: Counting, turn_ms: float) -> dict:
    alive = [world.people[p] for p in world.living_ids()]
    gens = [getattr(p, "generation", 0) for p in alive]
    recipes = [len(p.known_recipes) for p in alive]
    row = {"turn": world.turn, "ms_per_turn": round(turn_ms, 1), "peak_mb": round(peak_mb(), 1), "rss_mb": rss_mb(),
           "alive": len(alive), "max_generation": max(gens, default=0),
           "recipes_per_person": round(sum(recipes) / len(recipes), 2) if recipes else 0,
           "buildings": len(world.buildings), "minds": len(minds),
           "animals": len(getattr(world, "animals", {}) or {}),
           "events": dict(log.kinds), "world_sizes": sizes(world), "mind_sizes": mind_sizes(minds)}
    log.kinds = Counter()
    return row


def soak(world, minds, turns: int, every: int, out: Path, checkpoint_every: int = 0, data: Path | None = None,
         progress: bool = True, check: int = 0) -> list[dict]:
    from civsim.sim.runner import step
    from civsim.world.invariants import assert_ok
    log, rows, t0, last_turn = Counting(), [], time.perf_counter(), world.turn
    with out.open("a") as f:
        for _ in range(turns):
            step(world, minds, log)
            if check and world.turn % check == 0:
                assert_ok(world)                       # dev: stop at the first turn a rule breaks the state
            if world.turn % every == 0 or not world.living_ids():
                now = time.perf_counter()
                row = sample(world, minds, log, (now - t0) * 1000 / max(1, world.turn - last_turn))
                t0, last_turn = now, world.turn
                f.write(json.dumps(row) + "\n"); f.flush()
                rows.append(row)
                if progress:
                    print(f"turn {row['turn']}: {row['alive']} alive, {row['ms_per_turn']} ms/turn, "
                          f"{row['rss_mb']} MB now ({row['peak_mb']} peak), gen {row['max_generation']}, "
                          f"{row['recipes_per_person']} recipes/person", flush=True)
            if checkpoint_every and data and world.turn % checkpoint_every == 0:
                saved = save_and_reload(world, minds, data)
                if progress:
                    print(f"  checkpoint {saved['path'].name}: {saved['mb']} MB, reloaded in {saved['load_s']} s", flush=True)
            if not world.living_ids():
                break
    return rows


def save_and_reload(world, minds, data: Path) -> dict:
    """Save a checkpoint and load it back, to prove a world this old can be resumed."""
    from civsim.sim import checkpoint
    from civsim.sim.runner import LLMOptions
    path = checkpoint.save(checkpoint.checkpoint_path(data, world.turn), world, minds, "rule", LLMOptions())
    t = time.perf_counter()
    w2, m2, _ = checkpoint.load(path)[:3]
    load_s = round(time.perf_counter() - t, 1)
    assert w2.turn == world.turn and len(m2) == len(minds), "checkpoint didn't round-trip"
    return {"path": path, "mb": round(path.stat().st_size / 1e6, 1), "load_s": load_s}


def report(rows: list[dict], grow_factor: float = 2.0) -> dict:
    """What grew (by more than grow_factor between the first and last quarter) and what collapsed."""
    if len(rows) < 4:
        return {"note": "too few samples"}
    q = max(1, len(rows) // 4)
    early, late = rows[q - 1], rows[-1]
    grew = {}
    for part in ("world_sizes", "mind_sizes"):
        for k, v in late[part].items():
            a = early[part].get(k)
            a = a[0] if isinstance(a, list) else a
            b = v[0] if isinstance(v, list) else v
            if b >= 50 and (not a or b / a >= grow_factor):
                grew[f"{part}:{k}"] = [a, b]
    alive = [r["alive"] for r in rows]
    return {"turns": late["turn"], "alive": [min(alive), max(alive), alive[-1]],
            "ms_per_turn": [early["ms_per_turn"], late["ms_per_turn"]], "peak_mb": late["peak_mb"],
            "recipes_per_person": [early["recipes_per_person"], late["recipes_per_person"]],
            "max_generation": late["max_generation"], "grew": dict(sorted(grew.items(), key=lambda kv: -(kv[1][1] or 0)))}


def main(argv=None):
    ap = argparse.ArgumentParser(description="Soak test: run rule bots for a long time and watch what grows.")
    ap.add_argument("--world", default="worlds/realms.json")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--turns", type=int, default=100_000)
    ap.add_argument("--every", type=int, default=1000)
    ap.add_argument("--out", default="runs/soak.jsonl")
    ap.add_argument("--checkpoint-every", type=int, default=0)
    ap.add_argument("--data", default="runs/soak-ckpt")
    ap.add_argument("--resume", action="store_true", help="continue from the latest checkpoint in --data")
    ap.add_argument("--report", help="only print the report for an existing soak file")
    ap.add_argument("--check", type=int, nargs="?", const=1, default=0, metavar="N",
                    help="assert the world's invariants every N turns (civsim.world.invariants)")
    ap.add_argument("--profile", default=None, metavar="OUT", help="profile the soak with cProfile into OUT")
    args = ap.parse_args(argv)
    if args.report:
        rows = [json.loads(line) for line in Path(args.report).read_text().splitlines() if line.strip()]
        print(json.dumps(report(rows), indent=1))
        return
    from civsim.sim.runner import build_minds
    from civsim.world.world import World
    data = Path(args.data)
    if args.resume and data.exists():
        from civsim.sim import checkpoint
        world, minds, _ = checkpoint.load(checkpoint.latest(data))[:3]
    else:
        t = time.perf_counter()
        world = World.from_file(args.world, seed=args.seed)
        minds = build_minds(world, "rule")
        print(f"loaded {args.world} in {time.perf_counter() - t:.0f} s", flush=True)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    go = lambda: soak(world, minds, args.turns, args.every, out, args.checkpoint_every, data, check=args.check)  # noqa: E731
    if args.profile:
        from civsim.sim.profiling import profiled
        rows = profiled(go, args.profile)
    else:
        rows = go()
    print(json.dumps(report(rows), indent=1))


if __name__ == "__main__":
    main()
