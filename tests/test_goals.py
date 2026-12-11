"""P2 of docs/mind-plan.md: aspirations and projects people choose for themselves, and follow-through."""
import pickle

from civsim.mind import goals
from civsim.mind.backends.planner_bot import PlannerBackend
from civsim.mind.llm.fake import FakePlanClient
from civsim.mind.llm.plan_prompt import build_journal_prompt, build_plan_prompt, plan_system, read_journal
from civsim.mind.mind import Mind
from civsim.sim import mindstats
from civsim.world.world import World
from tests.conftest import PROTO


def mind():
    return Mind(person_id="ada", backend=None)


def test_people_choose_projects_end_them_with_reasons_and_keep_three_at_most():
    m = mind()
    r = goals.apply_reflection(m, "To be the one others come to for tools.",
                               [{"title": "A warm hut before winter", "why": "I froze last night"},
                                {"title": "Learn to fish"}, {"title": "Map the river"}, {"title": "A fourth thing"}], 2, 20)
    assert len(goals.active(m)) == 3 and r["new"][:3] == ["A warm hut before winter", "Learn to fish", "Map the river"]
    assert m.aspiration.startswith("To be the one")
    hut = goals.find(m, "a warm hut before winter")
    goals.apply_reflection(m, "To keep my friends safe.", [
        {"id": hut["id"], "status": "done"}, {"id": 2, "status": "dropped", "reason": "no fish on this side"},
        {"title": "Map the river", "why": "to find the ford"}], 3, 30)
    assert hut["status"] == "done" and goals.find(m, 2)["reason"] == "no fish on this side"
    assert [p["title"] for p in goals.active(m)] == ["Map the river"]          # named again: the same project
    assert goals.find(m, "Map the river")["why"] == "to find the ford"
    assert m.aspirations[-1]["text"].startswith("To be the one")             # the old aspiration is remembered


def test_plans_credit_projects_and_resolves_are_judged():
    m = mind()
    goals.apply_reflection(m, "", [{"title": "Build a hut"}], 1, 10)
    assert goals.note_plan(m, 1, 12)["worked"] == 1 and goals.note_plan(m, "build a hut", 14)["worked"] == 2
    assert goals.note_plan(m, 99, 15) is None and goals.note_plan(m, None, 15) is None
    m.intention = "Gather wood first thing."
    goals.judge_resolve(m, True, 2)
    goals.judge_resolve(m, False, 3)
    assert goals.follow_through(m) == {"kept": 1, "judged": 2}


def test_projects_pick_out_the_recipes_they_talk_about():
    m = mind()
    goals.apply_reflection(m, "", [{"title": "A warm hut before winter"}, {"title": "Make a fishing rod for Bram"}], 1, 10)
    assert goals.relevant_recipes(m, ["hut", "fishing_rod", "basket", "stone_axe"]) == {"hut", "fishing_rod"}


def test_the_plan_prompt_leads_with_their_goals_not_every_recipe():
    w = World.from_file(PROTO, seed=1)
    m = Mind(person_id="ada", backend=None, traits=w.people["ada"].traits)
    obs = w.observe("ada")
    m.perceive(obs)
    before = build_plan_prompt(obs, m)
    recipes = sorted(obs["catalog"]["recipes"])
    assert sum(f"make a {r}" in before for r in recipes) >= 2                   # the old checklist, before choosing
    goals.apply_reflection(m, "To fish the lake.", [{"title": f"Make a {recipes[0].replace('_', ' ')}", "why": "x"}], 1, 5)
    after = build_plan_prompt(obs, m)
    assert "What they want from life: To fish the lake." in after and "Their projects" in after and "[1]" in after
    assert 'say which in "project"' in after and '"project"' in plan_system(obs)   # S2: the format is in the fixed part
    others = [r for r in recipes[1:] if f"make a {r}" in after]
    assert not others and ("Other things they know how to make" in after or "could make right now" in after)


def test_the_reflection_sees_projects_todays_plans_and_last_nights_resolve():
    w = World.from_file(PROTO, seed=1)
    be = PlannerBackend(seed=1, client=None)
    m = Mind(person_id="ada", backend=be, traits=w.people["ada"].traits)
    goals.apply_reflection(m, "To be known for good tools.", [{"title": "Make an axe", "why": "trees"}], 1, 5)
    m.intention = "Find stone at dawn."
    be.day_plans = ["Gather stone (for \"Make an axe\")"]
    text = build_journal_prompt(w.observe("ada"), m)
    assert "Project [1]: Make an axe" in text and "Gather stone" in text and "Last night they resolved: Find stone" in text
    assert '"aspiration"' in text and '"projects"' in text and '"resolved_kept"' in text


def test_read_journal_cleans_projects():
    j = read_journal({"entry": "ok", "aspiration": " be brave ", "resolved_kept": "yes",
                      "projects": [{"id": "2", "status": "DONE"}, {"title": "x" * 300}, "junk", {"id": True, "status": "?"}]})
    assert j["aspiration"] == "be brave" and j["resolved_kept"] is None
    assert j["projects"][0] == {"id": 2, "title": "", "why": "", "status": "done", "reason": ""}
    assert len(j["projects"][1]["title"]) == 120 and j["projects"][2]["id"] is None and j["projects"][2]["status"] == "active"


def test_a_planner_mind_chooses_works_on_and_remembers_projects():
    w = World.from_file(PROTO, seed=1)
    be = PlannerBackend(seed=1, client=FakePlanClient())
    m = Mind(person_id="ada", backend=be, traits=w.people["ada"].traits)
    from civsim.protocol.actions import Action
    for _ in range(45):                                      # four nights
        for pid in w.living_ids():
            w.submit(pid, m.decide(w.observe(pid)) if pid == "ada" else Action("wait"))
        w.resolve_turn()
    st = m.state()
    assert st["aspiration"] == "To have a warm hut and good neighbours."
    assert [p["title"] for p in st["projects"]] == ["Build a hut"]          # kept, not re-created each night
    assert st["projects"][0]["worked"] >= 1 and st["follow_through"]["judged"] >= 2
    again = pickle.loads(pickle.dumps(m))
    assert again.projects == m.projects and again.aspiration == m.aspiration


def test_mindstats_measures_a_run(tmp_path):
    import json
    log = tmp_path / "run.jsonl"
    rows = [{"type": "header", "world": {"people": [{"id": "ada", "name": "Ada"}], "resources": {"wood": {}}, "day_length": 10}},
            {"type": "turn", "turn": 10, "events": [], "minds": {"ada": {"journal": {"day": 1, "text": "I gathered wood by the river today."},
                                                                         "beliefs": ["Wood is by the river.", "Life is hard."],
                                                                         "projects": [{"id": 1, "title": "Hut", "status": "active"}],
                                                                         "aspiration": "Be warm.", "follow_through": {"kept": 1, "judged": 1}}}},
            {"type": "turn", "turn": 20, "events": [], "minds": {"ada": {"journal": {"day": 2, "text": "I gathered wood by the river today."}}}}]
    log.write_text("\n".join(json.dumps(r) for r in rows))
    r = mindstats.measure(mindstats.read(log))["people"]["ada"]
    assert r["journal_repetition"] == 1.0 and r["specific_beliefs"] == 0.5 and r["projects"] == 1
    assert r["aspirations"] == ["Be warm."] and r["follow_through"] == {"kept": 1, "judged": 1}


def test_read_journal_accepts_the_ways_small_models_write_projects():
    j = read_journal({"entry": "ok", "projects": ["Build a storehouse", {"name": "Teach Lelu to fish", "why": "she asked"},
                                                   {"goal": "Stay warm"}]})
    assert [p["title"] for p in j["projects"]] == ["Build a storehouse", "Teach Lelu to fish", "Stay warm"]
    assert read_journal({"entry": "ok", "projects": "Build a raft"})["projects"][0]["title"] == "Build a raft"


def test_projects_with_made_up_ids_and_no_titles_still_count():
    """qwen2.5:7b, Denel's first reflection: ids for projects that didn't exist yet, the meaning in "reason"."""
    m = mind()
    goals.apply_reflection(m, "", [{"id": 1, "status": "active", "reason": "We need food for the winter."},
                                   {"id": 2, "status": "active", "reason": "We need a place to keep our food safe."},
                                   {"id": 3, "status": "dropped", "reason": "We don't have time to hunt now."}], 1, 10)
    assert [p["title"] for p in goals.active(m)] == ["We need food for the winter", "We need a place to keep our food safe"]


def test_the_reflection_only_shows_the_id_form_when_there_are_projects():
    w = World.from_file(PROTO, seed=1)
    m = Mind(person_id="ada", backend=PlannerBackend(seed=1, client=None), traits=w.people["ada"].traits)
    first = build_journal_prompt(w.observe("ada"), m)
    assert '{"id": its number' not in first and '"title": "<a short name for it>"' in first
    goals.apply_reflection(m, "", [{"title": "Make an axe"}], 1, 5)
    assert '{"id": its number' in build_journal_prompt(w.observe("ada"), m)
