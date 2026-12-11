"""M22: inherited looks, cosmetic genes that drift neutrally on their own random streams."""
import json
import pickle
import random


from civsim.body.person import Person
from civsim.evo import looks as L
from civsim.sim.log import TurnLogger
from civsim.sim.replay import build_replay
from civsim.sim.runner import build_minds, run
from civsim.world import lifecycle
from civsim.world.world import World
from tests.conftest import PROTO

from tests.conftest import EVO


def test_founders_get_looks_without_touching_world_rng():
    w = World.from_file(PROTO, seed=4)
    assert w.rng.getstate() == random.Random(4).getstate()
    for p in w.people.values():
        assert set(p.looks) == set(L.LOOK_GENES)
        for g, (lo, hi) in L.LOOK_GENES.items():
            assert lo <= p.looks[g] <= hi
    again = World.from_file(PROTO, seed=4)
    assert {k: p.looks for k, p in again.people.items()} == {k: p.looks for k, p in w.people.items()}
    other = World.from_file(PROTO, seed=5)
    assert other.people["ada"].looks != w.people["ada"].looks


def test_founders_vary_around_one_band_look_and_given_looks_are_kept():
    spec = json.loads(PROTO.read_text())
    spec["people"][0]["looks"] = {"skin": 0.2, "height": 5}
    looks = L.founders(spec, 9)
    assert looks["ada"]["skin"] == 0.2 and looks["ada"]["height"] == 1.12      # clamped
    band = L.band_look(9)
    for pid in ("bram", "cleo"):
        assert abs(looks[pid]["skin"] - band["skin"]) < 0.35


def test_children_take_each_gene_from_a_parent(monkeypatch):
    monkeypatch.setattr(L, "MUTATION_RATE", 0.0)
    monkeypatch.setattr(L, "HEAD_MUTATION", 0.0)
    a, b = L.band_look(1), L.band_look(2)
    for i in range(20):
        kid = L.child(a, b, 7, f"c{i}")
        assert all(kid[g] in (a[g], b[g]) for g in L.LOOK_GENES)
    assert L.child(a, b, 7, "c1") == L.child(a, b, 7, "c1")


def test_births_use_their_own_stream(monkeypatch):
    def born_world(patch):
        w = World.from_file(EVO, seed=2)
        if patch:
            monkeypatch.setattr(lifecycle.looks, "child", lambda *a, **k: {})
        a, b = [w.people[p] for p in sorted(w.people)[:2]]
        kid = lifecycle.birth(w, a, b)
        monkeypatch.undo()
        return w.rng.getstate(), kid
    s1, kid = born_world(False)
    s2, _ = born_world(True)
    assert s1 == s2                         # looks drew nothing from world.rng
    assert set(kid.looks) == set(L.LOOK_GENES)


def test_looks_stay_out_of_the_state_and_survive_checkpoints():
    w = World.from_file(PROTO, seed=1)
    assert "looks" not in w.people["ada"].to_dict()
    w2 = pickle.loads(pickle.dumps(w))
    assert w2.people["ada"].looks == w.people["ada"].looks
    assert Person(id="x", name="X", pos=(0, 0)).looks is None


def test_distance_and_shown():
    a = L.band_look(3)
    assert L.distance(a, a) == 0
    b = dict(a, hair_hue=(a["hair_hue"] + 0.98) % 1)
    assert L.distance(a, b) < 0.02                          # hue wraps around
    c = dict(a, skin=1 - a["skin"], head=(a["head"] + 0.5) % 1)
    assert L.distance(a, c) == L.distance(c, a) > 0.1
    fast, slow = L.shown(a, {"metabolism": 1.6}), L.shown(a, {"metabolism": 0.6})
    assert fast["build"] < a["build"] < slow["build"]


def test_kinship_report_finds_family_resemblance():
    people = {}
    for i in range(30):
        people[f"f{i}"] = Person(id=f"f{i}", name=f"F{i}", pos=(0, 0), looks=L.band_look(100 + i))
    for i in range(0, 30, 2):
        a, b = people[f"f{i}"], people[f"f{i + 1}"]
        for k in range(2):
            cid = f"k{i}_{k}"
            people[cid] = Person(id=cid, name=cid, pos=(0, 0), parents=(a.id, b.id),
                                 looks=L.child(a.looks, b.looks, 1, cid))
    r = L.kinship_report(people)
    assert r["parent_child"] < r["unrelated"] and r["siblings"] < r["unrelated"]
    assert r["pairs"]["parent_child"] == 60 and r["pairs"]["siblings"] == 15


def test_replay_carries_looks_and_ages(tmp_path):
    w = World.from_file(EVO, seed=2)
    minds = build_minds(w, "rule")
    log = tmp_path / "evo.jsonl"
    with TurnLogger(log, light_every=10) as lg:
        lg.header(w, {pid: "rule" for pid in minds})
        run(w, minds, 400, lg)
        lg.footer(w)
    r = build_replay(log)
    founder = r["people"][sorted(w.spec["people"], key=lambda p: p["id"])[0]["id"]]
    assert set(founder["looks"]) == set(L.LOOK_GENES) and founder["lifespan"] > founder["adult_age"] > 0
    kids = [pid for pid, p in w.people.items() if p.parents]
    assert kids, "expected births in 400 turns"
    shown = r["people"][kids[0]]["looks"]
    person = w.people[kids[0]]
    assert shown == L.shown(person.looks, person.genome)
