"""Regression tests for the code-review findings on PRs #1-#9."""
import json
import math

from civsim.evo import search
from civsim.evo.worldgen import WORLD_DEFAULT, generate
from civsim.mind.backends.decisions_bot import DecisionsBackend
from civsim.mind.backends.rule_bot import RuleBackend
from civsim.mind.llm.fake import FakeDecisionsClient
from civsim.mind.memory import MemoryStore
from civsim.mind.mind import Mind
from civsim.mind.social import bundle_value, value_of
from civsim.sim import compare
from civsim.sim.log import TurnLogger
from civsim.sim.replay import build_replay
from civsim.sim.runner import LLMOptions, build_minds, llm_usage, run, step
from civsim.world.world import World
from tests.conftest import PROTO, act, turn


def _mind(world, pid, backend=None):
    return Mind(pid, backend or RuleBackend(0), traits=world.people[pid].traits)


# PR 1
def test_exhausted_and_starving_person_eats_instead_of_resting(world):
    ada = world.people["ada"]
    ada.energy, ada.satiety, ada.health = 1, 0, 1
    ada.add("berries", 1)
    a = _mind(world, "ada").decide(world.observe("ada"))
    assert (a.type, a.params) == ("eat", {"item": "berries"})
    world.submit("ada", a)
    world.resolve_turn()
    assert ada.alive


def test_a_rejected_lesson_is_retried(world):
    bram = world.people["bram"]
    bram.pos = (5, 5)                                    # next to Cleo at (6, 5)
    m = _mind(world, "cleo")
    m.perceive(world.observe("cleo"))
    m.drives.values.update(social=1.0, curiosity=0, ambition=0)
    lesson = RuleBackend(0)._social(world.observe("cleo"), m)
    assert lesson.params["topic"] and m.taught.get("bram", set()) == set()
    turn(world, {"cleo": lesson, "bram": act("move", dir="w")})    # Bram walks away first: rejected
    assert lesson.params["topic"] not in bram.known_recipes
    bram.pos = (5, 5)
    m.perceive(world.observe("cleo"))
    again = RuleBackend(0)._social(world.observe("cleo"), m)
    assert again.params["topic"] == lesson.params["topic"]
    turn(world, {"cleo": again})
    m.perceive(world.observe("cleo"))
    assert lesson.params["topic"] in m.taught["bram"]


# PR 2
class Shaped:
    usage = FakeDecisionsClient().usage

    def __init__(self, action, feeling=None):
        self.action, self.feeling = action, feeling

    def create(self, input, questions):
        crit = list(questions["action"]["criteria"])
        a = dict(self.action)
        if a.get("probabilities") == "uniform":
            a["probabilities"] = {k: 1 / len(crit) for k in crit}
        if a.get("probabilities") == "nan":
            a["probabilities"] = {k: float("nan") for k in crit}
        return {"answers": {"action": a, "feeling": self.feeling}}


def test_malformed_responses_fall_back_to_rules(world):
    world.people["ada"].satiety = 2
    for action in ({"probabilities": "nan"}, {"probabilities": {}}, {"probabilities": None}):
        m = _mind(world, "ada", DecisionsBackend(0, client=Shaped(action)))
        a = m.decide(world.observe("ada"))
        assert a.reason.startswith("fallback") and m.backend.stats["fallbacks"] == 1


def test_bad_confidence_and_feeling_do_not_lose_the_decision(world):
    for feeling in (None, "great", {"score": "high"}, {"score": float("inf")}, [1]):
        client = Shaped({"probabilities": "uniform", "confidence": None, "choice": "rest"}, feeling)
        m = _mind(world, "ada", DecisionsBackend(0, client=client))
        mood = m.mood
        a = m.decide(world.observe("ada"))
        assert a.reason.startswith("chose") and m.backend.stats["calls"] == 1
        assert math.isfinite(m.mood) and abs(m.mood - mood) < 0.2


# PR 3
def test_carried_memories_do_not_strengthen_on_their_own():
    s = MemoryStore()
    for _ in range(2):
        s.add_recent(s.new("I gathered 1 berries.", 0, "gathered", 0.06, tags=("berries",)), 0)
    strengths = []
    for night in range(12):
        s.sleep(10 * (night + 1))
        mem = [m for m in s.recent + s.kept if m.kind == "gathered"]
        strengths.append(mem[0].strength if mem else None)
    assert strengths[0] is not None and strengths[0] <= 0.06 + 0.03 + 1e-9
    assert all(a is None or a <= strengths[0] + 1e-9 for a in strengths)       # never grows unattended
    assert not s.kept


# PR 4
def test_bundles_are_valued_unit_by_unit(world):
    bram = world.people["bram"]
    bram.inventory = {"berries": 5}
    m = _mind(world, "bram")
    obs = world.observe("bram")
    m.goal(obs)
    single = value_of("berries", obs, m, -1)
    three = bundle_value({"berries": 3}, obs, m, -1)
    assert three > 3 * single                           # the third berry comes out of the food reserve
    assert bundle_value({"berries": 1}, obs, m, -1) == single


def test_share_with_non_string_resource_is_rejected_not_raised(world):
    world.people["bram"].pos = (2, 2)
    for bad in ([], {}, 7, None):
        errs, _ = turn(world, {"ada": act("talk", to="bram", share={"resource": bad, "pos": [7, 2]})})
        assert "share" in errs["ada"]


def test_two_tips_about_one_tile_are_both_kept(world):
    world.people["bram"].pos = (2, 2)
    bram = _mind(world, "bram")
    for res in ("wood", "berries"):
        turn(world, {"ada": act("talk", to="bram", share={"resource": res, "pos": [0, 7]})})
        bram.perceive(world.observe("bram"))
    assert bram.seen[(0, 7)]["resources"] == {"wood": 1, "berries": 1}


# PR 5
def test_upkeep_events_count_toward_discovery():
    spec = json.loads(PROTO.read_text())
    spec["recipes"]["bone_charm"] = {"kind": "item", "cost": {"wood": 1}, "discover": {"after": {"starving": 1}}}
    w = World(spec)
    w.people["ada"].satiety, w.people["ada"].health = 0, 5
    turn(w, {})
    assert w.experience["ada"]["starving"] == 1 and "bone_charm" in w.people["ada"].known_recipes


# PR 6
def test_replay_carries_body_maxima(tmp_path):
    spec = json.loads(PROTO.read_text())
    spec["body"].update(max_satiety=20, max_health=10)
    w = World(spec)
    minds = build_minds(w, "rule")
    path = tmp_path / "r.jsonl"
    with TurnLogger(path) as log:
        log.header(w, {})
        run(w, minds, 3, log)
    assert build_replay(path)["meta"]["body"] == {"max_satiety": 20, "max_health": 10, "max_energy": 10, "hunger": True}


# PR 8
def test_archive_page_written_into_a_new_directory(tmp_path, monkeypatch):
    monkeypatch.setattr(search, "map_elites", lambda *a, **k: {"cells": {}, "pop_bins": search.POP_BINS,
                        "know_bins": search.KNOW_BINS, "turns": 1, "seeds": 1, "evaluated": 0})
    out = tmp_path / "new" / "deeper" / "archive.json"
    search.main(["map-elites", "--out", str(out)])
    assert out.exists() and out.with_suffix(".html").exists()


def test_siblings_are_marked_as_kin_and_not_courted():
    w = World(generate(WORLD_DEFAULT, seed=1))
    a, b = w.people["f0"], w.people["f1"]
    a.parents = b.parents = ("x", "y")
    b.pos = a.pos
    obs = w.observe("f0")
    assert next(p for p in obs["people_nearby"] if p["id"] == "f1")["kin"] is True
    m = Mind("f0", RuleBackend(0), traits=[])
    m.perceive(obs)
    m.relations.get("f1").trust = 1.0
    for other in obs["people_nearby"]:
        if other["id"] != "f1":
            m.relations.get(other["id"]).trust = 0.0
    a.satiety = b.satiety = 10
    obs = w.observe("f0")
    obs["self"]["near_hut"] = True
    action = RuleBackend(0)._kin(obs, m)
    assert action is None or action.type != "start_family"


def test_llm_usage_survives_the_death_of_its_mind(world):
    minds = build_minds(world, {"ada": "decisions"}, LLMOptions(fake=True))
    for _ in range(3):
        step(world, minds)
    world.people["ada"].satiety, world.people["ada"].health = 0, 1
    step(world, minds)
    step(world, minds)
    assert "ada" not in minds
    usage = llm_usage(minds)
    assert usage and usage["calls"] >= 3 and usage["input_tokens"] > 0


# PR 9
def test_compare_reads_dotenv_before_building_its_parser(tmp_path, monkeypatch, capsys):
    (tmp_path / ".env").write_text("CIVSIM_LOCAL_MODEL=from-dotenv\n")
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("CIVSIM_LOCAL_MODEL", raising=False)
    seen = {}
    monkeypatch.setattr(compare, "evaluate", lambda b, seeds, turns, args: seen.update(model=args.local_model) or
                        {"deaths": 0, "invalid": 0, "divergence": 0, "trades": 0, "learned": 0, "buildings": 0, "seconds": 0})
    compare.main(["--backends", "rule", "--seeds", "1", "--turns", "1"])
    assert seen["model"] == "from-dotenv"
    monkeypatch.delenv("CIVSIM_LOCAL_MODEL", raising=False)
