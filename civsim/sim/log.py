"""JSONL turn log: one header line, then one line per turn. Enough to replay or inspect a run.

A path ending in .gz is written gzipped (T8: about 10x smaller); `read_lines` reads either kind.

    python -m civsim.sim.log prune runs            # list what pruning would do
    python -m civsim.sim.log prune runs --apply    # gzip old logs, thin old checkpoints
"""
from __future__ import annotations

import gzip
import json
import time
from pathlib import Path


def open_text(path: str | Path, mode: str = "r"):
    """Open a run log for text reading or writing, gzipped if the name ends in .gz."""
    path = Path(path)
    if path.suffix == ".gz":
        return gzip.open(path, mode + "t", encoding="utf-8", compresslevel=6)
    return path.open(mode, encoding="utf-8")


def read_lines(path: str | Path):
    """Each record of a run log, plain or gzipped."""
    with open_text(path) as f:
        for line in f:
            if line.strip():
                yield json.loads(line)


def compact_state(snap: dict, last_tiles: dict) -> dict:
    """A turn's state for logs and live frames: people and buildings in full; only tiles whose
    resources/buildings changed since `last_tiles` (which is updated); plus each optional world layer."""
    changed = {}
    for t in snap["tiles"]:
        key = f"{t['pos'][0]},{t['pos'][1]}"
        val = {"r": t["resources"], "b": t["building_id"]}
        if last_tiles.get(key) != val:
            changed[key] = last_tiles[key] = val
    out = {"people": [p for p in snap["people"] if p["alive"]], "buildings": snap["buildings"], "tiles": changed}
    if "animals" in snap:
        out["animals"] = [[a["species"], a["pos"][0], a["pos"][1], a["id"]] for a in snap["animals"]]
    for key in ("weather", "place_names", "roads", "settlements", "sites", "artworks", "landwork", "designs", "paintings",
                "heirlooms", "rituals", "wards", "rituals_done", "ruins", "awake", "books", "libraries", "summits", "society",
                "strongholds", "graves", "party", "tech"):
        if key in snap:
            out[key] = snap[key]
    if "parts" in snap:
        out["parts"] = [[p["pos"][0], p["pos"][1], p["slot"], p["material"], p["shape"], p["burning"]]
                        for p in snap["parts"]]
    return out


class TurnLogger:
    def __init__(self, path: str | Path, light_every: int = 0, append: bool = False, hashes: bool = False):
        """light_every > 0: a light log for long runs. Observations are left out, and minds and
        world state are written only every that many turns (events are written every turn).
        append=True continues an existing log (a resumed run) instead of starting a new one."""
        self.light_every = light_every
        self.hashes = hashes                 # light logs: the state hash on every line (for diverge)
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._f = open_text(self.path, "a" if append else "w")
        self._last_tiles: dict[str, dict] = {}

    def header(self, world, backends: dict[str, str]) -> None:
        snap = world.snapshot()
        self._write({"type": "header", "world": world.spec, "seed": world.seed,
                     "backends": backends, "initial_state": snap})
        for t in snap["tiles"]:
            self._last_tiles[f"{t['pos'][0]},{t['pos'][1]}"] = {"r": t["resources"], "b": t["building_id"]}

    def turn(self, turn: int, observations: dict, actions: dict, events: list, state_hash: str,
             minds: dict | None = None, snapshot: dict | None = None) -> None:
        if self.light_every:
            line = {"type": "turn", "turn": turn, "events": events}
            if state_hash:
                line["hash"] = state_hash
            if turn % self.light_every == 0:
                line.update(actions=actions, minds=minds or {}, state=self._compact(snapshot))
            self._write(line)
            return
        line = {"type": "turn", "turn": turn, "observations": observations, "actions": actions,
                "minds": minds or {}, "events": events, "state_hash": state_hash}
        if snapshot is not None:
            line["state"] = self._compact(snapshot)
        self._write(line)

    def _compact(self, snap: dict) -> dict:
        return compact_state(snap, self._last_tiles)

    def footer(self, world) -> None:
        self._write({"type": "footer", "final_state": world.snapshot(), "state_hash": world.state_hash()})

    def seed_tiles(self, snapshot: dict) -> None:
        """Start tile diffs from this state (when appending to a resumed run's log)."""
        for t in snapshot["tiles"]:
            self._last_tiles[f"{t['pos'][0]},{t['pos'][1]}"] = {"r": t["resources"], "b": t["building_id"]}

    def _write(self, obj: dict) -> None:
        self._f.write(json.dumps(obj, separators=(",", ":")) + "\n")

    def flush(self) -> None:
        self._f.flush()

    def close(self) -> None:
        self._f.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


# ---------------------------------------------------------------- pruning old runs (T8)

def prune(root: str | Path, apply: bool = False, older_than_days: float = 1.0, keep_checkpoints: int = 3) -> list[str]:
    """What to do with old runs under `root`: gzip plain logs not touched for `older_than_days`, and in each
    live data directory keep only the newest `keep_checkpoints` checkpoints. Nothing is deleted except
    surplus checkpoints, and only with apply=True. Returns the actions, as lines."""
    root, now, out = Path(root), time.time(), []
    for log in sorted(root.rglob("*.jsonl")):
        if now - log.stat().st_mtime < older_than_days * 86400:
            continue
        gz = log.with_suffix(".jsonl.gz")
        out.append(f"gzip {log} ({log.stat().st_size // 1_000_000} MB)")
        if apply:
            with log.open("rb") as src, gzip.open(gz, "wb", compresslevel=6) as dst:
                while chunk := src.read(1 << 20):
                    dst.write(chunk)
            log.unlink()
    for d in sorted({p.parent for p in root.rglob("turn-*.ckpt")}):
        ckpts = sorted(d.glob("turn-*.ckpt"))
        for c in ckpts[:-keep_checkpoints] if keep_checkpoints else ckpts:
            out.append(f"remove {c} ({c.stat().st_size // 1_000} KB)")
            if apply:
                c.unlink()
    return out


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description="Run logs: prune old runs.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("prune", help="gzip old logs and thin old checkpoints (lists only, unless --apply)")
    p.add_argument("root", nargs="?", default="runs")
    p.add_argument("--apply", action="store_true")
    p.add_argument("--older-than-days", type=float, default=1.0)
    p.add_argument("--keep-checkpoints", type=int, default=3)
    args = ap.parse_args(argv)
    lines = prune(args.root, args.apply, args.older_than_days, args.keep_checkpoints)
    print("\n".join(lines) or "nothing to prune")
    if lines and not args.apply:
        print("(nothing changed; add --apply to do it)")


if __name__ == "__main__":
    main()
