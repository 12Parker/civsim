"""M31: stations and processing chains."""

from civsim.mind.backends.rule_bot import RuleBackend
from civsim.mind.llm.prompt import render
from civsim.mind.mind import Mind
from civsim.protocol.legal import legal_actions
from civsim.world import stations
from civsim.world.gen import CHAINS, generate
from civsim.world.world import World
from tests.conftest import act, turn


def chain_world(seed=1) -> World:
    w = World(generate(seed=7, fire=True, build=True), seed)
    p = w.people["p0"]
    p.capacity = 500
    p.pos = next(q for q in sorted(w.tiles, key=lambda q: w.distance(q, p.pos))
                 if w.tiles[q].terrain == "grass" and not w.tiles[q].building_id
                 and all(w.walkable(n) and not w.tiles[n].building_id for n in w.neighbors(q))
                 and not any(b.type == "fire" and w.distance(b.pos, q) <= 2 for b in w.buildings.values()))
    p.known_recipes |= set(CHAINS)
    for m, n in {"wood": 60, "clay": 30, "stone": 30, "hide": 4, "fiber": 12, "copper_ore": 6}.items():
        p.add(m, n)
    return w


def do(w, type_, pid="p0", **params):
    p = w.people[pid]
    p.energy, p.satiety = 10, w.body.max_satiety
    errs, ev = turn(w, {pid: act(type_, **params)})
    return errs[pid], ev


def test_chain_recipes_and_refined_materials_are_data():
    spec = generate(seed=7, fire=True, build=True)
    for name, cfg in CHAINS.items():
        r = spec["recipes"][name]
        assert r["station"] == cfg["station"] and r["makes"] == cfg["makes"] and "discover" in r
    assert spec["materials"]["bricks"]["flammability"] == 0 and spec["parts"]["support"]["planks"]["side"] < 0.2
    assert spec["parts"]["shapes"]["wall"]["from"]["bricks"] == 4 and "leather" in spec["parts"]["shapes"]["bed"]["from"]
    assert {"workbench", "kiln", "rack", "smelter", "loom"} <= set(spec["parts"]["shapes"])
    assert "planks" not in generate(seed=7, fire=True)["recipes"]             # only with the build grid


def test_a_recipe_needs_its_station_nearby():
    w = chain_world()
    err, _ = do(w, "craft", item="planks")
    assert "planks needs a workbench within 2 tiles" in err
    do(w, "shape", shape="workbench", material="wood")
    err, _ = do(w, "place", part="wood_workbench", slot="centre", level=0)
    assert err is None and stations.near(w, w.people["p0"].pos, "workbench")
    before = w.people["p0"].count("planks")
    err, ev = do(w, "craft", item="planks")
    assert err is None and w.people["p0"].count("planks") == before + 3
    assert next(e for e in ev if e["kind"] == "crafted")["data"]["made"] == 3


def test_charcoal_at_a_fire_or_a_hearth_then_bricks_and_copper():
    w = chain_world()
    err, _ = do(w, "craft", item="charcoal")
    assert "needs a fire" in err
    do(w, "shape", shape="hearth", material="stone")
    do(w, "place", part="stone_hearth", slot="centre", level=0, where="e")
    for _ in range(3):
        assert do(w, "craft", item="charcoal")[0] is None
    assert w.people["p0"].count("charcoal") == 6
    do(w, "shape", shape="kiln", material="clay")
    do(w, "place", part="clay_kiln", slot="centre", level=0)
    assert do(w, "craft", item="bricks")[0] is None and w.people["p0"].count("bricks") == 3
    do(w, "shape", shape="smelter", material="stone")
    do(w, "place", part="stone_smelter", slot="centre", level=0, where="w")
    assert do(w, "craft", item="copper")[0] is None and w.people["p0"].count("copper") == 1


def test_refined_materials_make_better_pieces():
    w = chain_world()
    p = w.people["p0"]
    p.add("bricks", 8)
    p.add("planks", 20)
    do(w, "shape", shape="wall", material="bricks")
    do(w, "place", part="bricks_wall", slot="wall_e", level=0)
    assert w.materials["bricks"].flammability == 0
    do(w, "shape", shape="wall", material="planks")
    do(w, "place", part="planks_wall", slot="wall_w", level=0)
    do(w, "shape", shape="floor", material="planks")
    assert do(w, "place", part="planks_floor", slot="floor", level=1)[0] is None
    floor = next(v for k, v in w.placed.items() if k[1] == "floor@1")
    assert floor.support == 0.92                                   # planks lose 0.08 going up (wood: 0.1)


def test_a_burning_station_does_not_count():
    w = chain_world()
    do(w, "shape", shape="workbench", material="wood")
    do(w, "place", part="wood_workbench", slot="centre", level=0)
    next(iter(w.placed.values())).burning = True
    assert not stations.near(w, w.people["p0"].pos, "workbench")


def test_chains_are_discovered_by_doing():
    w = chain_world()
    p = w.people["p0"]
    p.known_recipes -= {"planks"}
    w.experience["p0"]["gathered:wood"] = 19
    w.tiles[p.pos].resources["wood"] = 5
    do(w, "gather", resource="wood")
    assert "planks" in p.known_recipes


def test_minds_see_stations_and_rule_bots_set_one_up():
    w = chain_world()
    opts = {o.key: o for o in legal_actions(w, "p0")}
    assert "craft_planks" not in opts                              # no workbench yet
    obs = w.observe("p0")
    mind = Mind(person_id="p0", backend=RuleBackend(1))
    mind.perceive(obs)
    assert "made at a workbench within 2 tiles; makes 3" in render(obs, mind)
    rb = RuleBackend(1)
    step = rb._station_step(obs, mind, "workbench")
    assert step.type == "shape" and step.params["shape"] == "workbench"
    do(w, "shape", shape="workbench", material="wood")
    step = rb._station_step(w.observe("p0"), mind, "workbench")
    assert step.type == "place" and step.params["slot"] == "centre"
    do(w, "place", **step.params)
    assert rb._station_step(w.observe("p0"), mind, "workbench") is None
    assert "craft_planks" in {o.key for o in legal_actions(w, "p0")}
