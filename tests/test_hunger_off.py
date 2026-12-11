"""K0 of docs/creation-plan.md: hunger paused, so people have time to make things."""
import json

from civsim.protocol.actions import Action
from civsim.world.gen import generate
from civsim.world.world import World
from tests.conftest import PROTO


def test_with_hunger_off_nobody_gets_hungry_or_starves_and_eating_still_works():
    spec = json.loads(json.dumps(generate(seed=3, width=48, height=36, founders=4, hunger=False)))
    assert spec["body"]["hunger"] is False
    w = World(spec, seed=1)
    p = w.people[sorted(w.people)[0]]
    p.health = 2
    for _ in range(200):
        w.resolve_turn()
    assert all(w.people[q].alive for q in w.people) and p.satiety >= w.body.heal_min_satiety and p.health == w.body.max_health
    p.add("berries", 1)
    assert w.validate(p, Action("eat", {"item": "berries"})) in (None, "you are full")


def test_god_mode_pauses_and_restores_hunger_and_old_worlds_keep_it():
    w = World.from_file(PROTO, seed=1)
    assert w.body.hunger
    assert w.intervene({"do": "hunger", "on": True})[0]                    # already on
    err, event = w.intervene({"do": "hunger", "on": False})
    assert err is None and not w.body.hunger and event["kind"] == "god_hunger"
    before = {pid: p.satiety for pid, p in w.people.items()}
    for _ in range(30):
        w.resolve_turn()
    assert all(w.people[pid].satiety >= min(before[pid], w.body.heal_min_satiety) for pid in before)
    w.intervene({"do": "hunger", "on": True})
    for _ in range(30):
        w.resolve_turn()
    assert any(p.satiety < 10 for p in w.people.values())
