"""H1-H3: a band of heroes, spawned by god mode, with a quest log, keeping together, always voiced."""
import json
import pickle
from functools import lru_cache

import pytest

from civsim.protocol.actions import Action
from civsim.world import god, landmarks, party
from civsim.world.gen import generate
from civsim.world.world import World


@lru_cache(maxsize=1)
def _spec():
    return json.dumps(generate(seed=3, width=48, height=36, founders=4, bands=2, geo=True, peoples=True, society=True))


def world():
    return World(json.loads(_spec()), seed=1)


def test_god_brings_a_party_with_roles_and_a_people_of_their_own():
    w = world()
    before = len(w.living_ids())
    assert god.validate(w, {"do": "party", "size": 7}) == "size must be 3 to 5"
    assert god.validate(w, {"do": "party", "size": 4}) is None
    e = god.apply(w, {"do": "party", "size": 4, "name": "the Testers"})
    assert e["kind"] == "party_arrived" and len(w.living_ids()) == before + 4
    st = party.state(w)
    assert st["name"] == "the Testers" and [st["roles"][m] for m in st["members"]] == ["warrior", "scout", "scholar", "mage"]
    assert party.leader(w) == st["members"][0]
    for m in st["members"]:
        p = w.people[m]
        assert landmarks.band(w, m) == st["band"] and p.acquaintances and p.satiety == w.body.max_satiety
        assert w.people[m].born_turn < w.turn                          # grown-ups
    assert w.spec["peoples"][str(st["band"])]["name"] == "the Testers"
    assert "already out there" in god.validate(w, {"do": "party"})
    assert w.snapshot()["party"]["leader"] == st["members"][0]
    pickle.loads(pickle.dumps(w))


def test_the_quest_log_and_who_may_keep_it():
    w = world()
    god.apply(w, {"do": "party", "size": 3})
    hero = party.members(w)[1]
    outsider = next(p for p in w.living_ids() if not party.of(w, p))
    assert "only the heroes" in w.validate(w.people[outsider], Action("quest", {"text": "Rule the world"}))
    assert "no quest to close" in w.validate(w.people[hero], Action("quest", {"done": True}))
    party.apply_quest(w, w.people[hero], {"text": "Find the sea"})
    assert party.state(w)["quest"]["text"] == "Find the sea"
    party.apply_quest(w, w.people[hero], {"done": True, "outcome": "We found it, grey and cold."})
    st = party.state(w)
    assert st["quest"] is None and st["log"][-1]["kind"] == "done" and "grey and cold" in st["log"][-1]["text"]
    view = w.observe(hero)["self"]["party"]
    assert view["role"] == "scout" and not view["you_lead"] and len(view["companions"]) == 2
    assert "party" not in w.observe(outsider)["self"]


def test_when_the_leader_dies_the_next_one_leads():
    w = world()
    god.apply(w, {"do": "party", "size": 3})
    first, second = party.members(w)[:2]
    w.kill(first, "test")
    assert party.leader(w) == second


def test_rule_minds_follow_the_leader_and_the_leader_takes_a_quest():
    from civsim.sim.runner import build_minds, step
    w = world()
    god.apply(w, {"do": "party", "size": 3})
    lead, follower = party.members(w)[:2]
    far = next(t for t in sorted(w.tiles) if w.walkable(t) and w.distance(t, w.people[lead].pos) == 8)
    w.people[follower].pos = far
    minds = build_minds(w, "rule")
    d0 = w.distance(w.people[follower].pos, w.people[lead].pos)
    for _ in range(4):
        step(w, minds)
    assert w.distance(w.people[follower].pos, w.people[lead].pos) < d0
    lm = next(lm for lm in w.spec["landmarks"] if lm["kind"] not in ("peak", "glacier")
              and 3 < w.distance(tuple(lm["pos"]), w.people[lead].pos) <= 50)
    landmarks.places(w.people[lead]).setdefault(lm["id"], {"seen": False, "from": "test", "name": None})
    for p in party.members(w):
        w.people[p].energy = 10
    for _ in range(3):
        step(w, minds)
        if party.state(w)["quest"]:
            break
    assert party.state(w)["quest"] and party.state(w)["quest"]["by"] == lead


def test_heroes_are_always_voiced():
    from civsim.sim.attention import Attention

    class Be:
        def __init__(self):
            self.voiced = False

        def voice(self, on):
            self.voiced = on

    class M:
        def __init__(self):
            self.backend = Be()
    w = world()
    god.apply(w, {"do": "party", "size": 3})
    minds = {pid: M() for pid in w.living_ids()}
    att = Attention(k=0)
    w.turn = 0
    att.update(w, minds)
    assert {p for p, m in minds.items() if m.backend.voiced} == set(party.members(w))


def test_the_planner_knows_the_party_and_the_quest_verb():
    from civsim.mind.llm import plan_prompt as PP
    assert "quest" in PP.VERBS and "done" in PP.BOOL_FIELDS and "band of heroes" in PP.PARTY_DOC


@pytest.mark.parametrize("kind", ["party_arrived", "quest_done"])
def test_the_paper_reports_the_heroes(kind):
    from civsim.sim.gazette import Gazette
    w = world()
    god.apply(w, {"do": "party", "size": 3})
    m = party.members(w)
    data = {"name": "the Wayfarers", "members": m, "roles": party.state(w)["roles"]} if kind == "party_arrived" \
        else {"party": "the Wayfarers", "quest": "Find the sea", "outcome": "Found it."}
    sec, text, weight = Gazette().describe(w, {"kind": kind, "actor": m[0], "data": data})
    assert "Wayfarers" in text and weight >= 4


def test_the_viewer_has_a_party_card_and_a_heroes_power():
    from civsim.sim.replay import VIEWER_3D
    page = VIEWER_3D.read_text()
    assert 'id="partyCard"' in page and "function drawParty" in page and 'data-god="party"' in page
    assert 'e.key !== "y"' in page


def test_a_leader_without_a_quest_is_asked_for_one():
    from civsim.mind.llm import plan_prompt as PP
    import inspect
    src = inspect.getsource(PP)
    assert 'begin your plan with ' in src and "the leader will choose one" in src
