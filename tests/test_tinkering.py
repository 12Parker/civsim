"""K2 of docs/creation-plan.md: tinkering toward a purpose; idle, creative minds make things."""
import json

from civsim.mind.mind import Mind
from civsim.protocol.actions import Action
from civsim.world.gen import generate
from civsim.world.world import World


def world(**kw):
    spec = json.loads(json.dumps(generate(seed=3, width=48, height=36, founders=3, create=True, hunger=False, fire=True, **kw)))
    return World(spec, seed=1)


def act(w, pid, action):
    for q in w.living_ids():
        w.submit(q, action if q == pid else Action("wait"))
    return w.resolve_turn()


def test_tinkering_toward_a_purpose_succeeds_or_says_what_is_missing():
    w = world()
    p = w.people[sorted(w.people)[0]]
    p.inventory.clear()
    p.add("stone", 3), p.add("reeds", 3), p.add("fiber", 1)
    ev = act(w, p.id, Action("tinker", {"materials": {"stone": 3}, "want": "floats"}))
    fail = next(e for e in ev if e["kind"] == "tinker_failed")
    assert "buoyant" in fail["data"]["hint"] and p.count("stone") == 3              # nothing lost
    ev = act(w, p.id, Action("tinker", {"materials": {"reeds": 3, "fiber": 1}, "want": "floats"}))
    d = next(e for e in ev if e["kind"] == "designed")["data"]
    assert d["traits"]["floats"] >= 1 and p.count(d["design"]) == 1


def test_minds_see_the_trait_table_and_take_pride_in_copies():
    w = world()
    a, b = sorted(w.people)[:2]
    obs = w.observe(a)
    assert "floats" in obs["catalog"]["traits"] and "frame" in obs["catalog"]["traits"]["floats"]["forms"]
    pa = w.people[a]
    pa.inventory.clear(); pa.add("flint", 2); pa.add("wood", 2)
    act(w, a, Action("design", {"materials": {"flint": 1, "wood": 1}, "form": "blade", "name": "Knife"}))
    pb = w.people[b]
    pb.pos = pa.pos
    act(w, a, Action("talk", {"to": b, "topic": "d:1", "message": "Like this."}))
    pb.add("flint", 1); pb.add("wood", 1)
    mind = Mind(person_id=a, backend=None, traits=pa.traits)
    mind.perceive(w.observe(a))
    act(w, b, Action("make", {"design": "d:1"}))
    mind.perceive(w.observe(a))
    assert any(e.kind == "pride" and e.about == b for e in mind.feelings.active)


def test_idle_rule_minds_tinker_in_creative_worlds():
    from civsim.sim.runner import build_minds, run
    w = world()
    w.spec["monuments"] = False                                       # no band monument to work on instead
    for p in w.people.values():
        p.traits = ["curious", "loves making things"]
    run(w, build_minds(w, "rule"), 400)
    assert w.designs                                                             # they made something
