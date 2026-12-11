"""C1: conversations, each person speaking from their own mind, with tones, teaching, beliefs and endings."""
from civsim.mind import conversation as C
from civsim.mind.backends.planner_bot import PlannerBackend
from civsim.mind.llm.plan_prompt import build_journal_prompt
from civsim.mind.llm.prompt import describe_event
from civsim.mind.mind import Mind
from civsim.protocol.actions import Action
from civsim.sim.runner import LLMOptions, build_minds, run
from civsim.world.world import World
from tests.conftest import PROTO
from tests.test_planner import Scripted

PAIR = PROTO.parents[2] / "worlds" / "realm-pair.json"


def neighbours():
    w = World.from_file(PROTO, seed=1)
    w.people["bram"].pos = w.people["ada"].pos
    return w


def say(w, who, to, **kw):
    err = w.submit(who, Action("talk", {"to": to, **kw}))
    assert err is None, err
    for pid in w.living_ids():
        if pid != who:
            w.submit(pid, Action("wait"))
    return [e for e in w.resolve_turn() if e["kind"] == "talked"]


def line(text, tone="friendly", end=False, **extra):
    return {"say": text, "tone": tone, "end": end, **extra}


# ---------------------------------------------------------------- the world

def test_talk_carries_tone_belief_and_end_and_checks_them():
    w = neighbours()
    assert w.validate(w.people["ada"], Action("talk", {"to": "bram", "message": "hi", "tone": "shouting"}))
    assert w.validate(w.people["ada"], Action("talk", {"to": "bram", "message": "hi", "end": "yes"}))
    (e,) = say(w, "ada", "bram", message="Fish beats berries.", tone="arguing", belief="Fish beats berries.", end=True)
    assert e["data"]["tone"] == "arguing" and e["data"]["belief"] == "Fish beats berries." and e["data"]["end"] is True
    (plain,) = say(w, "bram", "ada", message="Hello.")
    assert not {"tone", "belief", "end"} & set(plain["data"])                     # old talk looks as it did
    assert describe_event(e, "", {"ada": "Ada", "bram": "Bram"}) == \
        'Ada argued to Bram: "Fish beats berries." They put it to Bram: "Fish beats berries.".'


# ---------------------------------------------------------------- my side of a conversation

def test_threads_take_turns_end_and_leave_a_gist():
    w = neighbours()
    ada, bram = Mind(person_id="ada", backend=None), Mind(person_id="bram", backend=None)
    for m in (ada, bram):
        m.perceive(w.observe(m.person_id))
    say(w, "ada", "bram", message="Did you see the wolves?", tone="serious")
    for m in (ada, bram):
        m.perceive(w.observe(m.person_id))
    assert C.my_turn(bram, w.observe("bram")) == "ada" and C.my_turn(ada, w.observe("ada")) is None
    assert C.listening_to(ada, w.observe("ada")) == "bram"
    say(w, "bram", "ada", message="Ha, they ran from you!", tone="joking", end=True)
    for m in (ada, bram):
        m.perceive(w.observe(m.person_id))
    assert C.book(ada)["open"] == {} and C.book(ada)["past"]["bram"][-1]["tones"] == ["joking", "serious"]
    assert any(e.kind == "joy" and e.about == "bram" for e in ada.feelings.active)    # he made her laugh


def test_arguments_sting_and_jokes_warm():
    w = neighbours()
    ada = Mind(person_id="ada", backend=None)
    ada.perceive(w.observe("ada"))
    start = ada.relations.get("bram").trust
    say(w, "bram", "ada", message="You're wrong about the river.", tone="arguing")
    ada.perceive(w.observe("ada"))
    assert ada.relations.get("bram").trust < start + 0.02            # talking warms a little; arguing more than undoes it
    assert any(e.kind == "anger" and e.about == "bram" for e in ada.feelings.active)


def test_a_belief_put_to_me_waits_for_my_reflection():
    w = neighbours()
    ada = Mind(person_id="ada", backend=None)
    ada.perceive(w.observe("ada"))
    say(w, "bram", "ada", message="Hoarding is how you survive.", tone="serious", belief="Hoarding is how you survive.")
    ada.perceive(w.observe("ada"))
    text = build_journal_prompt(w.observe("ada"), ada)
    assert 'Bram told you: "Hoarding is how you survive."' in text and '"from"' in text


# ---------------------------------------------------------------- planners speaking for themselves

def test_each_speaker_answers_from_their_own_mind_and_model():
    w = neighbours()
    ada_client = Scripted(line("Morning, Bram! Teach me fishing?", "friendly"))
    bram_client = Scripted(line("Ha, only if you carry the bait.", "joking", teach="fishing_rod", end=True,
                                gist="Ada wants to learn fishing."))
    ada = Mind(person_id="ada", backend=PlannerBackend(seed=1, client=ada_client), traits=["curious"])
    bram = Mind(person_id="bram", backend=PlannerBackend(seed=2, client=bram_client), traits=["shy"])
    ada.creed, bram.creed = "Ask and you'll learn.", "Keep your nets dry."
    for m in (ada, bram):
        m.perceive(w.observe(m.person_id))
    ada.backend._opening = ("bram", "to see how he is")
    a = ada.backend._converse(w.observe("ada"), ada)
    assert a.type == "talk" and a.params["message"].startswith("Morning")
    assert "Ask and you'll learn." in ada_client.prompts[-1] and "Keep your nets dry." not in ada_client.prompts[-1]
    say(w, "ada", "bram", **{k: v for k, v in a.params.items() if k != "to"})
    for m in (ada, bram):
        m.perceive(w.observe(m.person_id))
    b = bram.backend._converse(w.observe("bram"), bram)
    prompt = bram_client.prompts[-1]
    assert "Keep your nets dry." in prompt and "Ask and you'll learn." not in prompt and "Morning, Bram!" in prompt
    if "fishing_rod" in w.people["bram"].known_recipes:
        assert b.params.get("topic") == "fishing_rod"
    assert b.params["end"] is True and b.params["tone"] == "joking"
    events = say(w, "bram", "ada", **{k: v for k, v in b.params.items() if k != "to"})
    for m in (ada, bram):
        m.perceive(w.observe(m.person_id))
    assert C.book(bram)["past"]["ada"][-1]["gist"] == "Ada wants to learn fishing."
    assert events[0]["data"]["tone"] == "joking"


def test_townsfolk_speak_through_the_small_model():
    w = neighbours()
    big, small = Scripted(), Scripted(line("Evening.", "friendly"))
    be = PlannerBackend(seed=1, client=big, small_client=small, voiced=False)
    mind = Mind(person_id="bram", backend=be)
    mind.perceive(w.observe("bram"))
    say(w, "ada", "bram", message="Hello there.")
    mind.perceive(w.observe("bram"))
    a = mind.decide(w.observe("bram"))
    assert a.type == "talk" and small.prompts and not big.prompts


def test_a_fake_village_holds_whole_conversations():
    w = World.from_file(PAIR, seed=1)
    minds = build_minds(w, "planner", LLMOptions(fake=True))
    run(w, minds, 60)
    past = C.book(minds["p0"])["past"].get("p1", [])
    assert past and max(p["lines"] for p in past) >= 3                    # back and forth, not single lines
    be = minds["p0"].backend
    assert be.stats["lines"] > 0 and be.stats["talk_errors"] == 0
    assert be.replan_reasons["spoken_to"] == 0                            # answering no longer means replanning


def test_requests_only_name_things_that_exist():
    w = neighbours()
    ada = Mind(person_id="ada", backend=None)
    obs = w.observe("ada")
    ada.perceive(obs)
    params = C.read({"say": "Spare some?", "tone": "friendly", "end": False, "ask": {"item": 1, "wood": 2}}, obs, ada, "bram")
    assert params["request"] == {"wood": 2}


def test_a_mind_mid_line_can_still_be_checkpointed():
    import pickle
    import threading
    from concurrent.futures import Future
    be = PlannerBackend(seed=1, client=Scripted())
    be._talk_future = (Future(), "ada", 3)               # a line being written when the checkpoint comes
    be._talk_future[0]._condition = threading.Condition(threading.RLock())   # what made the live expanse's save fail
    back = pickle.loads(pickle.dumps(be))
    assert back._talk_future is None and be._talk_future is not None
