"""A2 of docs/research-ideas.md: the next plan is asked for while the last step of this one runs."""
import time
from concurrent.futures import ThreadPoolExecutor

from civsim.mind.backends.planner_bot import Plan, PlannerBackend, _reason_kind
from civsim.mind.mind import Mind
from tests.test_day import world
from tests.test_planner import Scripted, plan


def _setup(*replies):
    from civsim.world import clock
    w = world()
    w.turn = clock.turn_at(w, 1, 10)
    a = w.people[sorted(w.living_ids())[0]]
    client = Scripted(*replies)
    be = PlannerBackend(seed=1, client=client)
    be.journaling = False
    be.pool = ThreadPoolExecutor(1)
    mind = Mind(person_id=a.id, backend=be, traits=a.traits)
    be.plan = Plan("rest a while", "", [{"do": "rest", "hours": 2}], w.turn, "")
    mind.__dict__["day_planned"] = w.observe(a.id)["world"]["time"]["day"]
    return w, a, be, mind, client


def _wait(be):
    for _ in range(100):
        if be._future is not None and be._future.done():
            return
        time.sleep(0.01)


def test_a_long_last_step_asks_for_the_next_plan_and_it_is_used_when_the_step_ends():
    w, a, be, mind, client = _setup(plan({"do": "gather", "resource": "wood", "hours": 1}, text="wood"))
    a.energy, a.satiety = 3, w.body.max_satiety
    obs = w.observe(a.id)
    act = be._decide_async(obs, mind)
    assert act.type == "rest" and be.stats["ahead_asked"] == 1 and "about to finish" in client.prompts[0]
    assert _reason_kind("You're about to finish your plan (x).") == "finished"
    _wait(be)
    be._decide_async(w.observe(a.id), mind)                  # the step has ended: the plan asked ahead takes over
    assert be.stats["ahead_used"] == 1 and be.plan.text == "wood"
    assert not any("You finished your plan (rest a while)" in p for p in client.prompts)   # no wait for it


def test_something_happening_meanwhile_drops_the_plan_asked_ahead():
    w, a, be, mind, client = _setup(plan({"do": "gather", "resource": "wood", "hours": 1}, text="wood"))
    a.energy = 3
    be._decide_async(w.observe(a.id), mind)
    _wait(be)
    be.pending_reason = "Bram spoke to you: 'hello'"
    be._decide_async(w.observe(a.id), mind)
    assert be.stats["ahead_dropped"] == 1 and be.plan.text != "wood"


def test_short_last_steps_and_saved_minds_do_not_ask_ahead():
    w, a, be, mind, client = _setup()
    be.plan = Plan("nap", "", [{"do": "rest", "hours": 0.5}], w.turn, "")
    a.energy = 3
    be._decide_async(w.observe(a.id), mind)
    assert not be.stats["ahead_asked"]
    be._ahead, be._asked, be.pending_reason = True, ("You're about to finish", 0), "You're about to finish"
    state = be.__getstate__()
    assert state["_ahead"] is False and state["pending_reason"] is None
