"""Maps: a book of the places its maker has seen; reading it makes them known."""
import json

from civsim.protocol.actions import Action
from civsim.sim.chronicle import Chronicle
from civsim.world import landmarks, writing
from civsim.world.gen import generate
from civsim.world.world import World


def test_a_map_carries_seen_places_to_its_reader():
    w = World(json.loads(json.dumps(generate(seed=3, width=96, height=72, founders=4, bands=2, geo=True, peoples=True, create=True))), seed=1)
    a, b = sorted(w.living_ids())[:2]
    pa, pb = w.people[a], w.people[b]
    lms = w.spec["landmarks"][:5]
    assert w.validate(pa, Action("write", {"title": "Map", "text": "where I've been", "kind": "map"})) is not None
    for lm in lms:
        landmarks.places(pa)[lm["id"]] = {"seen": True, "name": "Here" if lm is lms[0] else None}
    pa.add("reeds", 2)
    pa.add("berries", 1)
    w.submit(a, Action("write", {"title": "Map", "text": "where I've been", "kind": "map"}))
    w.resolve_turn()
    bid = next(k for k in pa.inventory if k.startswith("b:"))
    book = writing.books(w)[bid]
    assert book["kind"] == "map" and {p["landmark"] for p in book["places"]} == {lm["id"] for lm in lms}
    pa.remove(bid, 1)
    pb.add(bid, 1)
    w.submit(b, Action("read", {"book": bid}))
    w.resolve_turn()
    mine = landmarks.places(pb)
    assert all(lm["id"] in mine and not mine[lm["id"]]["seen"] for lm in lms)
    assert mine[lms[0]["id"]]["name"] == "Here"
    ev = next(e for e in w.last_events[b] if e["kind"] == "read")
    assert len(ev["data"]["charted"]) == 5
    assert "first map" in Chronicle().describe(w, {"kind": "wrote", "actor": a, "data": {"kind": "map", "title": "Map"}})


def test_songs_nobody_sings_are_forgotten_in_long_runs():
    from civsim.world import art
    w = World(json.loads(json.dumps(generate(seed=3, width=48, height=36, founders=4, bands=2, geo=True, create=True))), seed=1)
    pid = sorted(w.living_ids())[0]
    art.works(w)["a:1"] = {"id": "a:1", "kind": "song", "title": "Old Song", "about": "x", "belief": None, "motif": "m",
                           "by": pid, "band": 0, "turn": 0, "materials": {}, "pos": None, "seen_by": [pid]}
    art.works(w)["a:2"] = dict(art.works(w)["a:1"], id="a:2", title="Sung Song", performed=900)
    w.people[pid].__dict__.setdefault("art_known", set()).update({"a:1", "a:2"})
    w.turn = 1000
    art.fade(w, days=10)
    assert "a:1" not in art.works(w) and "a:2" in art.works(w)
    assert "a:1" not in w.people[pid].__dict__["art_known"]
