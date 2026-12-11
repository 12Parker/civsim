"""S5 of docs/llm-scale-plan.md: protagonists and townsfolk, a goal-directed rule bot, attention that follows the story."""
from civsim.mind import goals
from civsim.mind.backends.goal_bot import GoalRuleBackend
from civsim.mind.backends.planner_bot import PlannerBackend, _reason_kind
from civsim.mind.backends.rule_bot import RuleBackend
from civsim.mind.beliefs import VALUES
from civsim.mind.mind import Mind
from civsim.sim import checkpoint
from civsim.sim.runner import LLMOptions, build_minds, run, step
from civsim.world.world import World
from tests.conftest import PROTO
from tests.test_planner import Scripted, plan

REALM = PROTO.parents[2] / "worlds" / "realm.json"


def ada_mind(backend):
    w = World.from_file(PROTO, seed=1)
    mind = Mind(person_id="ada", backend=backend, traits=w.people["ada"].traits)
    obs = w.observe("ada")
    mind.perceive(obs)
    return w, mind, obs


# ---------------------------------------------------------------- the goal-directed rule bot

def test_with_middling_values_it_ranks_drives_as_the_rule_bot_does():
    w, mind, obs = ada_mind(None)
    mind.values = {v: 0.5 for v in VALUES}
    assert GoalRuleBackend(1)._drive_order(obs, mind) == RuleBackend(1)._drive_order(obs, mind)
    mind.values["knowledge"] = 0.95
    order = [d for d, _ in GoalRuleBackend(1)._drive_order(obs, mind)]
    plain = [d for d, _ in RuleBackend(1)._drive_order(obs, mind)]
    assert order.index("curiosity") <= plain.index("curiosity")


def test_it_works_on_the_recipe_their_project_names():
    w, mind, obs = ada_mind(None)
    recipes = obs["catalog"]["recipes"]
    plain = RuleBackend(1)._pick_goal(obs, mind)
    other = next(n for n in sorted(recipes) if n != plain[0] and not recipes[n]["requires_known"])
    mind.projects = [{"id": 1, "title": f"Make a {other.replace('_', ' ')}", "why": "", "status": "active",
                      "since_day": 0, "worked": 0}]
    assert goals.relevant_recipes(mind, recipes) == {other}
    assert GoalRuleBackend(1)._pick_goal(obs, mind)[0] == other


def test_generous_people_hand_over_what_was_asked_and_cautious_ones_flee_sooner():
    w = World.from_file(PROTO, seed=1)
    w.people["bram"].pos = w.people["ada"].pos
    w.people["ada"].add("berries", 3)
    mind = Mind(person_id="ada", backend=None, traits=w.people["ada"].traits)
    obs = w.observe("ada")
    mind.perceive(obs)
    mind.values = {v: 0.5 for v in VALUES} | {"generosity": 0.9, "survival": 0.8}
    mind.requests = [{"by": "bram", "items": {"berries": 2}, "turn": 0}]
    a = GoalRuleBackend(1)._social(obs, mind)
    assert a.type == "give" and a.params == {"to": "bram", "items": {"berries": 2}}
    assert GoalRuleBackend(1)._flee_dist(mind) == 3 and RuleBackend(1)._flee_dist(mind) == 2


# ---------------------------------------------------------------- townsfolk and protagonists

def test_townsfolk_reflect_at_night_but_ask_nothing_by_day_until_voiced():
    client = Scripted(plan({"do": "wait"}))
    be = PlannerBackend(seed=1, client=client, voiced=False)
    w, mind, obs = ada_mind(be)
    for _ in range(5):
        obs = w.observe("ada")
        mind.perceive(obs)
        a = mind.decide(obs)
        assert a.reason.startswith("by day:") and mind.state()["tier"] == "townsfolk"
        w.submit("ada", a)
        w.resolve_turn()
    assert client.prompts == []                                   # no plans while townsfolk
    be.voice(True)
    assert _reason_kind(be.pending_reason) == "start"              # promoted: an urgent first plan
    obs = w.observe("ada")
    mind.perceive(obs)
    mind.decide(obs)
    assert len(client.prompts) == 1 and mind.state()["tier"] == "protagonist" and be.stats["promotions"] == 1
    be.voice(False)
    assert be.plan is None and be.stats["demotions"] == 1


def test_attention_voices_k_people_and_follows_the_story(tmp_path):
    w = World.from_file(REALM, seed=1)
    spec = {f"p{i}": "planner" for i in range(6)}
    minds = build_minds(w, spec, LLMOptions(fake=True, protagonists=2))
    att = minds.attention
    step(w, minds)                                               # turn 0: the first cast
    voiced = {pid for pid, m in minds.items() if getattr(m.backend, "voiced", False)}
    assert len(voiced) == 2 and set(att.protagonists()) == voiced
    assert all(not m.backend.voiced for pid, m in minds.items() if pid in spec and pid not in voiced)
    quiet = sorted(set(spec) - voiced)[0]
    att.follow = {quiet}                                         # followed in the viewer
    att.feed([{"kind": "attacked", "actor": "p5", "involves": []}] * 5, w.turn)
    run(w, minds, 4 + att.hold)
    now = set(att.protagonists())
    assert quiet in now and minds[quiet].backend.voiced and len(now) <= 3
    path = checkpoint.save(tmp_path / "t.ckpt", w, minds, spec, LLMOptions(fake=True, protagonists=2))
    _, back, _, llm, _ = checkpoint.load(path)
    assert llm.protagonists == 2 and back.attention.protagonists() == att.protagonists()


def test_without_protagonists_everyone_plans_as_before():
    w = World.from_file(REALM, seed=1)
    minds = build_minds(w, {"p0": "planner"}, LLMOptions(fake=True))
    assert minds.attention is None and minds["p0"].backend.voiced
