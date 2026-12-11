"""K3 of docs/creation-plan.md: art that moves people, carries beliefs and spreads motifs."""
import json

from civsim.mind.conversation import book
from civsim.mind.mind import Mind
from civsim.protocol.actions import Action
from civsim.world import art as A
from civsim.world.gen import generate
from civsim.world.world import World


def world():
    spec = json.loads(json.dumps(generate(seed=3, width=48, height=36, founders=4, bands=2, create=True, hunger=False)))
    return World(spec, seed=1)


def act(w, actions):
    for q in w.living_ids():
        w.submit(q, actions.get(q, Action("wait")))
    return w.resolve_turn()


def test_every_band_has_three_motifs_of_its_own():
    assert all(len(set(A.band_motifs(b))) == 3 for b in range(8))
    assert A.band_motifs(0) != A.band_motifs(1)


def test_a_carving_stays_moves_those_who_find_it_and_carries_its_belief():
    w = world()
    a, b = sorted(w.people)[:2]
    pa, pb = w.people[a], w.people[b]
    pa.add("stone", 2)
    for q in w.people.values():                                  # everyone else out of sight
        if q.id != a:
            q.pos = (pa.pos[0] + 10 if pa.pos[0] < 30 else pa.pos[0] - 10, pa.pos[1])
    motif = A.motifs(w, pa)[0]
    assert w.validate(pa, Action("art", {"kind": "painting", "title": "x", "about": "y", "materials": {"stone": 1}}))
    act(w, {a: Action("art", {"kind": "carving", "title": "The Long Winter", "about": "the year we nearly froze",
                              "belief": "The cold remembers the careless", "motif": motif, "materials": {"stone": 1}})})
    work = next(iter(w.artworks.values()))
    assert work["pos"] == list(pa.pos) and w.snapshot()["artworks"][work["id"]]["seen"] == 1
    mind = Mind(person_id=b, backend=None, traits=pb.traits)
    pb.pos = pa.pos
    events = act(w, {})
    seen = [e for e in events if e["kind"] == "art_seen" and e["actor"] == b]
    assert seen and motif in pb.__dict__["motifs"]
    mind.perceive(w.observe(b))
    assert any(h["text"] == "The cold remembers the careless" for h in book(mind)["heard"])
    assert any(e.kind == "awe" for e in mind.feelings.active)


def test_songs_are_performed_for_those_nearby_and_jewellery_is_given():
    w = world()
    a, b = sorted(w.people)[:2]
    w.people[b].pos = w.people[a].pos
    act(w, {a: Action("art", {"kind": "song", "title": "River Song", "about": "the river"})})
    song = next(k for k, v in w.artworks.items() if v["kind"] == "song")
    events = act(w, {a: Action("perform", {"work": song})})
    assert any(e["kind"] == "art_seen" and e["actor"] == b for e in events)
    w.people[a].add("obsidian", 1)
    act(w, {a: Action("art", {"kind": "jewellery", "title": "Black Star", "about": "a gift", "materials": {"obsidian": 1}})})
    jid = next(k for k, v in w.artworks.items() if v["kind"] == "jewellery")
    assert w.people[a].count(jid) == 1
    act(w, {a: Action("give", {"to": b, "items": {jid: 1}})})
    assert w.people[b].count(jid) == 1


def test_rule_minds_make_art_in_a_creative_world():
    from civsim.sim.runner import build_minds, run
    w = world()
    w.spec["monuments"] = False
    for p in w.people.values():
        p.traits = ["curious", "social"]
    run(w, build_minds(w, "rule"), 500)
    assert w.artworks
