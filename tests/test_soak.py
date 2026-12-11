"""L1 of docs/longrun-plan.md: the soak test harness."""

from civsim.sim import soak
from civsim.sim.runner import build_minds
from civsim.world.world import World
from tests.conftest import generated


def test_soak_samples_sizes_and_round_trips_a_checkpoint(tmp_path):
    w = World.from_file(generated("soak", width=32, height=24, founders=6), seed=1)
    minds = build_minds(w, "rule")
    out = tmp_path / "soak.jsonl"
    rows = soak.soak(w, minds, 60, 20, out, checkpoint_every=40, data=tmp_path / "ckpt", progress=False)
    assert [r["turn"] for r in rows] == [20, 40, 60] and len(out.read_text().splitlines()) == 3
    r = rows[-1]
    assert r["alive"] > 0 and r["ms_per_turn"] > 0 and r["peak_mb"] > 0
    assert "people" in r["world_sizes"] and any(k.startswith("memory") for k in r["mind_sizes"])
    assert sorted(p.name for p in (tmp_path / "ckpt").iterdir()) == ["turn-000000040.ckpt"]


def test_report_flags_growth():
    rows = [{"turn": t, "alive": 10, "ms_per_turn": 5, "peak_mb": 100, "recipes_per_person": 3, "max_generation": 0,
             "world_sizes": {"books": t, "people": 10}, "mind_sizes": {"memory.items": [t * 10, t]}} for t in range(100, 900, 100)]
    rep = soak.report(rows)
    assert "world_sizes:books" in rep["grew"] and "mind_sizes:memory.items" in rep["grew"]
    assert "world_sizes:people" not in rep["grew"]
