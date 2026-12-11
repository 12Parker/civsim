"""Where do two runs part ways? (OpenTTD's desync debugging, 0 A.D.'s out-of-sync reports.)

    python -m civsim.sim.diverge a.jsonl b.jsonl
        two run logs (full logs, or light logs written with --hash-log): the first turn whose state hash differs,
        what each run did and saw happen that turn, and which parts of the world differ (from the nearest state
        both logs hold).

    python -m civsim.sim.diverge selfcheck --world worlds/realm-pair.json --turns 300
        runs the same world twice in fresh processes with different PYTHONHASHSEEDs (set order, dict order of
        hashed keys) and compares them: catches rules that depend on anything but the seed.

    python -m civsim.sim.diverge selfcheck --world X --turns 300 --against main
        runs this checkout and a git ref (in a temporary worktree) and compares: where a change altered play.

Exit code 0 when the runs agree, 1 when they part.
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from civsim.sim.log import read_lines

ROOT = Path(__file__).resolve().parents[2]


def turns_of(path) -> dict[int, dict]:
    return {r["turn"]: r for r in read_lines(path) if r.get("type") == "turn"}


def hash_of(rec: dict) -> str:
    return rec.get("state_hash") or rec.get("hash") or ""


def first_split(a: dict[int, dict], b: dict[int, dict]) -> int | None:
    """The first turn both logs hash where the hashes differ (None: they agree on every turn both hash)."""
    for t in sorted(set(a) & set(b)):
        ha, hb = hash_of(a[t]), hash_of(b[t])
        if ha and hb and ha != hb:
            return t
    return None


def diff(x, y, path: str = "", out: list | None = None, limit: int = 40) -> list[str]:
    """Paths where two JSON values differ (lists of dicts with an "id" are matched by id)."""
    out = [] if out is None else out
    if len(out) >= limit:
        return out
    if isinstance(x, dict) and isinstance(y, dict):
        for k in sorted(set(x) | set(y), key=str):
            if k not in x:
                out.append(f"{path}/{k}: only in b = {_short(y[k])}")
            elif k not in y:
                out.append(f"{path}/{k}: only in a = {_short(x[k])}")
            else:
                diff(x[k], y[k], f"{path}/{k}", out, limit)
    elif isinstance(x, list) and isinstance(y, list) and _ided(x) and _ided(y):
        diff({str(i["id"]): i for i in x}, {str(i["id"]): i for i in y}, path, out, limit)
    elif isinstance(x, list) and isinstance(y, list) and len(x) == len(y):
        for i, (u, v) in enumerate(zip(x, y)):
            diff(u, v, f"{path}[{i}]", out, limit)
    elif x != y:
        out.append(f"{path}: {_short(x)} -> {_short(y)}")
    return out


def _ided(xs) -> bool:
    return bool(xs) and all(isinstance(i, dict) and "id" in i for i in xs)


def _short(v, n: int = 120) -> str:
    s = repr(v)
    return s if len(s) <= n else s[:n] + "..."


def report(path_a, path_b) -> tuple[int | None, str]:
    a, b = turns_of(path_a), turns_of(path_b)
    if not a or not b:
        return None, "a log has no turns"
    hashed = [t for t in set(a) & set(b) if hash_of(a[t]) and hash_of(b[t])]
    if not hashed:
        return None, "neither log has per-turn hashes: write them with a full log or --hash-log"
    t = first_split(a, b)
    if t is None:
        return None, f"the runs agree on all {len(hashed)} hashed turns (up to turn {max(hashed)})"
    prev = max((u for u in hashed if u < t), default=None)
    lines = [f"the runs part at turn {t}" + (f" (last agreed at turn {prev})" if prev is not None else ""),
             f"  hashes: a {hash_of(a[t])}  b {hash_of(b[t])}"]
    ra, rb = a[t], b[t]
    if ra.get("actions") or rb.get("actions"):
        acts = diff(ra.get("actions", {}), rb.get("actions", {}))
        lines.append("  actions that turn: " + ("same" if not acts else ""))
        lines += [f"    {d}" for d in acts[:15]]
    ev = diff(_events_by_actor(ra), _events_by_actor(rb))
    lines.append("  events that turn: " + ("same" if not ev else ""))
    lines += [f"    {d}" for d in ev[:15]]
    states = [u for u in sorted(set(a) & set(b)) if u >= t and "state" in a[u] and "state" in b[u]]
    if states:
        s = states[0]
        d = diff(a[s]["state"], b[s]["state"])
        lines.append(f"  world state at turn {s}: {len(d)}{'+' if len(d) >= 40 else ''} differences")
        lines += [f"    {x}" for x in d[:25]]
    else:
        lines.append("  no state saved at or after that turn in both logs (a full log or --light-log 1 keeps it)")
    return t, "\n".join(lines)


def _events_by_actor(rec: dict) -> dict:
    out: dict = {}
    for i, e in enumerate(rec.get("events", [])):
        out.setdefault(f"{e.get('actor')}:{e.get('kind')}", []).append(e.get("data"))
    return out


def run_log(cwd: Path, world: str, turns: int, seed: int, out: Path, hashseed: str, full: bool = False) -> None:
    """A rule-bot run's log with a hash and state every turn. full=True writes a full log, which every older
    version of the runner can write (light logs with --hash-log are newer, and smaller)."""
    env = {**os.environ, "PYTHONHASHSEED": hashseed}
    cmd = [sys.executable, "-m", "civsim.sim.runner", "--world", str(Path(world).resolve()), "--turns", str(turns),
           "--seed", str(seed), "--backend", "rule", "--log", str(out)]
    cmd += [] if full else ["--light-log", "1", "--hash-log"]
    subprocess.run(cmd, cwd=cwd, env=env, check=True, stdout=subprocess.DEVNULL)


def selfcheck(world: str, turns: int, seed: int, against: str | None) -> tuple[int | None, str]:
    with tempfile.TemporaryDirectory(prefix="civsim-diverge-") as tmp:
        tmp = Path(tmp)
        a, b = tmp / "a.jsonl", tmp / "b.jsonl"
        run_log(ROOT, world, turns, seed, a, "1", full=bool(against))
        if against:
            wt = tmp / "ref"
            subprocess.run(["git", "worktree", "add", "--detach", str(wt), against], cwd=ROOT, check=True,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                run_log(wt, world, turns, seed, b, "1", full=True)
            finally:
                subprocess.run(["git", "worktree", "remove", "--force", str(wt)], cwd=ROOT, check=False)
        else:
            run_log(ROOT, world, turns, seed, b, "2")
        return report(a, b)


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "selfcheck":
        ap = argparse.ArgumentParser(prog="diverge selfcheck")
        ap.add_argument("--world", default=str(ROOT / "civsim" / "world" / "base.json"))
        ap.add_argument("--turns", type=int, default=300)
        ap.add_argument("--seed", type=int, default=3)
        ap.add_argument("--against", default=None, help="a git ref to compare this checkout with")
        a = ap.parse_args(argv[1:])
        t, text = selfcheck(a.world, a.turns, a.seed, a.against)
    else:
        ap = argparse.ArgumentParser(prog="diverge", description=__doc__.split("\n\n")[0])
        ap.add_argument("a")
        ap.add_argument("b")
        a = ap.parse_args(argv)
        t, text = report(a.a, a.b)
    print(text)
    return 0 if t is None else 1


if __name__ == "__main__":
    sys.exit(main())
