"""A1 of docs/research-ideas.md: a plan is mended before the model is asked for a new one."""
from civsim.mind.backends import planner_bot as pb
from civsim.world.world import World
from tests.conftest import PROTO
from tests.test_planner import Scripted, decide, plan, setup


def test_a_step_that_cannot_be_done_is_skipped_when_more_of_the_plan_is_left():
    w = World.from_file(PROTO, seed=1)
    client = Scripted(plan({"do": "go_to", "target": "the moon"}, {"do": "gather", "resource": "wood", "amount": 5}))
    be, mind = setup(w, "ada", client)
    action = decide(w, "ada", mind)
    assert client.usage.requests == 1 and action.type in ("gather", "move")
    assert be.stats["repairs"] == 1 and be.plan.done[0].startswith("(skipped)")
    for _ in range(40):
        decide(w, "ada", mind)
        if client.usage.requests == 2:
            break
    assert client.usage.requests == 2
    assert "you skipped" in client.prompts[1] and "the moon" in client.prompts[1]


def test_a_last_step_that_fails_still_goes_to_the_model():
    w = World.from_file(PROTO, seed=1)
    client = Scripted(plan({"do": "go_to", "target": "the moon"}), plan({"do": "rest"}))
    be, mind = setup(w, "ada", client)
    decide(w, "ada", mind)
    assert client.usage.requests == 2 and not be.stats["repairs"]


def test_something_not_seen_is_looked_for_and_mends_are_limited():
    w = World.from_file(PROTO, seed=1)
    be, mind = setup(w, "ada", Scripted())
    obs = w.observe("ada")
    be.plan = pb.Plan("p", "", [{"do": "gather", "resource": "fish"}, {"do": "a"}, {"do": "b"}, {"do": "c"}], 0, "")
    assert be._repair(be.plan.steps[0], "you haven't seen any fish; explore to find some", obs)
    assert be.plan.steps[0] == {"do": "explore", "looking_for": "fish", "turns": pb.REPAIR_EXPLORE_TURNS}
    assert not be._repair(be.plan.steps[1], "you haven't seen any fish; explore to find some", obs)  # once a step
    assert be._repair(be.plan.steps[2], "no", obs)
    assert not be._repair(be.plan.steps[3], "no", obs)                                              # MAX_REPAIRS
    assert "looking for fish" in be._repair_note() and be._repair_note() == ""
    be.repairs_on = False
    be.plan = pb.Plan("p", "", [{"do": "a"}, {"do": "b"}], 0, "")
    assert not be._repair(be.plan.steps[0], "no", obs)
