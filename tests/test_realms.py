"""R1-R4 of docs/realms-plan.md: peoples, ruins and old roads, lighter frames, the realms world."""
import json
from pathlib import Path

import pytest

from civsim.world.gen import PEOPLES, generate
from civsim.world.world import World

ROOT = Path(__file__).resolve().parents[1]
REALMS = ROOT / "worlds" / "realms.json"


@pytest.fixture(scope="module")
def spec():
    return json.loads(json.dumps(generate(seed=5, width=160, height=120, founders=5, bands=4, geo=True, create=True,
                                          hunger=False, magic=True, fire=True, arcana=True, peoples=True, chunked=True)))


def test_each_band_is_a_people_shaped_by_its_land(spec):
    ps = spec["peoples"]
    assert len(ps) == 4 and len({p["kind"] for p in ps.values()}) == 4          # different kinds while there are kinds
    for b, p in ps.items():
        assert p["kind"] in PEOPLES and p["name"] and p["character"] and spec["arcana"]["leaning"][b] == p["lode"]
        band = [q for q in spec["people"] if str(q.get("band")) == b]
        assert all(f"one of the {p['kind']}" in q["traits"] for q in band)
        assert all(set(r for r in PEOPLES[p["kind"]]["knows"] if r in spec["recipes"]) <= set(q["known_recipes"]) for q in band)


def test_a_people_leans_values_and_magic(spec):
    from civsim.mind.beliefs import seed_values
    assert seed_values(["one of the steppe riders"])["freedom"] > seed_values([])["freedom"]
    w = World(json.loads(json.dumps(spec)), seed=1)
    p = w.people[sorted(w.people)[0]]
    o = w.observe(p.id)
    assert o["self"]["people"]["kind"] == spec["peoples"][str(spec["people"][0]["band"])]["kind"]
    from civsim.mind.llm.plan_prompt import build_plan_prompt
    from civsim.mind.mind import Mind
    from civsim.mind.backends.rule_bot import RuleBackend
    m = Mind(person_id=p.id, backend=RuleBackend(seed=1))
    m.perceive(o)
    assert "You are one of the " in build_plan_prompt(o, m)


def test_ruins_have_lore_and_old_roads_join_them(spec):
    ruins = [l for l in spec["landmarks"] if l["kind"] == "ruins"]
    assert len(ruins) >= 4 and all(l["lore"] and l["about"] for l in ruins)
    assert len({l["id"] for l in spec["landmarks"]}) == len(spec["landmarks"])              # ids stay unique
    w = World(json.loads(json.dumps(spec)), seed=1)
    from civsim.world import landmarks, works
    assert works.is_road(w, tuple(spec["old_roads"][0])) and len(spec["old_roads"]) > 20
    assert ":" in landmarks.describe(ruins[0])                                              # minds hear the lore


def test_without_peoples_nothing_changes():
    a = generate(seed=5, width=160, height=120, founders=5, bands=4, geo=True, create=True, chunked=True)
    assert "peoples" not in a and "old_roads" not in a and not any(l["kind"] == "ruins" for l in a["landmarks"])


def test_frames_leave_out_what_did_not_change(tmp_path):
    from civsim.sim.replay import FrameBuilder, fill_forward
    from civsim.sim.log import compact_state
    from civsim.sim.runner import build_minds, run
    w = World(json.loads(json.dumps(generate(seed=3, width=48, height=36, founders=4, geo=True, create=True,
                                                hunger=False))), seed=1)
    minds = build_minds(w, "rule")
    fb = FrameBuilder(w.spec, w.seed, w.snapshot(), {})
    last = {}
    w.__dict__.setdefault("designs", {})["d:1"] = {"id": "d:1", "name": "x", "form": "tool", "by": sorted(w.people)[0],
                                                   "traits": {}, "turn": 0, "version": 1}
    for _ in range(6):
        run(w, minds, 1)
        fb.add({"turn": w.turn, "events": [], "actions": {}, "minds": {p: m.state() for p, m in minds.items()},
                "state": compact_state(w.snapshot(), last)})
    assert "designs" in fb.frames[0] and "designs" not in fb.frames[-1]
    full = fill_forward([dict(f, minds=dict(f["minds"])) for f in fb.frames])
    assert full[-1]["designs"]["d:1"]["name"] == "x" and set(full[-1]["minds"]) == set(full[-1]["people"])
    sizes = [len(json.dumps(f)) for f in fb.frames]
    assert sizes[-1] < sizes[0]


@pytest.mark.skipif(not REALMS.exists(), reason="worlds/realms.json not generated")
def test_the_realms_world():
    d = json.loads(REALMS.read_text())
    c = d["chunks"]
    assert (c["width"], c["height"]) == (1024, 768) and c["lazy"] and c["active_margin"] == 0
    assert len(d["peoples"]) == 8 and len(d["people"]) == 72 and d["arcana"]["nodes"]
    assert sum(1 for l in d["landmarks"] if l["kind"] == "ruins") >= 20 and d["old_roads"]
    assert d["body"]["hunger"] is False and d["designs"] and d["monuments"] and d["works"] and d["magic"]
    assert "map" not in d and REALMS.stat().st_size < 2_000_000


def test_a_new_settlement_is_a_place_others_hear_of_and_travel_to(spec):
    from civsim.world import landmarks, works
    from civsim.world.building import Building
    w = World(json.loads(json.dumps(spec)), seed=1)
    founder = w.people[next(p["id"] for p in spec["people"] if p.get("band") == 0)]
    for i, pos in enumerate(sorted(w.grid.within(founder.pos, 2, w.width, w.height))[:6]):
        b = Building(id=w.next_id("b"), type="hut", owner_id=founder.id, pos=pos, built_turn=i)
        w.buildings[b.id] = b
    w.turn = 10
    works.tick(w)
    lm = next(l for l in w.spec["landmarks"] if l["kind"] == "settlement")
    assert lm["built_by"] == 0 and "home of the" in landmarks.describe(lm)
    others = [p for p in w.people.values() if landmarks.band(w, p.id) != 0]
    assert any(lm["id"] in landmarks.places(p) for p in others)                  # word reached another people
    o = w.observe(others[0].id) if lm["id"] in landmarks.places(others[0]) else None
    if o:
        assert o["self"]["places"][lm["id"]]["built_by"] == 0


def test_barrows_keep_their_kings_things_for_whoever_comes_first():
    from civsim.world import arcana, landmarks
    s = json.loads(json.dumps(generate(seed=1, width=200, height=150, founders=4, bands=3, geo=True, create=True,
                                       hunger=False, magic=True, arcana=True, peoples=True, chunked=True)))
    barrows = [l for l in s["landmarks"] if l.get("hoard")]
    if not barrows:
        pytest.skip("no barrow with a hoard in this world")
    lm = barrows[0]
    assert lm["about"] == "barrow" and lm["hoard"]["lode"] in arcana.LODES and "still lies there" in landmarks.describe(lm)
    w = World(s, seed=1)
    p = w.people[sorted(w.people)[0]]
    p.pos = tuple(lm["pos"])
    w.turn = 5
    arcana._hoards(w)
    hid = next(k for k in p.inventory if k.startswith("h:"))
    assert arcana.heirlooms(w)[hid]["name"] == lm["hoard"]["name"] and arcana.level(w, p, lm["hoard"]["lode"]) == 1
    q = w.people[sorted(w.people)[1]]
    q.pos = tuple(lm["pos"])
    arcana._hoards(w)
    assert not any(k.startswith("h:") for k in q.inventory)                        # only once
