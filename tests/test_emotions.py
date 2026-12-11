"""P1 of docs/mind-plan.md: emotions about something, with causes, that fade at their own pace."""
import pickle
from pathlib import Path

from civsim.mind.emotions import EMOTIONS, Feelings, appraise, feeling_multipliers, situation
from civsim.mind.llm.plan_prompt import build_journal_prompt, build_plan_prompt
from civsim.sim.runner import build_minds, step
from civsim.world.world import World

ROOT = Path(__file__).resolve().parents[1]
NAMES = {"p0": "Lelu", "p1": "Denel"}


def ev(kind, actor, **data):
    return {"kind": kind, "actor": actor, "data": data, "involves": []}


def test_a_gift_makes_me_grateful_to_the_giver_and_says_why():
    out = appraise(ev("gave", "p1", to="p0", items={"fish": 2}), "p0", NAMES, {}, 0.0, set())
    kinds = {(k, about) for k, about, *_ in out}
    assert ("gratitude", "p1") in kinds and ("affection", "p1") in kinds
    assert "Denel gave me 2 fish" in out[0][2]


def test_appraisal_depends_on_who_i_am_and_what_i_had():
    first = appraise(ev("crafted", "p0", item="basket"), "p0", NAMES, {}, 0.0, set())
    again = appraise(ev("crafted", "p0", item="basket"), "p0", NAMES, {}, 0.0, {"basket"})
    assert first[0][3] > again[0][3] and "my first basket" in first[0][2]
    # grief is deeper for someone I trusted
    close = appraise(ev("died", "p1", cause="starvation"), "p0", NAMES, {"p1": 0.9}, 0.0, set())[0][3]
    far = appraise(ev("died", "p1", cause="starvation"), "p0", NAMES, {"p1": 0.3}, 0.0, set())[0][3]
    assert close > far
    # someone else's events don't move me unless I'm involved
    assert appraise(ev("crafted", "p1", item="basket"), "p0", NAMES, {}, 0.0, set()) == []


def test_personality_sharpens_feelings():
    cautious, bold = Feelings(mult=feeling_multipliers(["cautious"])), Feelings(mult=feeling_multipliers([]))
    for f in (cautious, bold):
        f.feel("fear", "wolf", "a wolf attacked me", 0.5, 0)
    assert cautious.active[0].intensity > bold.active[0].intensity


def test_feelings_merge_fade_and_grief_outlasts_joy():
    f = Feelings()
    f.feel("joy", None, "the trade went through", 0.6, 0)
    f.feel("grief", "p1", "Denel died", 0.6, 0)
    f.feel("joy", None, "I finally ate", 0.3, 1)
    assert len(f.active) == 2 and f.active[0].cause == "I finally ate" and f.active[0].intensity > 0.6
    for _ in range(60):                                          # joy: 12-turn half-life; grief: 150
        f.fade()
    left = {e.kind for e in f.active}
    assert "grief" in left and "joy" not in left
    assert EMOTIONS["grief"][1] > EMOTIONS["joy"][1]


def test_feelings_colour_the_mood_and_are_capped():
    f = Feelings()
    f.feel("grief", "p1", "Denel died", 0.9, 0)
    assert f.net() < -0.5
    for i in range(20):
        f.feel("joy", f"thing{i}", "x", 0.5, 0)
    assert len(f.active) <= 10


def test_situations_bring_loneliness_and_worry():
    f = Feelings()
    obs = {"self": {"inventory": {}, "satiety": 1, "max_satiety": 10}, "people_nearby": [], "catalog": {"food": {"berries": 2}},
           "animals_nearby": [], "world": {"day_length": 10}, "turn": 30}
    out = []
    for _ in range(20):
        out = situation(obs, f, hunger=0.9, now=30)
    kinds = {k for k, *_ in out}
    assert {"loneliness", "worry"} <= kinds
    assert any("haven't seen anyone" in c for _, _, c, _ in out)


def run(turns=200, seed=1):
    w = World.from_file(ROOT / "worlds" / "realm-pair.json", seed=seed)
    minds = build_minds(w, "rule")
    for _ in range(turns):
        step(w, minds)
    return w, minds


def test_people_in_a_run_feel_things_and_it_shows_in_their_state_and_prompts():
    w, minds = run()
    felt = [m for m in minds.values() if m.feelings.active]
    assert felt
    m = felt[0]
    st = m.state()
    assert st["emotions"] and {"kind", "about", "cause", "intensity"} <= set(st["emotions"][0])
    obs = w.observe(m.person_id)
    assert f"{w.people[m.person_id].name} feels " in build_plan_prompt(obs, m)
    assert "How " in build_journal_prompt(obs, m) and " feels tonight: " in build_journal_prompt(obs, m)
    again = pickle.loads(pickle.dumps(m))                         # checkpoints keep feelings
    assert [e.kind for e in again.feelings.active] == [e.kind for e in m.feelings.active]


def test_a_broken_promise_angers():
    _, minds = run(turns=5)
    m = next(iter(minds.values()))
    other = next(pid for pid in minds if pid != m.person_id)
    m.promises.append({"id": 9, "by": other, "to": m.person_id, "text": "I'll bring you fish", "turn": 1, "status": "open"})
    m.judge_promise(9, kept=False)
    anger = [e for e in m.feelings.active if e.kind == "anger"]
    assert anger and anger[0].about == other and "broke their promise" in anger[0].cause


def test_emotions_reach_the_viewer():
    page = (ROOT / "viewer" / "world3d.html").read_text()
    assert "function mindTab(" in page and 'data-tab="mind"' in page and "m.emotions" in page
    replay = (ROOT / "civsim" / "sim" / "replay.py").read_text()
    assert '"promises", "emotions"' in replay
