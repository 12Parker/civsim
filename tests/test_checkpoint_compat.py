"""L2 of docs/longrun-plan.md: checkpoints written by older code keep loading."""
import dataclasses
import pickle
from pathlib import Path

import pytest

from civsim.sim import checkpoint
from civsim.sim.runner import run

FIXTURES = sorted((Path(__file__).parent / "checkpoints").glob("*.ckpt"))


@pytest.mark.parametrize("path", FIXTURES, ids=[p.name for p in FIXTURES])
def test_old_checkpoints_load_and_play_on(path):
    world, minds, backend, _, _ = checkpoint.load(path)
    turn = world.turn
    run(world, minds, 10)
    assert world.turn == turn + 10 and world.living_ids()


def test_missing_fields_are_filled_from_defaults():
    from civsim.body.person import Person
    field = next(f for f in dataclasses.fields(Person) if f.default_factory is not dataclasses.MISSING)
    world, minds, *_ = checkpoint.load(FIXTURES[0])
    p = world.people[sorted(world.people)[0]]
    del p.__dict__[field.name]                         # as if the field had been added after the save
    p2 = pickle.loads(pickle.dumps(p))
    assert field.name not in p2.__dict__
    assert checkpoint.fill_defaults({"x": [p2]}) >= 1 and field.name in p2.__dict__


def test_renamed_classes_and_older_formats(tmp_path, monkeypatch):
    world, minds, *_ = checkpoint.load(FIXTURES[0])
    # a format bump with a migration still loads the old file
    monkeypatch.setattr(checkpoint, "FORMAT", checkpoint.FORMAT + 1)
    seen = []
    monkeypatch.setitem(checkpoint.MIGRATIONS, checkpoint.FORMAT - 1, lambda s: seen.append(1) or s)
    checkpoint.load(FIXTURES[0])
    assert seen == [1]
    # without one it's refused
    monkeypatch.delitem(checkpoint.MIGRATIONS, checkpoint.FORMAT - 1)
    with pytest.raises(ValueError):
        checkpoint.load(FIXTURES[0])


@pytest.mark.parametrize("kind", ["small", "chunked"])
def test_saving_drops_caches_and_changes_nothing(tmp_path, kind):
    # L1: caches are rebuilt on load; a saved-and-reloaded world plays out exactly as one that never stopped
    import json
    from civsim.sim.runner import LLMOptions, build_minds
    from civsim.world.gen import generate
    from civsim.world.world import World
    spec = generate(seed=7, width=40, height=30, founders=6, **({"chunked": True, "dormant": True} if kind == "chunked" else {}))
    a = World(json.loads(json.dumps(spec)), seed=2)
    ma = build_minds(a, "rule")
    run(a, ma, 40)
    path = checkpoint.save(tmp_path / "c.ckpt", a, ma, "rule", LLMOptions())
    assert b"neighbor_cache" not in pickle.dumps(a)
    b, mb, *_ = checkpoint.load(path)
    run(a, ma, 40)
    run(b, mb, 40)
    assert a.state_hash() == b.state_hash() and b.neighbor_cache is not None
