"""M8: gifts, requests and promises; the nightly journal; beliefs; planner fixes."""
from civsim.mind.llm.plan_prompt import plan_system
import pickle

from civsim.mind.backends.planner_bot import PlannerBackend
from civsim.mind.llm.plan_prompt import build_journal_prompt, build_plan_prompt, read_journal
from civsim.mind.mind import Mind
from civsim.protocol.actions import Action
from civsim.world.world import World
from tests.conftest import PROTO
from tests.test_planner import Scripted, plan


def world_with_neighbours():
    w = World.from_file(PROTO, seed=1)
    w.people["bram"].pos = w.people["ada"].pos
    return w


def resolve(w, actions):
    errs = {pid: w.submit(pid, actions.get(pid, Action("wait"))) for pid in w.living_ids()}
    return errs, w.resolve_turn()


# ---------------------------------------------------------------- world: give, request, promise

def test_give_moves_items_and_raises_trust():
    w = world_with_neighbours()
    w.people["ada"].add("berries", 3)
    bram = Mind(person_id="bram", backend=None)
    errs, events = resolve(w, {"ada": Action("give", {"to": "bram", "items": {"berries": 2}})})
    assert errs["ada"] is None and w.people["bram"].count("berries") == 2 and w.people["ada"].count("berries") == 1
    bram.perceive(w.observe("bram"))
    assert bram.relations.get("ada").trust > 0.6
    assert any("gave me 2 berries" in m.text for m in bram.memory.recent)


def test_give_is_refused_when_far_or_short():
    w = World.from_file(PROTO, seed=1)
    w.people["ada"].add("wood", 1)
    assert w.validate(w.people["ada"], Action("give", {"to": "bram", "items": {"wood": 1}})) is not None
    w.people["bram"].pos = w.people["ada"].pos
    assert "don't have" in w.validate(w.people["ada"], Action("give", {"to": "bram", "items": {"wood": 5}}))


def test_requests_and_promises_reach_the_listener():
    w = world_with_neighbours()
    bram = Mind(person_id="bram", backend=None)
    resolve(w, {"ada": Action("talk", {"to": "bram", "message": "Help?", "request": {"berries": 2},
                                       "promise": "I'll bring you wood tomorrow"})})
    bram.perceive(w.observe("bram"))
    assert bram.requests[0]["items"] == {"berries": 2}
    assert bram.promises[0]["by"] == "ada" and bram.promises[0]["status"] == "open"
    bram.judge_promise(bram.promises[0]["id"], kept=False)
    assert bram.promises[0]["status"] == "broken" and bram.relations.get("ada").trust < 0.5


def test_answering_a_request_clears_it():
    w = world_with_neighbours()
    w.people["bram"].add("berries", 2)
    bram = Mind(person_id="bram", backend=None)
    resolve(w, {"ada": Action("talk", {"to": "bram", "request": {"berries": 1}})})
    bram.perceive(w.observe("bram"))
    assert bram.requests
    resolve(w, {"bram": Action("give", {"to": "ada", "items": {"berries": 1}})})
    bram.perceive(w.observe("bram"))
    assert not bram.requests


# ---------------------------------------------------------------- the journal

JOURNAL = {"entry": "I walked far today and found stone. Bram seems kind.", "beliefs": ["Stone lies to the east.", "Bram is kind."],
           "intention": "Make an axe tomorrow.", "promises": [], "feeling": 3}


def test_journal_after_sleep_sets_beliefs_intention_and_a_new_plan():
    w = World.from_file(PROTO, seed=1)
    client = Scripted(plan({"do": "explore", "turns": 20}), JOURNAL, plan({"do": "explore", "looking_for": "stone"}))
    be = PlannerBackend(seed=1, client=client)
    mind = Mind(person_id="ada", backend=be, traits=w.people["ada"].traits)
    mind.decide(w.observe("ada"))                        # day 0: plans only
    mind.memory.days = 1                                  # a night has passed
    mind.decide(w.observe("ada"))
    assert mind.journal[-1]["text"].startswith("I walked far") and mind.beliefs == JOURNAL["beliefs"]
    assert mind.intention == "Make an axe tomorrow."
    assert "Make an axe tomorrow" in client.prompts[2] and "Stone lies to the east" in client.prompts[2]   # (P3: "fairly sure")
    assert be.plan.steps[0]["do"] == "explore"
    assert mind.state()["journal"]["day"] == 1


def test_journal_prompt_includes_the_day_and_unsettled_promises():
    w = World.from_file(PROTO, seed=1)
    mind = Mind(person_id="ada", backend=None, traits=["curious"])
    mind.perceive(w.observe("ada"))
    mind.day_memories = ["I found stone at [5, 2]."]
    mind.promises = [{"id": 4, "by": "bram", "to": "ada", "text": "fish for you", "turn": -10, "status": "open"}]
    text = build_journal_prompt(w.observe("ada"), mind)
    assert "I found stone" in text and "[id 4]" in text and '"promises"' in text


def test_read_journal_cleans_and_rejects():
    j = read_journal({"entry": " ok ", "beliefs": ["a", "", 3] + ["x"] * 10, "promises": [{"id": 1, "kept": True}, {"id": "no"}]})
    assert j["entry"] == "ok" and len(j["beliefs"]) == 8 and j["promises"] == [(1, True)]
    try:
        read_journal({"entry": ""})
        assert False
    except ValueError:
        pass


def test_plan_prompt_shows_beliefs_promises_and_requests():
    w = World.from_file(PROTO, seed=1)
    mind = Mind(person_id="ada", backend=None)
    mind.perceive(w.observe("ada"))
    mind.names["bram"] = "Bram"
    mind.beliefs = ["The river is dangerous."]
    mind.promises = [{"id": 1, "by": "ada", "to": "bram", "text": "two fish", "turn": 3, "status": "open"}]
    mind.requests = [{"by": "bram", "items": {"wood": 2}, "turn": 4}]
    text = build_plan_prompt(w.observe("ada"), mind)
    assert "The river is dangerous." in text and 'You promised Bram: "two fish"' in text
    assert "Bram asked you for 2 wood" in text and '"do": "give"' in plan_system(w.observe("ada"))


# ---------------------------------------------------------------- planner fixes

def setup(w, pid, client):
    be = PlannerBackend(seed=1, client=client)
    be.journaling = False
    return be, Mind(person_id=pid, backend=be, traits=w.people[pid].traits)


def test_duplicate_tools_are_skipped_unless_meant_for_someone():
    w = World.from_file(PROTO, seed=1)
    ada = w.people["ada"]
    ada.add("stone_axe", 1)
    ada.add("wood", 3)
    ada.add("stone", 4)
    ada.energy = 5
    be, mind = setup(w, "ada", Scripted(plan({"do": "craft", "item": "stone_axe"}, {"do": "rest"})))
    assert mind.decide(w.observe("ada")).type == "rest" and be.stats["skipped_duplicates"] == 1
    be2, mind2 = setup(w, "ada", Scripted(plan({"do": "craft", "item": "stone_axe"},
                                               {"do": "give", "to": "bram", "items": "1 stone_axe"})))
    assert mind2.decide(w.observe("ada")).type == "craft"


def test_saying_let_me_show_you_teaches():
    w = world_with_neighbours()
    be, mind = setup(w, "ada", Scripted(plan({"do": "talk", "to": "bram", "message": "Let me show you how to make a stone axe!"})))
    mind.names["bram"] = "Bram"
    a = mind.decide(w.observe("ada"))
    assert a.type == "talk" and a.params["topic"] == "stone_axe"


def test_pacing_rests_before_exhaustion_instead_of_replanning():
    w = World.from_file(PROTO, seed=1)
    w.people["ada"].energy = 2
    client = Scripted(plan({"do": "explore", "turns": 10}))
    be, mind = setup(w, "ada", client)
    a = mind.decide(w.observe("ada"))
    assert a.type == "rest" and be.plan.steps[0] == {"do": "rest", "until": 8} and client.usage.requests == 1


def test_gift_step_walks_over_and_gives():
    w = World.from_file(PROTO, seed=1)
    w.people["ada"].add("berries", 2)
    be, mind = setup(w, "ada", Scripted(plan({"do": "give", "to": "bram", "items": "2 berries"})))
    mind.people_seen["bram"] = (w.people["bram"].pos, 0)
    mind.names["bram"] = "Bram"
    for _ in range(12):
        a = mind.decide(w.observe("ada"))
        resolve(w, {"ada": a})
        if a.type == "give":
            break
    assert a.type == "give" and w.people["bram"].count("berries") == 2


# ---------------------------------------------------------------- old checkpoints still load

def test_minds_from_older_code_get_new_fields():
    m = Mind(person_id="ada", backend=None)
    state = dict(m.__dict__)
    for k in ("journal", "beliefs", "promises", "requests", "intention", "day_memories"):
        state.pop(k)
    old = Mind.__new__(Mind)
    old.__setstate__(state)
    assert old.journal == [] and old.intention == "" and old.promises == []
    be = PlannerBackend.__new__(PlannerBackend)
    be.__setstate__({"plan": None})
    assert be._journal_day == 0 and be.journaling and be.pool is None
    assert pickle.loads(pickle.dumps(m)).beliefs == []
