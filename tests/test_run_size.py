"""T8 of docs/terrain-plan.md: gzipped run logs that every reader opens, and pruning old runs."""
import gzip
import os
import time

from civsim.sim.log import TurnLogger, prune, read_lines
from civsim.sim.mindstats import read as read_minds
from civsim.sim.replay import build_replay
from civsim.sim.runner import build_minds
from civsim.world.world import World
from tests.conftest import HEX


def logged(path, turns=40):
    w = World.from_file(HEX, seed=2)
    minds = build_minds(w, "rule")
    with TurnLogger(path, light_every=5) as lg:
        lg.header(w, {})
        from civsim.sim.runner import step
        for _ in range(turns):
            step(w, minds, lg)
        lg.footer(w)
    return w


def test_gzipped_logs_hold_the_same_run_and_are_much_smaller(tmp_path):
    logged(tmp_path / "a.jsonl")
    logged(tmp_path / "a.jsonl.gz")
    plain, packed = list(read_lines(tmp_path / "a.jsonl")), list(read_lines(tmp_path / "a.jsonl.gz"))
    assert plain == packed and packed[0]["type"] == "header" and packed[-1]["type"] == "footer"
    assert (tmp_path / "a.jsonl.gz").stat().st_size * 5 < (tmp_path / "a.jsonl").stat().st_size
    assert gzip.open(tmp_path / "a.jsonl.gz").read(1)                  # a real gzip file
    assert build_replay(tmp_path / "a.jsonl.gz")["frames"] == build_replay(tmp_path / "a.jsonl")["frames"]
    assert read_minds(tmp_path / "a.jsonl.gz") == read_minds(tmp_path / "a.jsonl")


def test_prune_lists_first_then_gzips_old_logs_and_thins_checkpoints(tmp_path):
    logged(tmp_path / "old.jsonl", 10)
    logged(tmp_path / "new.jsonl", 10)
    old = time.time() - 3 * 86400
    os.utime(tmp_path / "old.jsonl", (old, old))
    live = tmp_path / "live"
    live.mkdir()
    for t in range(5):
        (live / f"turn-{t:09d}.ckpt").write_bytes(b"x")
    plan = prune(tmp_path, keep_checkpoints=2)
    assert plan[0].startswith("gzip") and "old.jsonl" in plan[0] and len(plan) == 1 + 3
    assert (tmp_path / "old.jsonl").exists() and len(list(live.glob("*.ckpt"))) == 5    # nothing changed yet
    before = list(read_lines(tmp_path / "old.jsonl"))
    prune(tmp_path, apply=True, keep_checkpoints=2)
    assert not (tmp_path / "old.jsonl").exists() and list(read_lines(tmp_path / "old.jsonl.gz")) == before
    assert (tmp_path / "new.jsonl").exists()
    assert sorted(p.name for p in live.glob("*.ckpt")) == ["turn-000000003.ckpt", "turn-000000004.ckpt"]
