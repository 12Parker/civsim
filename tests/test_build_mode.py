"""M33: the player's build mode: check whether a piece would stand, shape its part, place it."""
import json

import pytest

from civsim.sim.live import LiveSim
from civsim.sim.runner import LLMOptions, build_minds
from civsim.world.gen import generate
from civsim.world.world import World


def _sim(tmp_path):
    w = World(json.loads(json.dumps(generate(seed=3, width=32, height=24, founders=3, fire=True, build=True))), seed=1)
    sim = LiveSim(w, build_minds(w, "rule"), "rule", LLMOptions(), tmp_path, tick_seconds=0, checkpoint_every=0)
    pid = sorted(w.living_ids())[0]
    sim.control({"play": {"as": pid}})
    return sim, w, pid


def test_check_then_shape_then_place(tmp_path):
    sim, w, pid = _sim(tmp_path)
    p = w.people[pid]
    p.capacity = 100
    p.add("wood", 10)
    p.pos = next(q for q in sorted(w.tiles) if w.walkable(q) and w.tiles[q].building_id is None
                 and all(w.in_bounds(w.grid.step(q, d)) and w.walkable(w.grid.step(q, d)) for d in w.grid.dirs))
    ok = sim.control({"play": {"check": {"shape": "wall", "material": "wood", "slot": "wall_e", "level": 0}}})["play_result"]
    assert ok["ok"] and ok["error"] is None
    bad = sim.control({"play": {"check": {"shape": "roof", "material": "wood", "slot": "roof", "level": 0}}})["play_result"]
    assert not bad["ok"] and "hold" in bad["error"]                # a roof needs walls under it
    r = sim.control({"play": {"build": {"shape": "wall", "material": "wood", "slot": "wall_e", "level": 0}}})["play_result"]
    assert r["doing"] == "shape"                                   # the part first
    sim.step_once()
    assert p.count("wood_wall") == 1
    r = sim.control({"play": {"build": {"shape": "wall", "material": "wood", "slot": "wall_e", "level": 0}}})["play_result"]
    assert r["doing"] == "place"
    sim.step_once()
    assert any(s == "wall_e@0" or s.startswith("wall_") for (q, s) in w.placed)
    with pytest.raises(ValueError):
        sim.control({"play": {"build": {"shape": "nope", "material": "wood", "slot": "centre"}}})
    sim.stop(save=False)
