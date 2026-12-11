"""B3 notices on the boards, B5 whispers into memory, B6 the stress tool (docs/research-ideas.md)."""
from civsim.mind.backends.planner_bot import PlannerBackend, _reason_kind, BIG_MOMENTS
from civsim.mind.experience import encode_event
from civsim.mind.llm.plan_prompt import build_plan_prompt
from civsim.mind.mind import Mind
from civsim.protocol.actions import Action
from civsim.sim import stress
from civsim.sim.runner import LLMOptions, build_minds
from civsim.world import god, news
from tests.test_day import world


def _board():
    w = world()
    a, b = (w.people[x] for x in sorted(w.living_ids())[:2])
    w.__dict__.setdefault("settlements", {})["0"] = {"pos": list(a.pos), "name": "Ford", "tier": "camp"}
    b.pos = a.pos
    return w, a, b


def test_people_post_notices_others_read_and_answer():
    w, a, b = _board()
    assert w.spec["news"]["notices"] and news.notices_on(w)
    assert news.boards(w)
    assert w.validate(a, Action("post", {"text": ""})).startswith("write something")
    news.apply_post(w, a, {"text": "Fish run at {dawn} by the reeds\n"})
    item = news.state(w)["items"][-1]
    assert item["text"] == "Fish run at dawn by the reeds" and item["by"] == a.id
    assert w.validate(a, Action("post", {"text": "again"})) == "you've put up a notice today already"
    w._events.clear()
    news.read(w)
    got = [e for e in w._events if e.kind == "read_news" and e.actor == b.id]
    assert got and got[0].data["items"][-1]["by_name"] == a.name
    assert not [e for e in w._events if e.kind == "read_news" and e.actor == a.id]     # not your own
    imp = encode_event(got[0].to_dict(), b.id, {a.id: a.name})
    assert f'{a.name} wrote: "Fish run' in imp.text
    assert w.validate(b, Action("post", {"text": "not at dawn, at dusk", "replies_to": item["id"]})) is None
    obs = w.observe(b.id)
    assert obs["self"]["board"][0]["id"] == item["id"]
    mind = Mind(person_id=b.id, backend=PlannerBackend(seed=1, client=None), traits=b.traits)
    assert "Notices are what people wrote" in build_plan_prompt(obs, mind) and "Fish run at dawn" in build_plan_prompt(obs, mind)


def test_a_false_notice_from_god_and_a_whisper_reach_minds():
    w, a, b = _board()
    assert news.boards(w)
    cmd = {"do": "notice", "text": "The well is poisoned", "pos": list(a.pos)}
    assert god.validate(w, cmd) is None
    e = god.apply(w, cmd)
    assert news.state(w)["items"][-1]["by"] is None and e["kind"] == "god_notice"
    cmd = {"do": "whisper", "person": a.id, "text": "Go north, where the stars fall", "kind": "omen"}
    assert god.validate(w, cmd) is None and god.validate(w, {**cmd, "kind": "song"}).startswith("kind must")
    ev = god.apply(w, cmd)
    imp = encode_event(ev, a.id, {})
    assert imp.text == "I saw an omen: Go north, where the stars fall" and imp.salience >= 0.8
    reason = "You saw an omen: Go north, where the stars fall"
    assert _reason_kind(reason) == "whisper" and "whisper" in BIG_MOMENTS


def test_the_stress_tool_counts_readers_of_a_planted_notice():
    w, a, b = _board()
    assert news.boards(w)
    minds = build_minds(w, "rule", LLMOptions())
    w.__dict__.pop("settlements")                            # (no real settlement to keep up: the board is a market)
    rep = None
    news.boards = (lambda orig: (lambda world: [(a.pos, 2)]))(news.boards)
    try:
        rep = stress.run(w, minds, turns=4, warmup=0, notice="The ford is flooded and nobody can cross")
    finally:
        import importlib
        importlib.reload(news)
    assert rep["keywords"] == ["cross", "flooded", "nobody"] and rep["counts"]["readers"] >= 1
    assert "readers" in stress.text(rep)
