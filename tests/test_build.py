"""M29: the build grid, pieces in storeys held up by structural integrity."""
import json
import pickle

import pytest

from civsim.mind.backends.planner_bot import PlannerBackend
from civsim.mind.experience import encode_event
from civsim.mind.llm.prompt import describe_event
from civsim.mind.mind import Mind
from civsim.protocol.legal import legal_actions
from civsim.sim.runner import build_minds, step
from civsim.world import build as B
from civsim.world.gen import add_build, generate
from civsim.world.world import World
from tests.conftest import PROTO, act, turn
from tests.test_planner import Scripted, decide, plan


def grid_world(seed=1) -> World:
    spec = json.loads(PROTO.read_text())
    spec["resources"]["reeds"] = {"regen_every": 0}
    add_build(spec)
    w = World(spec, seed)
    ada = w.people["ada"]
    ada.pos, ada.capacity = (2, 2), 1000                 # open grass with grass all around
    for m, n in {"wood": 200, "stone": 200, "reeds": 100}.items():
        ada.add(m, n)
    return w


def put(w, shape, material, slot, level=0, where="here", pid="ada", ok=True):
    p = w.people[pid]
    p.energy = 10
    errs, _ = turn(w, {pid: act("shape", shape=shape, material=material)})
    assert errs[pid] is None, errs[pid]
    p.energy = 10
    errs, ev = turn(w, {pid: act("place", part=f"{material}_{shape}", slot=slot, level=level, where=where)})
    assert (errs[pid] is None) == ok, errs[pid]
    return errs[pid], ev


def test_grid_slots_and_shapes():
    w = grid_world()
    assert B.enabled(w) and B.levels(w) == 4
    assert len(B.slots(w)) == 4 * (1 + 4 + 1 + 1)          # square prototype: 4 walls per tile
    assert {"post", "floor", "wall", "door", "roof", "stairs", "hearth", "chest"} <= set(w.shapes)
    assert w.observe("ada")["catalog"]["levels"] == 4
    assert not B.enabled(World.from_file(PROTO))


def test_walls_on_a_shared_edge_are_one_wall():
    w = grid_world()
    put(w, "wall", "wood", "wall_e")
    err, _ = put(w, "wall", "wood", "wall_w", where="e", ok=False)
    assert "already a wood wall" in err
    assert B.canonical(w, (3, 2), "wall_w@0") == ((2, 2), "wall_e@0")


def test_pieces_must_be_held_up():
    w = grid_world()
    err, _ = put(w, "wall", "wood", "wall_e", level=1, ok=False)
    assert "wouldn't hold" in err and "wall below" in err
    err, _ = put(w, "floor", "wood", "floor", level=1, ok=False)
    assert "upper floor" in err
    err, _ = put(w, "roof", "reeds", "roof", level=0, ok=False)
    assert "roof needs walls" in err
    put(w, "wall", "wood", "wall_e")
    put(w, "wall", "wood", "wall_e", level=1)
    put(w, "floor", "wood", "floor", level=1)
    assert w.placed[((2, 2), "floor@1")].support == pytest.approx(0.9)
    put(w, "roof", "reeds", "roof", level=1)
    err, _ = put(w, "roof", "reeds", "roof", level=0, ok=False)
    assert "floor above" in err


def test_materials_decide_how_far_a_floor_spans_and_how_high_walls_go():
    w = grid_world()
    ada = w.people["ada"]
    ada.pos = (2, 6)                                             # a dry row: (2..7, 6)
    put(w, "wall", "wood", "wall_n")
    put(w, "floor", "wood", "floor", level=1)                    # 0.9 on the wall
    supports = [0.9]
    for x in range(2, 6):
        ada.pos = (x, 6)
        put(w, "floor", "wood", "floor", level=1, where="e")     # each one held from the side
        supports.append(w.placed[((x + 1, 6), "floor@1")].support)
    assert supports == pytest.approx([0.9, 0.7, 0.5, 0.3, 0.1])
    ada.pos = (6, 6)
    err, _ = put(w, "floor", "wood", "floor", level=1, where="e", ok=False)
    assert "wouldn't hold" in err
    w2 = grid_world()
    put(w2, "wall", "reeds", "wall_e")                           # 1.0 on the ground
    put(w2, "wall", "reeds", "wall_e", level=1)                  # 0.65
    put(w2, "wall", "reeds", "wall_e", level=2)                  # 0.30
    err, _ = put(w2, "wall", "reeds", "wall_e", level=3, ok=False)
    assert "wouldn't hold" in err
    put(w2, "wall", "stone", "wall_w")
    for lv in (1, 2, 3):
        put(w2, "wall", "stone", "wall_w", level=lv)             # stone stacks: 0.85 at the top
    assert w2.placed[B.canonical(w2, (2, 2), "wall_w@3")].support == pytest.approx(0.85)


def test_taking_a_support_brings_down_what_it_held_as_rubble():
    w = grid_world()
    put(w, "wall", "wood", "wall_e")
    put(w, "floor", "wood", "floor", level=1)
    put(w, "roof", "reeds", "roof", level=0, ok=False)
    put(w, "wall", "wood", "wall_e", level=1)
    put(w, "roof", "reeds", "roof", level=1)
    wood_before = w.tiles[(2, 2)].resources.get("wood", 0)
    w.people["ada"].energy = 10
    errs, ev = turn(w, {"ada": act("take", slot="wall_e", level=0)})
    assert errs["ada"] is None
    fell = [e for e in ev if e["kind"] == "collapsed"]
    assert fell and set(fell[0]["data"]["pieces"]) == {"wood floor", "wood wall", "reeds roof"}
    assert "ada" in fell[0]["data"]["owners"] and "ada" in fell[0]["involves"]
    assert not w.placed
    assert w.tiles[(2, 2)].resources["wood"] > wood_before          # rubble to gather again
    assert describe_event(fell[0], "bram", {"ada": "Ada"}).startswith("Part of a building collapsed at 2,2")
    memory = encode_event(fell[0], "ada", {"ada": "Ada"})
    assert memory.text.startswith("My building at 2,2 collapsed") and memory.valence < 0


def test_where_pieces_can_go():
    w = grid_world()
    water = next(p for p in sorted(w.tiles) if not w.walkable(p) and any(w.walkable(q) for q in w.neighbors(p)))
    ada = w.people["ada"]
    ada.pos = next(p for p in w.neighbors(water) if w.walkable(p))
    d = next(d for d in w.grid.dirs if w.grid.step(ada.pos, d) == water)
    err, _ = put(w, "floor", "wood", "floor", where=d, ok=False)
    assert "can't build on" in err
    put(w, "wall", "wood", f"wall_{d}")                           # a wall on the shore is fine
    ada.pos = (2, 2)
    w.place_building("hut", (3, 2))
    err, _ = put(w, "floor", "wood", "floor", where="e", ok=False)
    assert "hut already stands" in err
    err, _ = put(w, "wall", "wood", "floor", ok=False)
    assert "goes in wall slots" in err


def test_options_and_planner_speak_in_storeys():
    w = grid_world()
    ada = w.people["ada"]
    ada.add("wood_wall", 1)
    opts = {o.key: o for o in legal_actions(w, "ada")}
    place = [o for k, o in opts.items() if k.startswith("place_wood_wall_")]
    assert place and all(o.action.params["level"] == 0 for o in place)
    assert "wall, ground level of your tile" in place[0].description
    client = Scripted(plan({"do": "place", "part": "wood wall", "slot": "wall_e", "level": 0},
                           {"do": "take", "slot": "wall_e", "level": 0}))
    mind = Mind(person_id="ada", backend=PlannerBackend(seed=1, client=client), traits=ada.traits)
    done = []
    for _ in range(2):
        ada.energy = 10
        done.append(decide(w, "ada", mind).type)
    assert done == ["place", "take"] and sum(v["rejected"] for v in w.stats["ada"].values()) == 0
    assert "storeys 0-3" in client.prompts[0]


def test_checkpoint_and_snapshot_keep_support():
    w = grid_world()
    put(w, "wall", "stone", "wall_e")
    snap = w.snapshot()["parts"][0]
    assert snap["slot"] == "wall_e@0" and snap["support"] == 1.0
    w2 = pickle.loads(pickle.dumps(w))
    assert w2.state_hash() == w.state_hash()


def test_generated_build_world_runs_reproducibly_with_random_builders():
    spec = generate(seed=7, fire=True, build=True)
    assert spec["parts"]["levels"] == 4 and "hearth" in spec["parts"]["shapes"]

    def run():
        w = World(json.loads(json.dumps(spec)), seed=4)
        minds = build_minds(w, "random")
        for p in w.people.values():                              # give them pieces to place
            p.capacity = 99
            for item in ("wood_wall", "stone_wall", "wood_floor", "wood_post", "reeds_roof"):
                p.add(item, 6)
        for _ in range(150):
            for p in w.people.values():                          # random minds starve; keep them going
                p.satiety, p.energy = w.body.max_satiety, 10
            step(w, minds)
        return w.state_hash(), len(w.placed), sum(w.stats[p]["place"]["ok"] for p in w.stats)
    first = run()
    assert first == run() and first[2] > 0


def test_a_rule_bot_walled_in_takes_a_wall_down():
    w = grid_world()
    for d in w.grid.dirs:
        put(w, "wall", "wood", f"wall_{d}")
    minds = build_minds(w, "rule")
    ada = w.people["ada"]
    taken = []
    for _ in range(3):
        ada.energy = 10
        taken += [e for e in step(w, minds) if e["kind"] in ("took", "taken", "part_taken") and e["actor"] == "ada"]
    walls = sum(1 for d in w.grid.dirs if (B.canonical(w, (2, 2), f"wall_{d}@0")) in w.placed)
    assert walls < len(w.grid.dirs), "a way out was made"
