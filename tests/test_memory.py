"""Milestone 4: memory stores, sleep, recall, interests, habituation."""
from civsim.mind.backends.decisions_bot import DecisionsBackend
from civsim.mind.backends.rule_bot import RuleBackend
from civsim.mind.experience import Habituation, Interests, encode_event
from civsim.mind.llm.prompt import render
from civsim.mind.memory import MemoryConfig, MemoryStore
from civsim.mind.mind import Mind
from civsim.protocol.actions import Action
from civsim.sim.runner import build_minds, step
from civsim.world.world import World
from tests.conftest import PROTO, act, turn


def _store(**cfg):
    return MemoryStore(config=MemoryConfig(**cfg))


# ---------------------------------------------------------------- store

def test_full_store_admits_only_stronger_memories():
    s = _store(recent_base=3, recent_min=3)
    for i in range(3):
        assert s.add_recent(s.new(f"weak {i}", 0, f"k{i}", 0.2), 0)
    assert not s.add_recent(s.new("weaker", 0, "x", 0.1), 0)
    assert s.add_recent(s.new("strong", 0, "y", 0.9), 0)
    texts = [m.text for m in s.recent]
    assert "strong" in texts and "weaker" not in texts and len(texts) == 3


def test_recent_store_shrinks_when_worn_out():
    s = _store(recent_base=12, recent_min=4)
    assert s.recent_cap(1.0) == 12 and s.recent_cap(0.0) == 6
    for i in range(12):
        s.add_recent(s.new(f"m{i}", 0, f"k{i}", 0.1 + i / 100), 0, 1.0)
    s.add_recent(s.new("late", 0, "late", 0.9), 0, 0.0)     # exhausted: store trims itself
    assert len(s.recent) == 6 and any(m.text == "late" for m in s.recent)


def test_kept_capacity_grows_with_days_lived():
    s = _store(kept_base=8, kept_max=12, kept_growth_days=3)
    caps = []
    for _ in range(20):
        caps.append(s.kept_cap())
        s.sleep(0)
    assert caps[0] == 8 and caps[-1] == 12 and caps == sorted(caps)


def test_sleep_merges_promotes_and_does_not_double_count():
    s = _store(carry_over=2)
    for t in range(5):
        s.add_recent(s.new("I ate some berries.", t, "ate", 0.3, tags=("berries",)), t)
    s.add_recent(s.new("I built my first hut.", 5, "built", 0.9, tags=("hut",)), 5)
    report = s.sleep(10)
    assert report["promoted"] == 2
    ate = next(m for m in s.kept if m.kind == "ate")
    assert ate.count == 5 and ate.text == "I ate some berries." and "4 more times" in ate.render()
    assert all(m.kind not in ("ate", "built") for m in s.recent)   # consolidated memories aren't carried
    for _ in range(3):
        s.sleep(20)
    assert next(m for m in s.kept if m.kind == "ate").count == 5   # nightly sleeps don't inflate counts


def test_repetition_does_not_beat_a_milestone():
    s = _store()
    for t in range(40):
        s.add_recent(s.new("I gathered 1 berries.", t, "gathered", 0.12, tags=("berries",)), t)
        if t % 10 == 9:
            s.sleep(t)
    s.add_recent(s.new("I built my first hut.", 40, "built", 0.85, tags=("hut",)), 40)
    s.sleep(41)
    assert s.strongest(1)[0].kind == "built"


def test_unrehearsed_memories_fade():
    s = _store()
    s.add_recent(s.new("I met Bram.", 0, "met", 0.5, tags=("bram",)), 0)
    s.sleep(1)
    before = s.kept[0].strength
    for _ in range(10):
        s.sleep(1)
    assert s.kept[0].strength < before


def test_recall_resurfaces_matching_memories_once_per_day():
    s = _store()
    s.add_recent(s.new("Bram taught me fire.", 0, "learned", 0.8, tags=("bram", "fire")), 0)
    s.add_recent(s.new("I found stone.", 0, "found", 0.4, tags=("stone",)), 0)
    got = s.recall(5, {"bram"}, k=1)
    assert got[0].text == "Bram taught me fire." and got[0].resurfaced == 1
    s.recall(6, {"bram"}, k=1)
    assert got[0].resurfaced == 1                  # once per day
    s.sleep(9)
    s.recall(12, {"bram"}, k=1)
    assert s.kept[0].resurfaced == 2 or any(m.resurfaced == 2 for m in s.kept)


# ---------------------------------------------------------------- encoding

def test_encoding_firsts_and_teaching():
    names = {"bram": "Bram"}
    e = {"kind": "crafted", "actor": "ada", "data": {"item": "stone_axe"}, "involves": []}
    first = encode_event(e, "ada", names, made_before=set())
    again = encode_event(e, "ada", names, made_before={"stone_axe"})
    assert "first" in first.text and first.salience > again.salience
    learned = encode_event({"kind": "learned_recipe", "actor": "ada", "data": {"recipe": "fire", "from": "bram"},
                            "involves": ["bram"]}, "ada", names)
    assert learned.text == "Bram taught me how to make a fire." and "bram" in learned.tags
    assert encode_event({"kind": "moved", "actor": "ada", "data": {}, "involves": []}, "ada", names) is None


def test_hunger_makes_eating_memorable():
    e = {"kind": "ate", "actor": "ada", "data": {"item": "berries"}, "involves": []}
    assert encode_event(e, "ada", {}, hunger_before=0.9).salience > 3 * encode_event(e, "ada", {}, hunger_before=0.2).salience


# ---------------------------------------------------------------- interests & boredom

def _trade_event(ok=True):
    kind = "trade_completed" if ok else "trade_declined"
    return {"kind": kind, "actor": "bram", "involves": ["ada"],
            "data": {"from": "ada", "to": "bram", "give": {"wood": 1}, "want": {"stone": 1}}}


def test_successful_trades_make_a_trader():
    i = Interests()
    for _ in range(8):
        i.update([_trade_event()], "ada")
    assert i.affinity["trading"] > 0.5
    assert i.drive_multipliers()["social"] > 1.25
    assert "trading" in i.describe()[0]


def test_failed_trades_sour_it():
    i = Interests()
    for _ in range(10):
        i.update([_trade_event(ok=False)], "ada")
    assert i.affinity["trading"] < -0.3 and i.drive_multipliers()["social"] < 1.0


def test_everyday_outcomes_move_interests_slowly():
    i = Interests()
    for _ in range(10):
        i.update([], "ada", new_tiles=1)
    assert i.affinity["exploring"] < 0.25


def test_repetition_breeds_boredom():
    h = Habituation()
    for _ in range(8):
        h.record(Action("move", {"dir": "n"}), good_outcome=False)
    assert h.boredom > 0.8 and h.top == "move:dir=n"
    assert h.novelty(0) < 0.6
    h2 = Habituation()
    for i in range(8):
        h2.record(Action("move", {"dir": "nsew"[i % 4]}), good_outcome=False)
    assert h2.boredom == 0.0


# ---------------------------------------------------------------- mind integration

def test_minds_sleep_every_day_and_memory_stays_bounded():
    world = World.from_file(PROTO, seed=1)
    minds = build_minds(world, "rule")
    for _ in range(300):
        step(world, minds)
        for m in minds.values():
            assert len(m.memory.recent) <= m.memory.config.recent_base
            assert len(m.memory.kept) <= m.memory.kept_cap()
    for m in minds.values():
        assert m.memory.days == 29          # nights at turns 10, 20, ... 290 (seen at the next observation)
        assert m.memory.kept


def test_learning_a_recipe_is_remembered(world):
    world.people["bram"].pos = (2, 2)
    m = Mind("bram", RuleBackend(0), traits=world.people["bram"].traits)
    turn(world, {"ada": act("talk", to="bram", topic="stone_axe")})
    m.perceive(world.observe("bram"))
    assert any(x.text == "Ada taught me how to make a stone_axe." for x in m.memory.recent)


def test_deaths_are_remembered_by_others(world):
    world.people["ada"].satiety, world.people["ada"].health = 0, 1
    turn(world, {})
    m = Mind("cleo", RuleBackend(0), traits=[])
    m.names["ada"] = "Ada"
    m.perceive(world.observe("cleo"))
    assert any(x.kind == "death" for x in m.memory.recent)


def test_prompt_includes_memories_and_interests(world):
    m = Mind("ada", DecisionsBackend(0, client=None), traits=world.people["ada"].traits)
    m.perceive(world.observe("ada"))
    m.memory.add_recent(m.memory.new("Cleo taught me how to make a fire.", 0, "learned", 0.9, tags=("cleo", "berries")), 0)
    m.interests.affinity["crafting"] = 0.6
    m.recalled = m.memory.recall(1, {"berries"})
    text = render(world.observe("ada"), m)
    assert "Memories that come to mind" in text and "Cleo taught me" in text
    assert "has come to enjoy crafting" in text


class Rater:
    def __init__(self):
        from civsim.mind.llm.fake import FakeDecisionsClient
        self.usage = FakeDecisionsClient().usage
        self.last = None

    def create(self, input, questions):
        self.last = questions
        crit = questions["action"]["criteria"]
        probs = {k: (1.0 if k == "rest" else 0.0) for k in crit}
        answers = {"action": {"type": "choice", "choice": "rest", "probabilities": probs, "confidence": 1.0}}
        for k in questions:
            if k.startswith("mem_"):
                answers[k] = {"type": "score", "score": 4.0}
        return {"answers": answers}


def test_decisions_rates_new_memories(world):
    rater = Rater()
    world.people["bram"].pos = (2, 2)
    m = Mind("bram", DecisionsBackend(0, client=rater, temperature=0), traits=[])
    turn(world, {"ada": act("talk", to="bram", topic="stone_axe")})
    m.decide(world.observe("bram"))
    rated = [k for k in rater.last if k.startswith("mem_")]
    assert rated
    learned = next(x for x in m.memory.recent if x.kind == "learned")
    baseline = Mind("bram", RuleBackend(0), traits=[])
    world2 = World.from_file(PROTO)
    world2.people["bram"].pos = (2, 2)
    turn(world2, {"ada": act("talk", to="bram", topic="stone_axe")})
    baseline.perceive(world2.observe("bram"))
    rule_only = next(x for x in baseline.memory.recent if x.kind == "learned").strength
    assert learned.strength > rule_only + 0.1          # "unforgettable" rating pulled it up
    assert m.backend.stats["memories_rated"] >= 1
