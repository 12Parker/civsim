"""Milestone 2: hunger, eating, healing, starvation."""
from tests.conftest import act, kinds, turn


def test_satiety_drops_every_hunger_interval(world):
    for _ in range(3):
        turn(world, {})
    assert all(p.satiety == 9 for p in world.people.values())


def test_eat(world):
    ada = world.people["ada"]
    ada.satiety = 5
    ada.add("berries", 2)
    errs, ev = turn(world, {"ada": act("eat", item="berries")})
    assert errs["ada"] is None
    assert ada.satiety == 7 and ada.count("berries") == 1
    assert "ate" in kinds(ev, "ada")


def test_eat_rejections(world):
    ada = world.people["ada"]
    ada.add("wood", 1)
    ada.add("berries", 1)
    errs, _ = turn(world, {"ada": act("eat", item="wood")})
    assert "not food" in errs["ada"]
    errs, _ = turn(world, {"ada": act("eat", item="fish")})
    assert "no fish" in errs["ada"]
    ada.satiety = world.body.max_satiety
    errs, _ = turn(world, {"ada": act("eat", item="berries")})
    assert errs["ada"] == "you are full"


def test_eating_caps_at_max(world):
    ada = world.people["ada"]
    ada.satiety = 9
    ada.add("fish", 1)
    turn(world, {"ada": act("eat", item="fish")})
    assert ada.satiety == world.body.max_satiety


def test_starvation_kills_and_world_continues(world):
    ada = world.people["ada"]
    ada.satiety, ada.health = 0, 1
    _, ev = turn(world, {})
    assert not ada.alive
    assert "died" in kinds(ev, "ada")
    assert "ada" not in world.living_ids()
    assert all(p["id"] != "ada" for p in world.observe("bram")["people_nearby"])
    turn(world, {"bram": act("rest")})   # world keeps running


def test_dead_people_cannot_act_or_be_talked_to(world):
    import pytest
    world.people["ada"].alive = False
    with pytest.raises(ValueError):
        world.submit("ada", act("rest"))
    world.people["bram"].pos = (2, 2)
    errs, _ = turn(world, {"bram": act("talk", to="ada")})
    assert "gone" in errs["bram"]


def test_healing_when_fed(world):
    ada = world.people["ada"]
    ada.health, ada.satiety = 3, 10
    for _ in range(5):
        turn(world, {})
    assert ada.health == 4


def test_no_healing_when_underfed(world):
    ada = world.people["ada"]
    ada.health, ada.satiety = 3, 4
    for _ in range(5):
        turn(world, {})
    assert ada.health == 3


def test_offers_fail_when_party_dies(world):
    world.people["bram"].pos = (2, 2)
    world.people["ada"].add("wood", 1)
    _, ev = turn(world, {"ada": act("offer_trade", to="bram", give={"wood": 1}, want={"berries": 1})})
    oid = ev[0]["data"]["id"]
    world.people["ada"].satiety, world.people["ada"].health = 0, 1
    turn(world, {})
    assert world.offers[oid].status == "failed"


def test_observation_includes_body(world):
    me = world.observe("ada")["self"]
    assert (me["satiety"], me["max_satiety"], me["health"], me["max_health"]) == (10, 10, 5, 5)
    assert world.observe("ada")["catalog"]["food"] == {"berries": 2, "fish": 4}
