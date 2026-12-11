"""M4 of docs/day-plan.md: goals over days with a measure, hours kept for them, and a character that drifts with how
the days go (overwork, mastery)."""
from civsim.mind import character as CH
from civsim.mind import goals
from civsim.mind.mind import Mind


def _obs(skills=None, inv=None, known=(), tech=None, projects=None):
    return {"self": {"skills": skills or {}, "inventory": inv or {}, "known_recipes": list(known),
                     **({"projects": projects} if projects else {})},
            "catalog": {"recipes": {"cart": {"kind": "item"}, "basket": {"kind": "item"}, "hut": {"kind": "building"}}},
            **({"tech": tech} if tech else {})}


def _mind(*titles):
    m = Mind("p0", "Ada", ["curious"])
    goals.apply_reflection(m, "", [{"title": t} for t in titles], 1, 0)
    return m


def test_projects_read_a_measure_from_their_words():
    obs = _obs(tech={"ideas": ["fire"], "next": [{"idea": "writing"}]},
               projects={"blueprints": {"longboat": {}}})
    assert goals.target_of("Become a master smith", "", obs) == {"kind": "skill", "skill": "smithing", "level": "master"}
    assert goals.target_of("Finish the longboat", "", obs) == {"kind": "have", "item": "longboat"}
    assert goals.target_of("Learn writing", "to keep records", obs) == {"kind": "know", "idea": "writing"}
    assert goals.target_of("Make a basket", "", obs) == {"kind": "have", "item": "basket"}
    assert goals.target_of("Be kind to my neighbours", "", obs) is None


def test_track_marks_reached_projects_done_and_shows_progress():
    m = _mind("Become an expert farmer", "Finish the cart", "Be kind")
    obs = _obs(skills={"farming": {"level": "apprentice", "hours": 14.0}},
               projects={"mine": {"name": "cart", "stage": "wheels", "stage_of": "2/3"}, "blueprints": {"cart": {}}})
    assert goals.track(m, obs, 2) == []
    by = {p["title"]: p for p in m.projects}
    assert by["Become an expert farmer"]["progress"] == "apprentice at farming, 14 hours in"
    assert "wheels" in by["Finish the cart"]["progress"] and "progress" not in by["Be kind"]
    assert "so far: apprentice at farming" in " ".join(goals.describe(m))
    obs["self"]["inventory"] = {"cart": 1}
    obs["self"]["skills"]["farming"] = {"level": "expert", "hours": 80.0}
    assert sorted(goals.track(m, obs, 5)) == ["Become an expert farmer", "Finish the cart"]
    assert [p["title"] for p in goals.active(m)] == ["Be kind"]
    assert by["Finish the cart"]["reason"].startswith("reached")


def test_plans_for_a_project_count_its_hours():
    m = _mind("Finish the cart")
    goals.note_plan(m, 1, 10, hours=3.5)
    goals.note_plan(m, "Finish the cart", 20, hours=2)
    assert m.projects[0]["hours"] == 5.5 and m.projects[0]["worked"] == 2


def _work(me, hours):
    return {"kind": "activity_ended", "actor": me, "data": {"action": "craft", "hours": hours}}


def test_long_days_make_people_weary_and_mastery_proud():
    m = Mind("p0", "Ada", ["calm"])
    L = 96
    CH.drift(m, [], 0, L)
    steady = m.character["steadiness"]
    for day in range(1, 5):
        CH.drift(m, [_work("p0", 6), _work("p0", 6)], day * L - 10, L)     # 12 hours a day
        CH.drift(m, [], day * L + 1, L)                                     # the next morning
    assert m.__dict__["weary"] and m.character["steadiness"] < steady
    assert "weary from long working days" in CH.describe(m)
    CH.drift(m, [{"kind": "skill_up", "actor": "p0", "data": {"name": "expert", "skill": "woodwork"}}], 5 * L, L)
    assert "proud of being an expert at woodwork" in CH.describe(m)
    for day in range(6, 9):
        CH.drift(m, [_work("p0", 4)], day * L + 1, L)
    assert not m.__dict__["weary"] and "weary" not in CH.describe(m)
    CH.drift(m, [], 20 * L, L)
    assert "proud" not in CH.describe(m)


def test_helping_finish_a_project_is_something_to_be_proud_of():
    m = Mind("p1", "Bo", ["social"])
    CH.drift(m, [{"kind": "project_done", "actor": "p0", "data": {"name": "longboat", "makers": ["p0", "p1"]}}], 50, 96)
    assert "proud of the longboat we made" in CH.describe(m)
