"""P3 and P4 of docs/mind-plan.md: beliefs held honestly, values that shift, a creed, and a life story."""
import pickle

from civsim.mind import beliefs as B, story
from civsim.mind.backends.planner_bot import PlannerBackend
from civsim.mind.llm.fake import FakePlanClient
from civsim.mind.llm.plan_prompt import build_journal_prompt, build_plan_prompt, read_journal
from civsim.mind.mind import Mind
from civsim.protocol.actions import Action
from civsim.world.world import World
from tests.conftest import PROTO


def mind(traits=()):
    m = Mind(person_id="ada", backend=None, traits=list(traits))
    m.names = {"bram": "Bram"}
    return m


def test_values_start_from_personality_and_move_with_what_happens():
    v = B.seed_values(["cautious", "hoards food"])
    assert v["survival"] > 0.8 and v["generosity"] < 0.5 and v["freedom"] < 0.5
    m = mind()
    m.values = B.seed_values([])
    B.nudge_values(m, {"kind": "gave", "actor": "bram", "data": {"to": "ada", "items": {"fish": 1}}})
    assert m.values["generosity"] > 0.5 and m.values["kin"] > 0.5
    assert B.shift_value(m, "freedom", "down", "Bram needs me here", 3) and m.values["freedom"] < 0.5
    assert m.value_shifts[-1]["because"] == "Bram needs me here"
    assert not B.shift_value(m, "glory", "up", "", 3)                    # not a value: ignored
    for _ in range(50):
        B.shift_value(m, "kin", "up", "x", 4)
    assert m.values["kin"] <= B.HIGH


def test_beliefs_change_by_small_edits_and_strong_ones_dont_fall_at_once():
    m = mind()
    done = B.apply_belief_changes(m, [{"change": "new", "belief": "Bram shares his fish.", "from": "lived"},
                                      {"change": "new", "belief": "The east hills hide wolves.", "from": "Bram"}], 2)
    assert len(done) == 2 and m.belief_book[1]["origin"] == "told by Bram"
    assert m.belief_book[0]["confidence"] > m.belief_book[1]["confidence"]          # lived beats hearsay
    B.apply_belief_changes(m, [{"change": "stronger", "id": 1, "because": "he did it again"}], 3)
    B.apply_belief_changes(m, [{"change": "drop", "id": 1, "because": "he kept the last fish"}], 4)
    b = m.belief_book[0]
    assert b["text"] == "Bram shares his fish." and b["history"][-1]["change"] == "weaker"   # firm: weakened, not gone
    B.apply_belief_changes(m, [{"change": "revise", "id": 1, "to": "Bram shares, but not when he's hungry.",
                                "because": "he kept the last fish"}], 5)
    assert m.belief_book[0]["text"].startswith("Bram shares, but") and m.belief_book[0]["history"][-1]["text"] == "Bram shares his fish."
    B.apply_belief_changes(m, [{"change": "drop", "id": 2, "because": "I went and saw no wolves"}], 6)
    assert [x["id"] for x in m.belief_book] == [1] and m.dropped_beliefs[-1]["text"].startswith("The east hills")
    assert m.beliefs == ["Bram shares, but not when he's hungry."]                 # the plain list follows the book


def test_a_night_changes_at_most_a_few_beliefs_and_the_book_is_capped():
    m = mind()
    B.apply_belief_changes(m, [{"change": "new", "belief": f"Belief {i}."} for i in range(10)], 1)
    assert len(m.belief_book) == B.MAX_CHANGES
    for day in range(2, 8):
        B.apply_belief_changes(m, [{"change": "new", "belief": f"Day {day} lesson {i}."} for i in range(4)], day)
    assert len(m.belief_book) == B.MAX_BELIEFS


def test_creeds_come_every_few_days_with_a_history():
    m = mind()
    assert B.creed_due(m, 1)
    B.set_creed(m, "Share what you have.", 1)
    assert not B.creed_due(m, 2) and B.creed_due(m, 1 + B.CREED_EVERY)
    B.set_creed(m, "Kin first; strangers after.", 4)
    assert m.creed == "Kin first; strangers after." and [c["text"] for c in m.creeds] == ["Share what you have.", "Kin first; strangers after."]


def test_a_chapter_is_due_each_week_of_journals():
    m = mind()
    m.journal = [{"day": d, "turn": d * 10, "text": f"night {d}"} for d in range(1, 7)]
    assert story.due(m) is None
    m.journal.append({"day": 7, "turn": 70, "text": "night 7"})
    assert story.due(m) == (1, 7)
    text = story.build_prompt(m, "Ada", (1, 7))
    assert "Night 1: night 1" in text and "Night 7: night 7" in text and '"title"' in text
    story.install(m, story.read({"title": "First rains", "summary": "We learned to keep dry."}), (1, 7))
    assert story.due(m) is None and story.story_lines(m)[0].startswith('Their story so far: "First rains"')


def test_the_reflection_sees_beliefs_values_story_and_last_entries_and_asks_for_changes():
    w = World.from_file(PROTO, seed=1)
    m = Mind(person_id="ada", backend=PlannerBackend(seed=1, client=None), traits=w.people["ada"].traits)
    obs = w.observe("ada")
    m.perceive(obs)
    first = build_journal_prompt(obs, m)
    assert "hold no settled beliefs" in first and '"creed"' in first and "not general sayings" in first
    m.memory.days = 2
    B.apply_belief_changes(m, [{"change": "new", "belief": "Stone lies east.", "from": "lived"}], 1)
    B.set_creed(m, "Work first.", m.memory.days)
    m.journal = [{"day": 1, "turn": 10, "text": "I walked a lot."}]
    m.chapters = [{"from_day": 1, "to_day": 7, "title": "First rains", "summary": "We kept dry."}]
    later = build_journal_prompt(obs, m)
    assert "[1] (fairly sure) Stone lies east." in later and "What matters most" in later or "What matters least" in later
    assert 'Night 1: "I walked a lot."' in later and '"First rains"' in later and "don't repeat" in later
    assert '"id": the number of a belief' in later and '"creed"' not in later.split("Answer with")[1]   # creed not due
    plan = build_plan_prompt(obs, m)
    assert "Stone lies east (fairly sure)." in plan and 'Their creed: "Work first."' in plan and "First rains" in plan


def test_read_journal_cleans_belief_changes_and_value_shifts():
    j = read_journal({"entry": "ok", "belief_changes": ["Bram is kind", {"change": "STRONGER", "id": "3"},
                                                        {"change": "maybe"}, 7], "value_shift": {"value": "Kin", "direction": "UP"},
                      "creed": " Share. "})
    assert [c["change"] for c in j["belief_changes"]] == ["new", "stronger"] and j["belief_changes"][1]["id"] == 3
    assert j["belief_changes"][0]["belief"] == "Bram is kind"
    assert j["value_shift"] == {"value": "kin", "direction": "up", "because": ""} and j["creed"] == "Share."


def test_a_planner_mind_grows_beliefs_values_a_creed_and_a_story():
    w = World.from_file(PROTO, seed=1)
    be = PlannerBackend(seed=1, client=FakePlanClient())
    m = Mind(person_id="ada", backend=be, traits=w.people["ada"].traits)
    for _ in range(95):                                       # nine nights
        for pid in w.living_ids():
            w.submit(pid, m.decide(w.observe(pid)) if pid == "ada" else Action("wait"))
        w.resolve_turn()
    st = m.state()
    texts = [b["text"] for b in st["belief_book"]]
    assert texts[:2] == ["Wood is plentiful near the hut.", "The others mean well."]    # set once, then edited
    assert st["belief_book"][0]["confidence"] > 0.6 and st["belief_book"][0]["last"]["change"] == "stronger"
    assert st["values"]["kin"] > B.seed_values(m.traits)["kin"] and st["value_shifts"]
    assert st["creed"] == "Keep busy, keep warm, and look after the others." and 2 <= len(st["creeds"]) <= 4
    assert st["chapters"] and st["chapters"][0]["title"] == "The week of wood and rain"
    again = pickle.loads(pickle.dumps(m))
    assert again.belief_book == m.belief_book and again.chapters == m.chapters and again.values == m.values


def test_values_and_beliefs_reach_the_viewer():
    from pathlib import Path
    page = (Path(__file__).resolve().parents[1] / "viewer" / "world3d.html").read_text()
    assert "function outlookSection(" in page and "m.belief_book" in page and "m.creed" in page and "m.chapters" in page
