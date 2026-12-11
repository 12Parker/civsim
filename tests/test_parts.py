"""M17: parts (a material in a shape) placed in tile slots, alongside fixed buildings."""
from civsim.mind.llm.plan_prompt import plan_system
import json
import pickle

import pytest

from civsim.mind.backends.planner_bot import PlannerBackend
from civsim.mind.llm.prompt import describe_event, render
from civsim.mind.mind import Mind
from civsim.mind.backends.rule_bot import RuleBackend
from civsim.protocol.legal import legal_actions
from civsim.sim.runner import build_minds, step
from civsim.world import parts as P
from civsim.world.gen import SHAPES, add_parts, generate
from civsim.world.world import World
from tests.conftest import PROTO, act, kinds, turn
from tests.test_planner import Scripted, decide, plan


def parts_world(seed=1) -> World:
    spec = json.loads(PROTO.read_text())          # square grid; resources wood, stone, berries, fish
    add_parts(spec)
    return World(spec, seed)


def do(w, pid, type_, **params):
    w.people[pid].energy = 10
    errs, ev = turn(w, {pid: act(type_, **params)})
    assert errs[pid] is None, errs[pid]
    return ev


# ---------------------------------------------------------------- data

def test_shapes_load_and_validate():
    assert P.load_shapes(None) == {}
    with pytest.raises(ValueError, match="'_'"):
        P.load_shapes({"shapes": {"big_log": {"from": {"wood": 1}}}})
    with pytest.raises(ValueError, match="slot kinds"):
        P.load_shapes({"shapes": {"log": {"from": {"wood": 1}, "fits": ["chimney"]}}})
    with pytest.raises(ValueError, match="positive"):
        P.load_shapes({"shapes": {"log": {"from": {"wood": 0}}}})


def test_add_parts_keeps_only_materials_the_world_has():
    w = parts_world()
    assert set(w.shapes) == {"log", "block", "panel"}    # no reeds, fiber or clay in the prototype
    assert w.shapes["block"].sources == (("stone", 2),)
    assert set(P.slots(w)) == {"ground", "top", "edge_n", "edge_e", "edge_s", "edge_w"}


def test_worlds_without_parts_are_unchanged():
    w = World.from_file(PROTO)
    assert not w.shapes and "parts" not in w.snapshot()
    assert "can't be made" in w.validate(w.people["ada"], act("shape", shape="log", material="wood"))
    assert "shapes" not in w.observe("ada")["catalog"]


# ---------------------------------------------------------------- shape, place, take

def test_shape_turns_material_into_a_part_item():
    w = parts_world()
    ada = w.people["ada"]
    ada.add("wood", 3)
    ev = do(w, "ada", "shape", shape="log", material="wood")
    assert ada.count("wood") == 1 and ada.count("wood_log") == 1
    assert "shaped" in kinds(ev, "ada")
    assert "takes 2 wood" in w.validate(ada, act("shape", shape="log", material="wood"))
    assert "made from wood" in w.validate(ada, act("shape", shape="log", material="stone"))
    assert "unknown shape" in w.validate(ada, act("shape", shape="spire", material="wood"))
    assert w.properties_of("wood_log") == w.properties_of("wood")


def test_place_and_take_round_trip():
    w = parts_world()
    ada = w.people["ada"]
    ada.add("stone_block", 1)
    ev = do(w, "ada", "place", part="stone_block", slot="edge_e")
    part = w.placed[(ada.pos, "edge_e")]
    assert part.material == "stone" and part.shape == "block" and part.hp == 5 and part.owner_id == "ada"
    assert ada.count("stone_block") == 0 and "placed" in kinds(ev, "ada")
    ada.add("stone_block", 1)
    assert "already a stone block" in w.validate(ada, act("place", part="stone_block", slot="edge_e"))
    tile = next(t for t in w.observe("ada")["visible_tiles"] if tuple(t["pos"]) == ada.pos)
    assert tile["parts"] == {"edge_e": "stone block"}
    ev = do(w, "ada", "take", slot="edge_e")
    assert ada.count("stone_block") == 2 and not w.placed and "took" in kinds(ev, "ada")


def test_place_rules():
    w = parts_world()
    ada = w.people["ada"]
    ada.add("stone_block", 2)
    ada.add("wood_panel", 1)
    v = lambda **p: w.validate(ada, act("place", **p))                    # noqa: E731
    assert "goes in ground or edge" in v(part="stone_block", slot="top")
    assert "slot must be" in v(part="stone_block", slot="roof")
    assert "not a part" in v(part="berries", slot="ground")
    assert "aren't carrying" in v(part="wood_log", slot="ground")
    assert "where must be" in v(part="stone_block", slot="ground", where="up")
    water = next(p for p in sorted(w.tiles) if not w.walkable(p) and any(w.walkable(q) for q in w.neighbors(p)))
    ada.pos = next(p for p in w.neighbors(water) if w.walkable(p))
    d = next(d for d in w.grid.dirs if w.grid.step(ada.pos, d) == water)
    assert f"can't place parts on {w.tiles[water].terrain}" in v(part="stone_block", slot="ground", where=d)
    ada.pos = (2, 1)
    w.place_building("hut", (3, 1))
    assert "hut already stands" in v(part="stone_block", slot="ground", where="e")


def test_a_top_rests_on_edges_and_holds_them():
    w = parts_world()
    ada = w.people["ada"]
    ada.add("stone_block", 2)
    ada.add("wood_panel", 1)
    assert "needs 2 edge parts" in w.validate(ada, act("place", part="wood_panel", slot="top"))
    do(w, "ada", "place", part="stone_block", slot="edge_n")
    do(w, "ada", "place", part="stone_block", slot="edge_w")
    do(w, "ada", "place", part="wood_panel", slot="top")
    assert "take the top first" in w.validate(ada, act("take", slot="edge_n"))
    do(w, "ada", "take", slot="top")
    do(w, "ada", "take", slot="edge_n")


def test_place_on_the_next_tile_and_buildings_need_clear_ground():
    w = parts_world()
    ada = w.people["ada"]
    ada.pos = (2, 2)
    ada.add("wood_log", 1)
    do(w, "ada", "place", part="wood_log", slot="ground", where="e")
    assert ((3, 2), "ground") in w.placed
    ada.pos = (3, 2)
    ada.known_recipes.add("hut")
    ada.add("wood", 6)
    ada.add("stone", 2)
    assert "parts are in the way" in w.validate(ada, act("build", type="hut"))


def test_take_needs_a_free_hand():
    w = parts_world()
    ada = w.people["ada"]
    ada.add("wood_log", 1)
    do(w, "ada", "place", part="wood_log", slot="ground")
    ada.add("stone", ada.space())
    assert "hands are full" in w.validate(ada, act("take", slot="ground"))


def test_options_offer_shaping_placing_and_taking():
    w = parts_world()
    ada = w.people["ada"]
    ada.add("wood", 2)
    ada.add("stone_block", 1)
    keys = {o.key for o in legal_actions(w, "ada")}
    assert {"shape_log_wood", "place_stone_block_ground", "place_stone_block_edge_e"} <= keys
    assert "shape_block_stone" not in keys and "place_stone_block_top" not in keys
    assert sum(k.startswith("place_") for k in keys) <= 6
    do(w, "ada", "place", part="stone_block", slot="ground")
    assert "take_ground" in {o.key for o in legal_actions(w, "ada")}


def test_parts_checkpoint_and_snapshot():
    w = parts_world()
    w.people["ada"].add("stone_block", 1)
    do(w, "ada", "place", part="stone_block", slot="ground")
    snap = w.snapshot()["parts"]
    assert snap[0]["slot"] == "ground" and snap[0]["shape"] == "block"
    w2 = pickle.loads(pickle.dumps(w))
    assert w2.state_hash() == w.state_hash()


# ---------------------------------------------------------------- minds

def test_prompts_and_memories_mention_parts():
    w = parts_world()
    ada = w.people["ada"]
    ada.add("stone_block", 1)
    ev = do(w, "ada", "place", part="stone_block", slot="edge_e")
    e = next(x for x in ev if x["kind"] == "placed")
    assert describe_event(e, "bram", {"ada": "Ada"}).startswith("Ada placed a stone block in the edge e slot")
    mind = Mind(person_id="ada", backend=RuleBackend(1))
    obs = w.observe("ada")
    mind.perceive(obs)
    text = render(obs, mind)
    assert "Parts you can shape: block (from 2 stone; goes in ground/edge slots)" in text
    assert "Parts on this tile: stone block (edge e)" in text


def test_planner_shapes_places_and_takes():
    w = parts_world()
    ada = w.people["ada"]
    ada.add("stone", 2)
    client = Scripted(plan({"do": "shape", "shape": "block", "material": "stone"},
                           {"do": "place", "part": "stone block", "slot": "edge e", "where": "here"},
                           {"do": "take", "slot": "edge_e"}))
    mind = Mind(person_id="ada", backend=PlannerBackend(seed=1, client=client), traits=ada.traits)
    done = []
    for _ in range(3):
        ada.energy = 10
        done.append(decide(w, "ada", mind).type)
    assert done == ["shape", "place", "take"]
    assert ada.count("stone_block") == 1
    assert sum(v["rejected"] for v in w.stats["ada"].values()) == 0
    assert '"do": "place"' in plan_system(w.observe("ada"))          # S2: steps in the fixed part


def test_generated_parts_world_runs_with_every_kind_of_mind():
    spec = generate(seed=7, parts=True, fire=True)
    assert set(spec["parts"]["shapes"]) == set(SHAPES)
    for backend in ("rule", "random"):
        w = World(json.loads(json.dumps(spec)), seed=3)
        minds = build_minds(w, backend)
        for _ in range(80):
            step(w, minds)
        hashes = w.state_hash()
        w2 = World(json.loads(json.dumps(spec)), seed=3)
        m2 = build_minds(w2, backend)
        for _ in range(80):
            step(w2, m2)
        assert w2.state_hash() == hashes
