import pytest

from civsim.body.person import INVENTORY_CAP, MAX_ENERGY
from civsim.protocol.actions import Action
from tests.conftest import act, kinds, turn


# ---------------------------------------------------------------- loading

def test_prototype_loads(world):
    assert (world.width, world.height) == (8, 8)
    assert sorted(world.people) == ["ada", "bram", "cleo"]
    assert not world.walkable((4, 3))          # pond
    assert world.tiles[(6, 0)].resources == {"stone": 6}
    for p in world.people.values():
        assert world.walkable(p.pos)


# ---------------------------------------------------------------- move

def test_move_valid(world):
    errs, ev = turn(world, {"ada": act("move", dir="n")})
    assert errs["ada"] is None
    assert world.people["ada"].pos == (2, 0)
    assert world.people["ada"].energy == MAX_ENERGY - 1
    assert "moved" in kinds(ev, "ada")


@pytest.mark.parametrize("pid,pos,d,msg", [
    ("bram", (3, 4), "e", "water"),
    ("ada", (0, 0), "w", "edge"),
    ("ada", (2, 1), "up", "dir must be"),
])
def test_move_invalid(world, pid, pos, d, msg):
    world.people[pid].pos = pos
    errs, ev = turn(world, {pid: act("move", dir=d)})
    assert msg in errs[pid]
    assert world.people[pid].pos == pos
    assert world.people[pid].energy == MAX_ENERGY   # rejected actions cost nothing


def test_unknown_action_and_garbage_params(world):
    errs, _ = turn(world, {"ada": act("fly"), "bram": Action("gather", {"resource": ["wood"]})})
    assert "unknown action" in errs["ada"]
    assert "unknown resource" in errs["bram"]


def test_double_submit_raises(world):
    world.submit("ada", act("wait"))
    with pytest.raises(ValueError):
        world.submit("ada", act("rest"))


# ---------------------------------------------------------------- gather

def test_gather_berries(world):
    turn(world, {"ada": act("gather", resource="berries")})
    assert world.people["ada"].inventory == {"berries": 1}
    assert world.tiles[(2, 1)].resources["berries"] == 1


def test_stone_axe_doubles_wood(world):
    ada = world.people["ada"]
    ada.pos = (1, 1)
    turn(world, {"ada": act("gather", resource="wood")})
    assert ada.count("wood") == 1
    ada.add("stone_axe")
    turn(world, {"ada": act("gather", resource="wood")})
    assert ada.count("wood") == 3


def test_fish_needs_rod_and_adjacent_water(world):
    bram = world.people["bram"]
    errs, _ = turn(world, {"bram": act("gather", resource="fish")})
    assert "fishing_rod" in errs["bram"]
    bram.add("fishing_rod")
    errs, _ = turn(world, {"bram": act("gather", resource="fish")})
    assert errs["bram"] is None and bram.count("fish") == 1
    bram.pos = (6, 6)   # no water nearby
    errs, _ = turn(world, {"bram": act("gather", resource="fish")})
    assert "no fish next to you" in errs["bram"]


def test_contested_gather_splits_by_id(world):
    world.people["cleo"].pos = (2, 1)
    world.tiles[(2, 1)].resources["berries"] = 1
    _, ev = turn(world, {"ada": act("gather", resource="berries"),
                         "cleo": act("gather", resource="berries")})
    assert world.people["ada"].count("berries") == 1
    assert world.people["cleo"].count("berries") == 0
    assert "gather_failed" in kinds(ev, "cleo")
    assert world.tiles[(2, 1)].resources["berries"] == 0


def test_gather_respects_inventory_cap(world):
    ada = world.people["ada"]
    ada.add("stone", INVENTORY_CAP)
    errs, _ = turn(world, {"ada": act("gather", resource="berries")})
    assert errs["ada"] == "inventory full"


# ---------------------------------------------------------------- craft

def test_craft(world):
    ada = world.people["ada"]
    errs, _ = turn(world, {"ada": act("craft", item="stone_axe")})
    assert "missing materials" in errs["ada"]
    ada.add("wood", 1)
    ada.add("stone", 3)
    errs, ev = turn(world, {"ada": act("craft", item="stone_axe")})
    assert errs["ada"] is None
    assert ada.inventory == {"stone": 1, "stone_axe": 1}
    assert "crafted" in kinds(ev, "ada")


def test_craft_unknown_recipe_and_wrong_kind(world):
    errs, _ = turn(world, {"bram": act("craft", item="stone_axe"), "ada": act("craft", item="hut")})
    assert "don't know" in errs["bram"]
    assert "is a building" in errs["ada"]


# ---------------------------------------------------------------- build

def test_build_fire_on_grass(world):
    cleo = world.people["cleo"]
    cleo.add("wood", 3)
    cleo.add("stone", 1)
    errs, ev = turn(world, {"cleo": act("build", type="fire")})
    assert errs["cleo"] is None
    assert cleo.inventory == {}
    assert cleo.energy == MAX_ENERGY - 2
    bid = world.tiles[(6, 5)].building_id
    assert world.buildings[bid].type == "fire"


def test_build_rejected_on_forest(world):
    ada = world.people["ada"]
    ada.pos = (0, 0)
    ada.add("wood", 6)
    ada.add("stone", 2)
    errs, _ = turn(world, {"ada": act("build", type="hut")})
    assert "cannot build on forest" in errs["ada"]


def test_two_builders_same_tile_first_by_id_wins(world):
    ada, cleo = world.people["ada"], world.people["cleo"]
    ada.pos = cleo.pos
    for p in (ada, cleo):
        p.add("wood", 6)
        p.add("stone", 2)
    _, ev = turn(world, {"ada": act("build", type="hut"), "cleo": act("build", type="hut")})
    assert "built" in kinds(ev, "ada")
    assert "action_rejected" in kinds(ev, "cleo")
    assert cleo.count("wood") == 6    # nothing spent


def test_build_requires_known_dependency(world):
    cleo = world.people["cleo"]
    cleo.known_recipes = {"farm"}       # knows farm but not hut
    cleo.add("wood", 2)
    cleo.add("berries", 3)
    errs, _ = turn(world, {"cleo": act("build", type="farm")})
    assert "needs knowledge" in errs["cleo"]


# ---------------------------------------------------------------- trade

def _neighbours(world):
    world.people["bram"].pos = (2, 2)    # 1 tile from Ada
    world.people["ada"].add("wood", 2)
    world.people["bram"].add("berries", 1)


def test_trade_offer_and_accept(world):
    _neighbours(world)
    _, ev = turn(world, {"ada": act("offer_trade", to="bram", give={"wood": 1}, want={"berries": 1})})
    oid = next(e for e in ev if e["kind"] == "offer_made")["data"]["id"]
    assert [o["id"] for o in world.observe("bram")["offers_to_me"]] == [oid]
    _, ev = turn(world, {"bram": act("respond_trade", offer_id=oid, accept=True)})
    assert "trade_completed" in kinds(ev, "bram")
    assert world.people["ada"].inventory == {"berries": 1, "wood": 1}
    assert world.people["bram"].inventory == {"wood": 1}


def test_trade_fails_if_giver_no_longer_has_goods(world):
    _neighbours(world)
    _, ev = turn(world, {"ada": act("offer_trade", to="bram", give={"wood": 2}, want={"berries": 1})})
    oid = ev[0]["data"]["id"]
    world.people["ada"].remove("wood", 2)
    errs, _ = turn(world, {"bram": act("respond_trade", offer_id=oid, accept=True)})
    assert "no longer has" in errs["bram"]


def test_trade_validation(world):
    _neighbours(world)
    errs, _ = turn(world, {
        "ada": act("offer_trade", to="bram", give={"wood": 5}, want={"berries": 1}),
        "bram": act("offer_trade", to="cleo", give={"berries": 1}, want={"wood": 1}),
        "cleo": act("offer_trade", to="cleo", give={"x": 1}, want={"y": 1}),
    })
    assert "don't have" in errs["ada"]
    assert "too far" in errs["bram"]
    assert "yourself" in errs["cleo"]
    errs, _ = turn(world, {"ada": act("offer_trade", to="bram", give={"wood": -1}, want={"berries": 1})})
    assert "positive count" in errs["ada"]


def test_offer_expires_after_lifetime(world):
    _neighbours(world)
    _, ev = turn(world, {"ada": act("offer_trade", to="bram", give={"wood": 1}, want={"berries": 1})})
    oid = ev[0]["data"]["id"]
    for _ in range(2):
        turn(world, {})
    assert world.offers[oid].status == "pending"
    _, ev = turn(world, {})
    assert world.offers[oid].status == "expired"
    assert "offer_expired" in kinds(ev)


def test_decline(world):
    _neighbours(world)
    _, ev = turn(world, {"ada": act("offer_trade", to="bram", give={"wood": 1}, want={"berries": 1})})
    oid = ev[0]["data"]["id"]
    _, ev = turn(world, {"bram": act("respond_trade", offer_id=oid, accept=False)})
    assert world.offers[oid].status == "declined"
    assert world.people["ada"].count("wood") == 2


# ---------------------------------------------------------------- talk

def test_talk_teaches_recipe(world):
    world.people["bram"].pos = (2, 2)
    _, ev = turn(world, {"ada": act("talk", to="bram", topic="stone_axe", message="try this")})
    assert "stone_axe" in world.people["bram"].known_recipes
    assert "learned_recipe" in kinds(ev, "bram")
    # Bram sees it in his next observation
    assert any(e["kind"] == "learned_recipe" for e in world.observe("bram")["last_events"])


def test_talk_out_of_range(world):
    errs, _ = turn(world, {"ada": act("talk", to="bram", topic="stone_axe")})
    assert "too far" in errs["ada"]
    assert "stone_axe" not in world.people["bram"].known_recipes


# ---------------------------------------------------------------- energy

def test_tired_people_must_rest(world):
    ada = world.people["ada"]
    ada.energy = 0
    errs, _ = turn(world, {"ada": act("gather", resource="berries")})
    assert "too tired" in errs["ada"]
    turn(world, {"ada": act("rest")})
    assert ada.energy == 3


# ---------------------------------------------------------------- regen

def test_berries_regrow(world):
    turn(world, {"ada": act("gather", resource="berries")})
    assert world.tiles[(2, 1)].resources["berries"] == 1
    for _ in range(4):
        turn(world, {})
    assert world.tiles[(2, 1)].resources["berries"] == 2   # regen_every 5
