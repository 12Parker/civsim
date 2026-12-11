"""Hands full at the food: seen live in runs/live-pair-2, where Lelu starved holding 10 fiber and 8 wood while
her habit kept trying to gather berries into a full pack."""
from civsim.mind.backends.rule_bot import RuleBackend
from civsim.mind.llm.plan_prompt import build_plan_prompt
from civsim.mind.mind import Mind
from civsim.world.world import World
from tests.conftest import PROTO


def full_and_hungry_on_berries():
    w = World.from_file(PROTO, seed=1)
    ada = w.people["ada"]
    ada.pos = next(p for p, t in w.tiles.items() if t.resources.get("berries", 0) > 0 and w.walkable(p))
    ada.inventory.clear()
    raw = [r for r in sorted(w.resource_types) if not w.resource_types[r].food]
    ada.add(raw[0], ada.capacity - 2)
    ada.add(raw[1], 2)
    ada.satiety = 2
    return w, ada, raw[0]


def test_a_hungry_rule_bot_with_full_hands_puts_something_down_and_then_eats():
    w, ada, pile = full_and_hungry_on_berries()
    mind = Mind(person_id="ada", backend=RuleBackend(seed=1))
    obs = w.observe("ada")
    mind.perceive(obs)
    a = mind.decide(obs)
    assert a.type == "drop" and set(a.params["items"]) == {pile}      # the biggest pile, not food
    assert w.submit("ada", a) is None
    w.resolve_turn()
    for _ in range(4):
        obs = w.observe("ada")
        mind.perceive(obs)
        a = mind.decide(obs)
        assert w.submit("ada", a) is None, a
        w.resolve_turn()
    assert ada.count("berries") > 0 or ada.satiety > 2


def test_the_plan_prompt_says_when_hands_are_full():
    w, ada, _ = full_and_hungry_on_berries()
    mind = Mind(person_id="ada", backend=None)
    obs = w.observe("ada")
    mind.perceive(obs)
    assert "Your hands are full" in build_plan_prompt(obs, mind)
    ada.inventory.clear()
    obs = w.observe("ada")
    assert "Your hands are full" not in build_plan_prompt(obs, mind)
