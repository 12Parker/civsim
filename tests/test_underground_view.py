"""U1-U5 of docs/realms-plan.md: the viewer can take you underground."""
import json
from pathlib import Path

from civsim.sim.log import compact_state
from civsim.sim.replay import FrameBuilder, _caves
from civsim.world.world import World

PAGE = (Path(__file__).resolve().parents[1] / "viewer" / "world3d.html").read_text()


def test_cave_meta_carries_ore_pools_systems_and_wonders():
    caves = {"cells": {"1,1": {"stone": 2}, "1,2": {"stone": 2, "tin": 3}, "2,2": {"stone": 2, "fish": 1}},
             "entrances": [[1, 1]], "systems": [{"id": "cave1", "mouths": [[1, 1]], "size": 3}]}
    lms = [{"id": "lm1", "kind": "crystal cavern", "pos": [2, 2], "underground": True}, {"id": "lm2", "kind": "peak", "pos": [5, 5]}]
    c = _caves(caves, lms)
    assert c["cells"] == ["1,1", "1,2", "2,2"] and c["entrances"] == [[1, 1]]
    assert c["res"] == {"1,2": {"tin": 3}, "2,2": {"fish": 1}}                 # stone everywhere isn't sent
    assert c["systems"][0]["id"] == "cave1" and [w["id"] for w in c["wonders"]] == ["lm1"]


def test_paintings_reach_frames():
    w = World.from_file(Path(__file__).parent / "worlds" / "prototype.json", seed=1)
    snap = w.snapshot()
    snap["paintings"] = [{"pos": [1, 1], "message": "we were here", "by": "ada", "turn": 3, "band": 0}]
    state = compact_state(snap, {})
    assert state["paintings"][0]["message"] == "we were here"
    fb = FrameBuilder(w.spec, w.seed, w.snapshot(), {})
    fb.add({"turn": 0, "events": [], "actions": {}, "minds": {}, "state": state})
    assert fb.frames[-1]["paintings"][0]["pos"] == [1, 1]


def test_viewer_goes_below():
    for needle in ("function buildCave()", "function setBelow(", "function caveWalk(", "function belowLights()",
                   "function drawPaintings(", "function caveLabels(", "function snapIntoCave()"):
        assert needle in PAGE, needle
    assert 'id="belowBtn"' in PAGE and '(e.key !== "b" && e.key !== "B")' in PAGE    # B and a button
    assert "if (BELOW.on) return caveFloorAt(px, pz);" in PAGE                      # you walk on the cave floor
    assert "world.visible = false" in PAGE and "world.visible = true" in PAGE       # the surface is hidden below
    assert "|| BELOW.on) return false;" in PAGE                                      # no hero sky below
    assert "BELOW.pool" in PAGE and "for (let i = 0; i < 6; i++)" in PAGE            # a fixed number of lights


def test_cave_models_are_packed():
    from civsim.sim import assets
    b = json.loads(assets.BUNDLE.read_text())
    for k in ("d_torch", "d_torch_held", "d_rubble", "d_column", "ore_tin", "ore_iron", "ore_silver", "ore_gold"):
        assert k in b["kinds"], k
