"""M26: god mode, interventions checked like actions, applied between turns, noticed by people."""
import json
import urllib.error

import pytest

from civsim.mind.experience import encode_event
from civsim.mind.llm.prompt import describe_event
from civsim.world.world import World
from tests.conftest import PROTO, generated, turn
from tests.test_fire import fire_world
from tests.test_live import _post, served  # noqa: F401  (fixture)

KINDLING = generated("kindling", fire=True)


def test_bad_commands_are_refused_with_reasons():
    w = World.from_file(PROTO, seed=1)
    assert "do must be" in w.intervene({"do": "smite"})[0]
    assert "no weather" in w.intervene({"do": "rain"})[0]
    assert "pos must be" in w.intervene({"do": "food", "pos": "here"})[0]
    assert "outside" in w.intervene({"do": "food", "pos": [99, 99]})[0]
    water = next(p for p, t in w.tiles.items() if not w.walkable(p))
    assert "nothing grows" in w.intervene({"do": "food", "pos": list(water)})[0]
    assert "amount" in w.intervene({"do": "food", "pos": [2, 1], "amount": 50})[0]
    assert "no living person" in w.intervene({"do": "bless", "person": "zed"})[0]
    assert "can't stand" in w.intervene({"do": "move", "person": "ada", "pos": list(water)})[0]
    assert "no fire" in w.intervene({"do": "ignite", "pos": [2, 1]})[0]
    assert w.interventions == 0


def test_fire_commands_follow_the_materials():
    w = fire_world(weather={})
    assert "no building" in w.intervene({"do": "ignite", "pos": [2, 2]})[0]
    stone = w.place_building("hut", (3, 1), "bram", "stone")
    assert "won't burn" in w.intervene({"do": "ignite", "pos": [3, 1]})[0]
    wood = w.place_building("hut", (2, 2), "ada")
    assert "isn't burning" in w.intervene({"do": "douse", "pos": [2, 2]})[0]
    err, e = w.intervene({"do": "ignite", "pos": [2, 2]})
    assert err is None and wood.burning and e["kind"] == "god_ignite"
    assert w.intervene({"do": "douse", "pos": [2, 2]})[0] is None and not wood.burning and not stone.burning
    assert "already raining" not in (w.intervene({"do": "rain"})[0] or "")
    assert w.weather.raining and "already raining" in w.intervene({"do": "rain"})[0]
    assert w.intervene({"do": "clear"})[0] is None and not w.weather.raining
    assert w.interventions == 4


def test_food_move_and_bless_change_the_world_without_touching_its_rng():
    w = World.from_file(PROTO, seed=1)
    state = w.rng.getstate()
    before = w.tiles[(2, 1)].resources.get("berries", 0)
    assert w.intervene({"do": "food", "pos": [2, 1], "amount": 7})[0] is None
    assert w.tiles[(2, 1)].resources["berries"] == before + 7
    assert w.intervene({"do": "move", "person": "cleo", "pos": [1, 1]})[0] is None
    assert w.people["cleo"].pos == (1, 1)
    ada = w.people["ada"]
    ada.satiety, ada.health, ada.energy = 1, 1, 1
    assert w.intervene({"do": "bless", "person": "ada"})[0] is None
    assert (ada.satiety, ada.health, ada.energy) == (w.body.max_satiety, w.body.max_health, 10)
    assert w.rng.getstate() == state and w.interventions == 3


def test_people_notice_and_remember():
    w = World.from_file(PROTO, seed=1)
    ada = w.people["ada"]
    err, e = w.intervene({"do": "food", "pos": list(ada.pos), "amount": 3})
    assert "ada" in e["involves"]
    _, events = turn(w, {})
    assert any(x["kind"] == "god_food" for x in events)
    seen = [x for x in w.observe("ada")["last_events"] if x["kind"] == "god_food"]
    assert seen
    text = describe_event(seen[0], "ada", {"ada": "Ada"})
    assert text.startswith("Berries appeared at") and "where there were none" in text
    memory = encode_event(seen[0], "ada", {"ada": "Ada"})
    assert memory.kind == "strange" and memory.salience >= 0.7
    _, e = w.intervene({"do": "move", "person": "ada", "pos": [1, 1]})
    assert describe_event(e, "ada", {}) == "You vanished and appeared somewhere else."
    assert encode_event(e, "ada", {}).text == "I vanished and appeared somewhere else."


def test_live_server_takes_god_commands_and_steps_while_paused(served):  # noqa: F811
    url, sim = served()
    w = sim.world
    pid = w.living_ids()[0]
    pos = list(w.people[pid].pos)
    st = _post(url, {"god": {"do": "food", "pos": pos, "amount": 4}})
    assert st["interventions"] == 1
    with pytest.raises(urllib.error.HTTPError) as e:
        _post(url, {"god": {"do": "food", "pos": pos, "amount": 99}})
    assert e.value.code == 400 and "amount" in json.loads(e.value.read())["error"]
    turn_before = w.turn
    _post(url, {"step": True})                       # not paused: no step
    assert w.turn == turn_before
    _post(url, {"paused": True})
    st = _post(url, {"step": True})
    assert st["turn"] == turn_before + 1
    record = sim.frames.frames[-1]
    assert any(ev["kind"] == "god_food" for ev in record["events"])
