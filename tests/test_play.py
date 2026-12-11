"""M27: play as a person in a live world."""
import json
import pickle
import time
import urllib.request

import pytest

from civsim.mind.backends.human import HumanBackend
from civsim.mind.backends.rule_bot import RuleBackend
from civsim.protocol.actions import Action
from civsim.sim import checkpoint
from civsim.sim.live import LiveSim
from civsim.sim.runner import LLMOptions, build_minds
from civsim.world.world import World
from tests.conftest import PROTO
from tests.test_live import _post, served  # noqa: F401  (fixture)


@pytest.fixture
def sim(tmp_path):
    w = World.from_file(PROTO, seed=1)
    s = LiveSim(w, build_minds(w, "rule"), "rule", LLMOptions(), tmp_path, tick_seconds=0, checkpoint_every=0)
    s.step_once()
    yield s
    s.stop(save=False)


def last_action(s, pid):
    return next(e for e in s.frames.frames[-1]["actions"].items() if e[0] == pid)[1]


def test_human_backend_uses_a_choice_once_then_acts_by_habit():
    from civsim.mind.mind import Mind
    w = World.from_file(PROTO, seed=1)
    h = HumanBackend(seed=1, previous=RuleBackend(1))
    mind = Mind(person_id="ada", backend=h)
    h.choose(Action("rest"))
    assert mind.decide(w.observe("ada")).type == "rest" and h.stats["chosen"] == 1
    a = mind.decide(w.observe("ada"))
    assert a.reason.startswith("on their own") and h.stats["habit_turns"] == 1
    assert pickle.loads(pickle.dumps(h)).stats == h.stats


def test_claim_choose_and_release(sim):
    before = sim.minds["ada"].backend
    sim.control({"play": {"as": "ada"}})
    assert isinstance(sim.minds["ada"].backend, HumanBackend) and sim.status()["player"] == "ada"
    view = sim.player_view()
    keys = {o["key"] for o in view["options"]}
    assert "rest" in keys and view["person"]["name"] == "Ada"
    with pytest.raises(ValueError, match="isn't something you can do"):
        sim.control({"play": {"choose": "fly_to_the_moon"}})
    sim.control({"play": {"choose": "rest"}})
    assert sim.player_view()["chosen"]["type"] == "rest"
    sim.step_once()
    assert last_action(sim, "ada")["type"] == "rest" and last_action(sim, "ada")["reason"] == "the player's choice"
    sim.step_once()                                   # no choice: habit
    assert last_action(sim, "ada")["reason"].startswith("on their own")
    sim.control({"play": {"release": True}})
    assert sim.minds["ada"].backend is before and sim.player is None


def test_say_your_own_words(sim):
    w = sim.world
    w.people["bram"].pos = w.people["ada"].pos
    sim.control({"play": {"as": "ada"}})
    with pytest.raises(ValueError, match="say something"):
        sim.control({"play": {"say": {"to": "bram", "message": "  "}}})
    sim.control({"play": {"say": {"to": "cleo", "message": "hello"}}})     # a few tiles off: walk over first
    assert sim.minds["ada"].backend.__dict__["goal"][4] == "cleo"
    sim.control({"play": {"chat_end": True}})
    sim.minds["ada"].backend.__dict__["goal"] = None
    assert sim.player_view()["nearby"] == [{"id": "bram", "name": "Bram"}]
    sim.control({"play": {"say": {"to": "bram", "message": "Shall we build a hut by the river?"}}})
    sim.step_once()
    talk = [e for e in sim.frames.frames[-1]["events"] if e["kind"] == "talked"]
    assert any("build a hut by the river" in e["text"] for e in talk)
    assert any("You said to Bram" in line["text"] for line in sim.player_view()["log"])


def test_the_world_waits_for_the_player_only_when_asked(sim):
    sim.control({"play": {"as": "ada"}})
    t = time.monotonic()
    sim._wait_for_player()
    assert time.monotonic() - t < 0.05                          # waiting is off
    sim.control({"play": {"wait": 0.3}})
    t = time.monotonic()
    sim._wait_for_player()
    assert 0.25 < time.monotonic() - t < 1.0                   # waited, then gave up
    sim.control({"play": {"choose": "rest"}})
    t = time.monotonic()
    sim._wait_for_player()
    assert time.monotonic() - t < 0.05                          # a choice is waiting


def test_errors_without_a_player_and_for_the_dead(sim):
    with pytest.raises(ValueError, match="aren't playing"):
        sim.control({"play": {"choose": "rest"}})
    with pytest.raises(ValueError, match="no living person"):
        sim.control({"play": {"as": "zed"}})
    sim.control({"play": {"as": "ada"}})
    sim.world.kill("ada", "starvation")
    assert sim.player_view()["dead"] is True
    with pytest.raises(ValueError, match="has died"):
        sim.control({"play": {"choose": "rest"}})


def test_checkpoint_mid_game(sim, tmp_path):
    sim.control({"play": {"as": "ada"}})
    sim.control({"play": {"choose": "rest"}})
    path = sim.dir / sim.save()
    world, minds, *_ = checkpoint.load(path)
    be = minds["ada"].backend
    assert isinstance(be, HumanBackend) and be.choice.type == "rest" and isinstance(be.previous, RuleBackend)


def test_server_player_route(served):  # noqa: F811
    url, sim = served()
    pid = sim.world.living_ids()[0]
    assert json.loads(urllib.request.urlopen(url + "/player", timeout=5).read())["player"] is None
    _post(url, {"play": {"as": pid}})
    view = json.loads(urllib.request.urlopen(url + "/player", timeout=5).read())
    assert view["player"] == pid and view["options"]
    _post(url, {"play": {"choose": view["options"][0]["key"]}})
    assert json.loads(urllib.request.urlopen(url + "/player", timeout=5).read())["chosen"]


def test_a_resumed_game_still_knows_who_is_playing(sim, tmp_path):
    sim.control({"play": {"as": "ada"}})
    path = sim.dir / sim.save()
    world, minds, *_ = checkpoint.load(path)
    again = LiveSim(world, minds, "rule", LLMOptions(), tmp_path / "again", tick_seconds=0, checkpoint_every=0)
    try:
        assert again.player == "ada" and again.player_view()["options"]
        again.control({"play": {"release": True}})
        assert isinstance(again.minds["ada"].backend, RuleBackend)
    finally:
        again.stop(save=False)
