"""Milestone 6: building effects and recipe discovery."""
from collections import Counter

import pytest

from civsim.mind.backends.rule_bot import RuleBackend
from civsim.mind.mind import Mind
from civsim.protocol.legal import legal_actions
from civsim.sim.runner import build_minds, step
from civsim.world.recipes import load_recipes
from civsim.world.world import World
from tests.conftest import PROTO, act, kinds, turn


def _build(world, pid, btype, pos=None):
    p = world.people[pid]
    if pos:
        p.pos = pos
    p.known_recipes.add(btype)
    for k, v in world.recipes[btype].cost.items():
        p.add(k, v)
    errs, ev = turn(world, {pid: act("build", type=btype)})
    assert errs[pid] is None, errs[pid]
    return world.buildings[world.tiles[p.pos].building_id]


# ---------------------------------------------------------------- discovery

def test_discovery_after_experience(world):
    ada = world.people["ada"]
    assert "basket" not in ada.known_recipes
    world.experience["ada"]["gathered:berries"] = 9
    _, ev = turn(world, {"ada": act("gather", resource="berries")})       # the 10th
    assert "basket" in ada.known_recipes
    assert "discovered" in kinds(ev, "ada")


def test_discovery_respects_prerequisites(world):
    cleo = world.people["cleo"]
    cleo.known_recipes = {"fire"}                                          # doesn't know hut
    world.experience["cleo"].update({"gathered:berries": 50, "built": 3})
    turn(world, {})
    assert "farm" not in cleo.known_recipes
    cleo.known_recipes.add("hut")
    turn(world, {})
    assert "farm" in cleo.known_recipes


def test_trades_count_for_both_parties(world):
    world.people["bram"].pos = (2, 2)
    world.people["ada"].add("wood", 2)
    world.people["bram"].add("berries", 2)
    for _ in range(2):
        _, ev = turn(world, {"ada": act("offer_trade", to="bram", give={"wood": 1}, want={"berries": 1})})
        oid = next(e for e in ev if e["kind"] == "offer_made")["data"]["id"]
        turn(world, {"bram": act("respond_trade", offer_id=oid, accept=True)})
    assert world.experience["ada"]["trade_completed"] == 2 == world.experience["bram"]["trade_completed"]
    assert "market" in world.people["ada"].known_recipes and "market" in world.people["bram"].known_recipes


def test_discoveries_are_memorable(world):
    m = Mind("ada", RuleBackend(0), traits=[])
    world.experience["ada"]["gathered:berries"] = 9
    turn(world, {"ada": act("gather", resource="berries")})
    m.perceive(world.observe("ada"))
    assert any(x.text == "I figured out how to make a basket." for x in m.memory.recent)


def test_recipe_loader_checks_discovery_deps():
    with pytest.raises(ValueError):
        load_recipes({"x": {"kind": "item", "cost": {"wood": 1}, "discover": {"requires_known": ["nope"]}}})


# ---------------------------------------------------------------- effects

def test_basket_doubles_berries(world):
    ada = world.people["ada"]
    ada.add("basket")
    turn(world, {"ada": act("gather", resource="berries")})
    assert ada.count("berries") == 2


def test_hut_shelter_boosts_rest_nearby_only(world):
    _build(world, "cleo", "hut")                       # at (6, 5)
    bram = world.people["bram"]
    bram.pos, bram.energy = (6, 4), 2                  # next to the hut
    turn(world, {"bram": act("rest")})
    assert bram.energy == 8
    bram.pos, bram.energy = (4, 6), 2                  # out of range
    turn(world, {"bram": act("rest")})
    assert bram.energy == 5


def test_fire_cooks_food(world):
    _build(world, "cleo", "fire")
    cleo = world.people["cleo"]
    cleo.satiety = 2
    cleo.add("fish", 1)
    _, ev = turn(world, {"cleo": act("eat", item="fish")})
    assert cleo.satiety == 2 + 4 + 2
    assert next(e for e in ev if e["kind"] == "ate")["data"]["cooked"] is True


def test_farm_makes_a_berry_patch(world):
    _build(world, "cleo", "farm")
    tile = world.tiles[(6, 5)]
    assert tile.max_resources["berries"] == 6 and tile.regen_every["berries"] == 2
    for _ in range(12):
        turn(world, {})
    assert tile.resources["berries"] == 6


def test_storehouse_adds_capacity(world):
    _build(world, "ada", "storehouse", pos=(3, 1))
    ada = world.people["ada"]
    assert ada.capacity == 30
    assert world.observe("ada")["self"]["inventory_cap"] == 30
    ada.inventory = {"stone": 25}
    errs, _ = turn(world, {"ada": act("gather", resource="berries")})
    assert errs["ada"] is None


def test_market_extends_trade_reach(world):
    ada, cleo = world.people["ada"], world.people["cleo"]
    ada.add("wood", 1)
    cleo.pos = (6, 5)
    ada.pos = (3, 4)                                     # 3 tiles away: too far normally
    errs, _ = turn(world, {"ada": act("offer_trade", to="cleo", give={"wood": 1}, want={"berries": 1})})
    assert "too far" in errs["ada"]
    _build(world, "bram", "market", pos=(3, 5))          # next to Ada
    ada.add("wood", 1)
    errs, _ = turn(world, {"ada": act("offer_trade", to="cleo", give={"wood": 1}, want={"berries": 1})})
    assert errs["ada"] is None
    cleo.add("berries", 1)
    ada.add("fish", 3)                                   # something Ada can spare
    assert any(o.key.startswith("offer_cleo") for o in legal_actions(world, "ada"))


def test_options_describe_effects(world):
    _build(world, "cleo", "fire")
    cleo = world.people["cleo"]
    cleo.add("fish", 1)
    cleo.satiety = 5
    descs = {o.key: o.description for o in legal_actions(world, "cleo")}
    assert descs["eat_fish"].startswith("Cook and eat one fish by the fire (+6")


# ---------------------------------------------------------------- rule bot uses buildings

def test_tired_rule_bot_walks_to_a_hut(world):
    _build(world, "cleo", "hut")                       # (6, 5)
    bram = world.people["bram"]
    bram.pos, bram.energy = (4, 5), 4                  # hut is 2 tiles east, in sight
    m = Mind("bram", RuleBackend(0), traits=[])
    m.perceive(world.observe("bram"))
    m.drives.values.update(rest=0.9, curiosity=0, social=0, ambition=0)
    a = RuleBackend(0)._rest(world.observe("bram"), m)
    assert a.type == "move" and a.params["dir"] == "e"


def test_hungry_rule_bot_cooks_at_a_nearby_fire(world):
    _build(world, "cleo", "fire")                      # (6, 5)
    bram = world.people["bram"]
    bram.pos, bram.satiety = (4, 5), 5
    bram.add("berries", 2)
    m = Mind("bram", RuleBackend(0), traits=[])
    m.perceive(world.observe("bram"))
    a = RuleBackend(0)._hunger(world.observe("bram"), m)
    assert a.type == "move" and a.params["dir"] == "e"


# ---------------------------------------------------------------- whole runs

def test_the_unlock_graph_unfolds():
    discovered, built = Counter(), Counter()
    for seed in range(1, 5):
        world = World.from_file(PROTO, seed=seed)
        minds = build_minds(world, "rule")
        for _ in range(300):
            for e in step(world, minds):
                if e["kind"] == "discovered":
                    discovered[e["data"]["recipe"]] += 1
                if e["kind"] == "built":
                    built[e["data"]["type"]] += 1
        assert all(p.alive for p in world.people.values())
    assert set(discovered) == {"basket", "farm", "storehouse", "market"}
    assert {"farm", "storehouse", "market"} <= set(built)
