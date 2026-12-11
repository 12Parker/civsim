"""K6 of docs/day-plan.md: projects that take days, stages, materials and several makers."""
from civsim.protocol.actions import Action
from civsim.sim.runner import step
from civsim.world import projects
from civsim.world.world import World
from pathlib import Path

from tests.test_day import Waiter, fresh, world

ROOT = Path(__file__).resolve().parents[1]


def _pair(w):
    a, b = (w.people[x] for x in sorted(w.living_ids())[:2])
    b.pos = a.pos
    for p in (a, b):
        p.energy, p.satiety = 10, 10
    return a, b


def _run(w, minds, turns):
    events = []
    for _ in range(turns):
        events += step(w, minds)
    return events


def test_day_worlds_have_blueprints_and_old_worlds_none():
    w = world()
    assert {"cart", "longboat", "bell"} <= set(w.spec["projects"]) and w.items["cart"].carry == 10
    old = World.from_file(str(ROOT / "worlds" / "realm-pair.json"), seed=1)
    assert not old.spec.get("projects")
    p = old.people[sorted(old.living_ids())[0]]
    assert "no projects" in old.validate(p, Action("project", {"name": "cart"}))


def test_a_cart_is_made_stage_by_stage_and_goes_to_its_owner():
    w = world()
    a, _ = _pair(w)
    assert "needs 3 planks" in w.validate(a, Action("project", {"name": "cart"}))
    assert "no project called" in w.validate(a, Action("project", {"name": "airship"}))
    a.inventory.update({"planks": 5, "rope": 2})
    minds = {pid: Waiter() for pid in w.living_ids()}
    minds[a.id] = Waiter(Action("project", {"name": "cart", "hours": 4}))
    events = _run(w, minds, 16)
    kinds = [e["kind"] for e in events if e["actor"] == a.id]
    assert "project_started" in kinds and "project_stage" in kinds
    pr = projects.own(w, a.id)
    assert pr["stage"] == 1 and pr["paid"] and a.count("planks") == 0       # frame 3, then the wheels 2: work goes on
    assert w.observe(a.id)["self"]["projects"]["mine"]["stage"] == "wheels"
    assert "you're already making a cart" in w.validate(a, Action("project", {"name": "bell"}))
    for _ in range(3):                                                       # wheels, then the fitting
        minds[a.id] = Waiter(Action("project", {"name": "cart", "hours": 4}))
        events += _run(w, minds, 16)
    done = [e for e in events if e["kind"] == "project_done"]
    assert done and done[0]["data"]["name"] == "cart" and a.count("cart") == 1 and projects.own(w, a.id) is None
    assert a.count("planks") == 0 and a.count("rope") == 0


def test_two_makers_finish_sooner_and_share_the_standing():
    w = world()
    a, b = _pair(w)
    a.inventory.update({"planks": 3})
    minds = {pid: Waiter() for pid in w.living_ids()}
    minds[a.id] = Waiter(Action("project", {"name": "cart", "hours": 1}))
    minds[b.id] = Waiter(Action("project", {"name": "cart", "with": a.id, "hours": 1}))
    assert "has no cart" in w.validate(b, Action("project", {"name": "cart", "with": a.id}))
    _run(w, minds, 1)                                                        # a starts it, b's ask came too soon
    minds[b.id] = Waiter(Action("project", {"name": "cart", "with": a.id, "hours": 2}))
    minds[a.id] = Waiter(Action("project", {"name": "cart", "hours": 2}))
    events = _run(w, minds, 8)
    stage = [e for e in events if e["kind"] == "project_stage"]
    assert stage, "two pairs of hands finish a 3-hour frame inside 2 hours"
    assert set(projects.own(w, a.id)["makers"]) == {a.id, b.id}
    b.pos = (b.pos[0] + 5, b.pos[1])
    assert "aren't close enough" in w.validate(b, Action("project", {"name": "cart", "with": a.id}))


def test_projects_left_alone_are_given_up():
    w = world()
    a, _ = _pair(w)
    a.inventory.update({"clay": 4})
    minds = {pid: Waiter() for pid in w.living_ids()}
    minds[a.id] = Waiter(Action("project", {"name": "bell"}))
    _run(w, minds, 1)
    assert projects.own(w, a.id)["name"] == "bell"
    w.turn += (projects.ABANDON_DAYS + 1) * w.day_length - w.turn % w.day_length
    events = []
    w._events.clear()
    projects.tick(w)
    assert projects.own(w, a.id) is None and any(e.kind == "project_abandoned" for e in w._events)
    assert not events


def test_project_work_practises_the_stage_skill():
    from civsim.world import skills
    w = world()
    a, _ = _pair(w)
    a.inventory.update({"clay": 4})
    minds = {pid: Waiter() for pid in w.living_ids()}
    minds[a.id] = Waiter(Action("project", {"name": "bell", "hours": 1}))
    _run(w, minds, 4)
    assert skills.hours(a).get("pottery", 0) > 0


def test_rule_bots_make_projects_and_help_each_other():
    from civsim.sim.runner import build_minds
    w = world(seed=1, founders=8)
    minds = build_minds(w, "rule")
    seen = []
    for _ in range(96 * 6):
        seen += [e for e in step(w, minds) if e["kind"].startswith("project")]
    done = [e for e in seen if e["kind"] == "project_done"]
    assert done, "rule makers finish a project within six days"
    assert any(len(e["data"]["makers"]) > 1 for e in done) or any(
        e["kind"] == "project_stage" and e["actor"] != e["data"]["owner"] for e in seen)


def test_the_planner_can_plan_project_steps():
    from civsim.mind.llm import plan_prompt
    w = world()
    a, _ = _pair(w)
    obs = w.observe(a.id)
    assert "projects" in obs["self"] and "Projects you could start" in " ".join(plan_prompt.day_lines(obs))
    steps, _ = plan_prompt.normalize_steps([{"do": "project", "name": "sledge", "hours": 2}], {})
    assert steps == [{"do": "project", "name": "sledge", "hours": 2}]


def test_with_technology_a_project_waits_for_its_idea():
    w = fresh(tech=True)
    a, _ = _pair(w)
    bp = w.spec["projects"]["cart"]
    assert bp.get("requires_known") == ["the_wheel"]
    a.inventory.update({"planks": 3})
    a.known_recipes.discard("the_wheel")
    assert "need to know the_wheel" in w.validate(a, Action("project", {"name": "cart"}))
    assert "cart" not in w.observe(a.id)["self"]["projects"].get("blueprints", {})
    a.known_recipes.add("the_wheel")
    assert w.validate(a, Action("project", {"name": "cart"})) is None
