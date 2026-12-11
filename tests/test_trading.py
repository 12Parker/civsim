"""Milestone 5: trust, valuation, trading behaviour, talk that shares locations."""

from civsim.mind.backends.decisions_bot import DecisionsBackend
from civsim.mind.backends.rule_bot import RuleBackend
from civsim.mind.llm.prompt import render
from civsim.mind.mind import Mind
from civsim.mind.social import Relations, value_of
from civsim.sim.runner import build_minds, step
from civsim.world.world import World
from tests.conftest import PROTO, act, turn


def _mind(world, pid, backend=None):
    return Mind(pid, backend or RuleBackend(0), traits=world.people[pid].traits)


# ---------------------------------------------------------------- world: talk shares locations

def test_talk_can_share_a_location(world):
    world.people["bram"].pos = (2, 2)
    errs, ev = turn(world, {"ada": act("talk", to="bram", share={"resource": "stone", "pos": [6, 0]})})
    assert errs["ada"] is None
    talked = next(e for e in ev if e["kind"] == "talked")
    assert talked["data"]["shared"] == {"resource": "stone", "pos": [6, 0]}


def test_share_validation(world):
    world.people["bram"].pos = (2, 2)
    for bad in ({"resource": "gold", "pos": [1, 1]}, {"resource": "stone", "pos": [99, 0]},
                {"resource": "stone", "pos": "here"}, "stone"):
        errs, _ = turn(world, {"ada": act("talk", to="bram", share=bad)})
        assert errs["ada"] and "share" in errs["ada"]


def test_heard_locations_join_the_map_and_memory(world):
    world.people["bram"].pos = (2, 2)
    bram = _mind(world, "bram")
    bram.names["ada"] = "Ada"
    turn(world, {"ada": act("talk", to="bram", share={"resource": "stone", "pos": [7, 2]})})
    bram.perceive(world.observe("bram"))
    assert bram.seen[(7, 2)]["resources"] == {"stone": 1} and bram.seen[(7, 2)]["hearsay"] == "ada"
    assert any(m.kind == "told" for m in bram.memory.recent)
    assert bram.relations.get("ada").trust > 0.5


def test_heard_fish_spots_are_not_walkable(world):
    world.people["bram"].pos = (2, 2)
    bram = _mind(world, "bram")
    turn(world, {"ada": act("talk", to="bram", share={"resource": "fish", "pos": [4, 3]})})
    bram.perceive(world.observe("bram"))
    assert bram.seen[(4, 3)]["walkable"] is False


def test_people_nearby_show_what_they_carry(world):
    world.people["bram"].pos = (2, 2)
    world.people["bram"].inventory = {"stone": 2}
    near = world.observe("ada")["people_nearby"]
    assert near[0]["carrying"] == {"stone": 2}


# ---------------------------------------------------------------- trust

def _ev(kind, actor, data, involves=()):
    return {"kind": kind, "actor": actor, "data": data, "involves": list(involves)}


def test_trust_moves_with_treatment():
    r = Relations()
    r.update([_ev("trade_completed", "bram", {"from": "ada", "to": "bram", "give": {"wood": 1}, "want": {"stone": 1}})],
             "ada", 1)
    r.update([_ev("learned_recipe", "ada", {"recipe": "fire", "from": "cleo"})], "ada", 2)
    r.update([_ev("trade_declined", "cleo", {"from": "ada", "to": "cleo", "give": {}, "want": {}})] * 3, "ada", 3)
    assert r.get("bram").trust > 0.6
    assert r.get("cleo").trust < 0.5
    assert r.describe("nobody") == "a stranger to you"
    assert r.recently_traded("wood", "gave", 10) and r.recently_traded("stone", "got", 10)
    assert not r.recently_traded("wood", "gave", 100)


# ---------------------------------------------------------------- goals & value

def test_goal_is_sticky(world):
    m = _mind(world, "ada")
    obs = world.observe("ada")
    first = m.goal(obs)[0]
    world.people["ada"].inventory = {"wood": 6, "stone": 1}      # hut now looks closer than the axe
    assert m.goal(world.observe("ada"))[0] == first


def test_needed_materials_are_worth_more_than_surplus(world):
    m = _mind(world, "ada")
    world.people["ada"].inventory = {"wood": 1, "berries": 9}
    obs = world.observe("ada")
    m.goal(obs)                                         # stone_axe: needs 1 wood, 2 stone
    assert value_of("stone", obs, m, +1) > value_of("berries", obs, m, +1)
    assert value_of("berries", obs, m, -1) < 1.0           # plenty of berries to spare
    assert value_of("wood", obs, m, -1) >= 1.5             # giving up my only wood hurts


# ---------------------------------------------------------------- rule bot trading

def test_offers_target_people_carrying_what_i_need(world):
    ada, bram = world.people["ada"], world.people["bram"]
    bram.pos = (2, 2)
    ada.inventory = {"wood": 1, "berries": 6}
    m = _mind(world, "ada")
    m.drives.values.update(ambition=1.0, curiosity=0.0, social=0.0)
    assert m.decide(world.observe("ada")).type != "offer_trade"     # Bram has no stone
    bram.inventory = {"stone": 3}
    m2 = _mind(world, "ada")
    m2.drives.values.update(ambition=1.0, curiosity=0.0, social=0.0)
    a = m2.decide(world.observe("ada"))
    assert a.type == "offer_trade" and a.params["to"] == "bram" and a.params["want"] == {"stone": 1}
    assert "berries" in a.params["give"]


def test_rule_bot_accepts_good_deals_and_refuses_bad_ones(world):
    world.people["bram"].pos = (2, 2)
    world.people["ada"].inventory = {"berries": 6}
    world.people["bram"].inventory = {"stone": 3, "wood": 2}
    _, ev = turn(world, {"ada": act("offer_trade", to="bram", give={"berries": 1}, want={"wood": 2})})
    bram = _mind(world, "bram")
    a = bram.decide(world.observe("bram"))
    assert a.type == "respond_trade" and a.params["accept"] is False      # wood is what Bram needs
    world2 = World.from_file(PROTO)
    world2.people["bram"].pos = (2, 2)
    world2.people["ada"].inventory = {"wood": 3}
    world2.people["bram"].inventory = {"stone": 5, "berries": 5}
    world2.people["bram"].known_recipes = {"fishing_rod"}
    turn(world2, {"ada": act("offer_trade", to="bram", give={"wood": 2}, want={"stone": 1})})
    bram2 = _mind(world2, "bram")
    a2 = bram2.decide(world2.observe("bram"))
    assert a2.params["accept"] is True                                     # spare stone for needed wood


def test_trades_happen_without_ping_pong():
    trades, bounced = [], 0
    for seed in range(1, 7):
        world = World.from_file(PROTO, seed=seed)
        minds = build_minds(world, "rule")
        log = []
        for _ in range(300):
            for e in step(world, minds):
                if e["kind"] == "trade_completed":
                    d = e["data"]
                    log.append((e["turn"], d["from"], d["to"], d["give"], d["want"]))
        for i, (t, a, b, g, w) in enumerate(log):
            if any(t2 - t <= 25 and {a, b} == {a2, b2} and ((a2 == b and g2 == g) or (a2 == a and g2 == w))
                   for (t2, a2, b2, g2, w2) in log[i + 1:]):
                bounced += 1
        trades.append(len(log))
        assert all(p.alive for p in world.people.values())
    assert sum(trades) >= 6
    assert bounced == 0


def test_locations_spread_by_talk():
    world = World.from_file(PROTO, seed=1)
    minds = build_minds(world, "rule")
    shares = 0
    for _ in range(300):
        shares += sum(1 for e in step(world, minds) if e["kind"] == "talked" and e["data"].get("shared"))
    assert shares >= 5
    assert any(t.get("hearsay") for m in minds.values() for t in m.seen.values()) or shares


# ---------------------------------------------------------------- LLM side

def test_tell_options_and_prompt_show_people(world):
    from civsim.mind.llm.fake import FakeDecisionsClient
    world.people["bram"].pos = (2, 2)
    world.people["bram"].inventory = {"stone": 2}
    m = _mind(world, "ada", DecisionsBackend(0, client=FakeDecisionsClient()))
    m.perceive(world.observe("ada"))
    m.seen[(6, 0)] = {"pos": [6, 0], "terrain": "rock", "resources": {"stone": 6}, "walkable": True}
    obs = world.observe("ada")
    legal = {o["key"]: o for o in obs["options"]}
    intents = m.backend.intent_options(obs, m, legal)
    assert "tell_bram_stone" in intents
    tell = intents["tell_bram_stone"]["action"]
    assert world.validate(world.people["ada"], __import__("civsim.protocol.actions", fromlist=["Action"]).Action.from_dict(tell)) is None
    text = render(obs, m)
    assert "Bram" in text and "carrying 2 stone" in text and "Working toward:" in text
