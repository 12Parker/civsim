"""P3-P4 of docs/day-plan.md: planning your day while playing (routine, a queue of activities, making for hours),
and orders, apprentices and lessons from play."""
import pytest

from civsim.protocol.actions import Action
from civsim.sim.live import LiveSim
from civsim.sim.runner import LLMOptions, build_minds
from civsim.world import clock, routine
from tests.test_day import world


def _sim(tmp_path):
    w = world()
    s = LiveSim(w, build_minds(w, "rule"), "rule", LLMOptions(), tmp_path, tick_seconds=0, checkpoint_every=0)
    s.step_once()
    pid = sorted(w.living_ids())[0]
    s.control({"play": {"as": pid}})
    return s, w, w.people[pid]


def test_a_routine_of_your_own_choosing():
    w = world()
    p = w.people[sorted(w.living_ids())[0]]
    assert w.validate(p, Action("set_routine", {"wake": 12})) == "wake must be a number from 4 to 9"
    assert "say when" in w.validate(p, Action("set_routine", {}))
    err = w.validate(p, Action("set_routine", {"wake": 5, "work": 10}))
    assert err is None
    from civsim.world.routine import apply_set
    apply_set(w, p, {"wake": 5, "work": 10})
    assert routine.wake_hour(p) == 5 and routine.work_hours(w, p) == 10
    assert any("05:00" in b for b in routine.view(w, p)["day"])


def test_planning_a_day_runs_its_activities_in_order(tmp_path):
    s, w, p = _sim(tmp_path)
    try:
        w.turn = clock.turn_at(w, 1, 8) - 1
        p.energy, p.satiety = 10, 10
        r = s.control({"play": {"day": [{"type": "set_routine", "params": {"wake": 7, "work": 6}},
                                         {"type": "rest", "hours": 1},
                                         {"type": "gather", "params": {"resource": "berries"}, "hours": 1}]}})
        assert r["play_result"]["day"] == 3
        view = s.player_view()
        assert [x["type"] for x in view["day"]["queued"]] == ["set_routine", "rest", "gather"]
        p.__dict__["activity"] = {"action": "travel", "params": {"to": [0, 0]}, "started": w.turn, "until": w.turn + 40,
                                  "turns": 1, "reason": "on their own"}
        s.control({"play": {"day": [{"type": "set_routine", "params": {"wake": 7, "work": 6}},
                                    {"type": "rest", "hours": 1},
                                    {"type": "gather", "params": {"resource": "berries"}, "hours": 1}]}})
        assert p.__dict__.get("activity") is None                  # the habit's walk gave way to the plan
        assert "routine" in view["day"]
        seen = []
        for _ in range(12):
            s.step_once()
            a = p.__dict__.get("activity")
            seen.append(a["action"] if a else None)
        assert routine.wake_hour(p) == 7 and routine.work_hours(w, p) == 6
        assert "rest" in seen and "gather" in seen and seen.index("rest") < seen.index("gather")
        assert s.player_view()["day"]["queued"] == []
        with pytest.raises(ValueError):
            s.control({"play": {"day": [{"type": "fly"}]}})
    finally:
        s.stop(save=False)


def test_make_for_hours_keeps_making(tmp_path):
    s, w, p = _sim(tmp_path)
    try:
        name = next(n for n, r in sorted(w.recipes.items()) if r.kind == "item" and r.cost and not r.station
                    and set(r.cost) <= {"wood", "stone", "fiber", "flint", "reeds"})
        p.known_recipes.add(name)
        for m, n in w.recipes[name].cost.items():
            p.add(m, n * 6)
        p.capacity = 200
        p.energy, p.satiety = 10, 10
        w.turn = clock.turn_at(w, 1, 8) - 1
        r = s.control({"play": {"craft": name, "hours": 4}})
        assert r["play_result"]["hours"] == 4.0
        for _ in range(16):
            s.step_once()
        assert p.count(name) >= 2, f"made {p.count(name)} {name} in 4 hours"
    finally:
        s.stop(save=False)


def test_orders_apprentices_lessons_and_projects_from_play(tmp_path):
    s, w, p = _sim(tmp_path)
    try:
        p.energy, p.satiety = 10, 10
        p.add("berries", 5)
        s.control({"play": {"act": {"type": "order", "params": {"item": "rope", "count": 1, "pay": {"berries": 2}}}}})
        s.step_once()
        assert any(o["mine"] for o in s.player_view()["day"]["orders"])
        p.add("wood", 4)
        s.control({"play": {"act": {"type": "project", "params": {"name": "sledge", "hours": 1}}}})
        s.step_once()
        assert s.player_view()["day"]["projects"]["mine"]["name"] == "sledge"
        with pytest.raises(ValueError):                    # a lesson on something you don't know well
            s.control({"play": {"act": {"type": "lesson", "params": {"topic": "smithing"}}}})
        view = s.player_view()["day"]
        assert "near" in view and "clock" in view
    finally:
        s.stop(save=False)


def test_the_viewer_has_a_day_panel():
    from pathlib import Path
    html = (Path(__file__).resolve().parents[1] / "viewer" / "world3d.html").read_text()
    for needle in ('id="dayPlan"', "function drawDay", "set_routine", "play: { day: DAY.rows }", "data-fill",
                   "data-appr", "Make for 2 hours", '"J", "your day'):
        assert needle in html, needle
