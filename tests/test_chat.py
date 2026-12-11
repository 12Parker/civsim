"""Being yourself in a live world (a newcomer), and talking with people in your own words."""
import pytest

from civsim.mind import conversation as conv
from civsim.mind.backends.human import HumanBackend
from civsim.mind.backends.planner_bot import PlannerBackend
from civsim.sim.live import LiveSim
from civsim.sim.runner import LLMOptions, build_minds
from civsim.world import landmarks, newcomer
from civsim.world.world import World
from tests.conftest import PROTO
from tests.test_planner import Scripted


class Talker(Scripted):
    """Lines when asked for a line of talk, idle plans otherwise; records who asked."""

    def __init__(self, *lines):
        super().__init__()
        self.lines = list(lines)
        self.asked = []

    def complete_json(self, system, user, schema=None, max_tokens=400):
        if system == conv.SYSTEM:
            self.asked.append(user)
            return {"say": self.lines.pop(0) if self.lines else "Well.", "tone": "friendly", "end": False}
        return super().complete_json(system, user, schema, max_tokens)


@pytest.fixture
def sim(tmp_path):
    w = World.from_file(PROTO, seed=1)
    s = LiveSim(w, build_minds(w, "rule"), "rule", LLMOptions(), tmp_path, tick_seconds=0, checkpoint_every=0)
    s.step_once()
    yield s
    s.stop(save=False)


def _until(sim, n, steps=30):
    """Step until the conversation has n lines (replies come from a background thread)."""
    import time
    for _ in range(steps):
        sim.step_once()
        if len(sim.chat_lines) >= n:
            return
        time.sleep(0.02)


def _beside(w, pid):
    return next(q for q in sorted(w.neighbors(w.people[pid].pos)) if w.walkable(q) and not any(
        p.pos == q for p in w.people.values()))


def test_a_newcomer_arrives_and_is_played(sim):
    w = sim.world
    with pytest.raises(ValueError, match="needs a name"):
        sim.control({"play": {"be": {"name": "!!"}}})
    with pytest.raises(ValueError, match="already lives here"):
        sim.control({"play": {"be": {"name": "ada"}}})
    at = _beside(w, "bram")
    out = sim.control({"play": {"be": {"name": "cam  parker", "pos": list(at)}}})
    pid = out["play_result"]["as"]
    me = w.people[pid]
    assert me.name == "Cam Parker" and tuple(me.pos) == at and me.alive and not me.acquaintances
    assert sim.player == pid and isinstance(sim.minds[pid].backend, HumanBackend)
    assert landmarks.band(w, pid) == landmarks.band(w, "bram")
    assert any(e.kind == "arrived" and e.actor == pid for e in w._events)
    assert pid in sim.frames.people
    sim.step_once()
    assert sim.world.people[pid].alive


def test_talking_with_someone_who_answers_in_their_own_words(sim):
    w = sim.world
    sim.control({"play": {"be": {"name": "Cam", "pos": list(_beside(w, "bram"))}}})
    me = sim.player
    client = Talker("Oh! A stranger. Where did you come from?", "Over the hills? Nobody comes that way.")
    sim.minds["bram"].backend = PlannerBackend(seed=1, client=client)
    view = sim.control({"play": {"chat": {"with": "bram"}}})["play_result"]
    assert view["with"] == "bram" and view["near"] and view["lines"] == []
    assert sim.minds["bram"].backend.__dict__["urgent_with"] == me
    sim.control({"play": {"say": {"to": "bram", "message": "Hello there, I'm new here."}}})
    _until(sim, 2)
    lines = sim.chat_view()["lines"]
    assert [ln["mine"] for ln in lines[:2]] == [True, False]
    assert lines[0]["text"] == "Hello there, I'm new here." and lines[1]["text"].startswith("Oh! A stranger")
    assert lines[1]["name"] == "Bram"
    assert "Hello there, I'm new here." in client.asked[0]      # their line came from their own mind, hearing mine
    acts = sim.frames.frames[-1]["actions"]
    assert acts[me]["type"] == "wait"                           # I stay and listen while we talk
    sim.control({"play": {"say": {"to": "bram", "message": "Over the hills, a long way."}}})
    _until(sim, 4)
    assert sim.chat_view()["lines"][-1]["text"].startswith("Over the hills? Nobody")
    sim.control({"play": {"chat_end": True}})
    assert sim.chat is None and "urgent_with" not in sim.minds["bram"].backend.__dict__
    assert sim.chat_view() == {"with": None, "lines": []}


def test_saying_something_from_a_few_tiles_away_walks_over_first(sim):
    w = sim.world
    sim.control({"play": {"be": {"name": "Cam", "pos": [0, 0]}}})
    far = w.distance(w.people[sim.player].pos, w.people["cleo"].pos)
    assert far > 1
    sim.control({"play": {"say": {"to": "cleo", "message": "Wait up!"}}})
    h = sim.minds[sim.player].backend
    assert h.__dict__["goal"][4] == "cleo" and sim.chat == "cleo"
    for _ in range(12):
        sim.step_once()
        if sim.chat_lines:
            break
    assert sim.chat_lines and sim.chat_lines[0]["text"] == "Wait up!"


def test_the_clock_waits_for_the_player_and_moves_when_they_speak(sim, monkeypatch):
    import civsim.sim.live as live
    monkeypatch.setattr(live, "CHAT_HOLD", 0.3)
    monkeypatch.setattr(live, "CHAT_MIN_TICK", 0.0)
    w = sim.world
    sim.control({"play": {"be": {"name": "Cam", "pos": list(_beside(w, "bram"))}}})
    sim.control({"play": {"chat": {"with": "bram"}}})
    import time
    t = time.monotonic()
    assert sim._chat_pace() and time.monotonic() - t >= 0.25          # my turn to speak: it held
    sim.control({"play": {"say": {"to": "bram", "message": "Hi"}}})
    t = time.monotonic()
    assert sim._chat_pace() and time.monotonic() - t < 0.2            # I spoke: next turn at once
    w.people["bram"].pos = (w.width - 1, w.height - 1)                 # they've gone: the talk is over
    sim.minds[sim.player].backend.__dict__["goal"] = None
    assert not sim._chat_pace() and sim.chat is None


def test_newcomer_names_are_cleaned():
    assert newcomer.clean_name("  mary-jane o'neil 3 ") == "Mary-jane O'neil"
    assert newcomer.clean_name("<script>") == "Script"


def test_the_viewer_has_be_yourself_and_a_chat_card():
    from pathlib import Path
    page = (Path(__file__).parent.parent / "viewer" / "world3d.html").read_text()
    assert 'id="beBtn"' in page and "play: { be: { name" in page
    assert 'id="chat"' in page and 'fetch("/chat")' in page and "play: { chat: { with: pid } }" in page
    assert 'e.key === "e" || e.key === "E"' in page and "openChat(who)" in page     # E, or a click
    # a click finds the person through character models added after the first draw, or the nearest on screen
    assert "for (let o = hit.object; o; o = o.parent) if (o.userData.personId)" in page and "function personAt(e)" in page
    side = page[page.index('<div class="side" id="side">'):page.index('<section class="feed card"')]
    assert 'id="chat"' in side                                                    # a cell of the HUD grid


def test_walking_over_goes_round_a_wall():
    from civsim.mind.mind import Mind
    from civsim.protocol.actions import Action
    w = World.from_file(PROTO, seed=1)
    h = HumanBackend(seed=1)
    mind = Mind(person_id="ada", backend=h)
    ada = w.people["ada"]
    ada.pos = (2, 2)
    obs = w.observe("ada")
    for t in obs["visible_tiles"]:
        mind.seen[tuple(t["pos"])] = t                    # a wall along the east side of column 2, open only at y=0
        if t["pos"][0] == 2 and t["pos"][1] != 0:
            t["parts"] = {"wall_e@0": "wood wall"}
    step = h._path_step(obs, mind, (3, 1), 0, reason="test")
    assert step is not None and step.params["dir"] == "n"           # round by the gap at the top
    assert h.habit._step_toward(obs, mind, (3, 1), reason="greedy").params["dir"] in ("e", "n")
    h.go_then((4, 2), Action("wait"), 0)
    assert h._path_step(obs, mind, (2, 3), 1, reason="test") is None      # already within reach


def test_a_conversation_holds_background_model_work(sim):
    from civsim.sim.scheduler import ROUTINE
    w = sim.world
    sim.control({"play": {"be": {"name": "Cam", "pos": list(_beside(w, "bram"))}}})
    sim.minds["bram"].backend = PlannerBackend(seed=1, client=Talker())
    sim.control({"play": {"chat": {"with": "bram"}}})
    assert sim.pool.hold == ROUTINE
    sim.control({"play": {"chat_end": True}})
    assert sim.pool.hold is None
