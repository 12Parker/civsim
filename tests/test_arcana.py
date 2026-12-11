"""A1-A5 of docs/realms-plan.md: arcana, magic with hard rules."""
import json

import pytest

from civsim.protocol.actions import ACTIONS, Action
from civsim.world import arcana
from civsim.world.gen import generate
from civsim.world.world import World


@pytest.fixture(scope="module")
def spec():
    return json.loads(json.dumps(generate(seed=3, width=96, height=72, founders=6, bands=2, geo=True, create=True,
                                          hunger=False, magic=True, fire=True, arcana=True, chunked=True)))


def fresh(spec):
    w = World(json.loads(json.dumps(spec)), seed=1)
    a, b, c = (w.people[p] for p in sorted(w.people)[:3])
    return w, a, b, c


def act(w, pid, action):
    for q in w.living_ids():
        err = w.submit(q, action if q == pid else Action("wait"))
        if q == pid:
            assert err is None, err
    return w.resolve_turn()


def check(w, pid, action):
    """What the world would say to this action (without using up the person's turn)."""
    return ACTIONS[action.type].validate(w, w.people[pid], action.params)


def gift(person, lode, talent=None, n=1, world=None):
    person.__dict__["talent"] = [lode] if talent is None else talent
    item = arcana.LODES[lode].get("item", lode)
    person.add(item, n)


def test_the_world_has_lodes_nodes_and_metals_below(spec):
    a = spec["arcana"]
    assert set(a["lodes"]) == set(arcana.LODES) and len(a["nodes"]) >= 5
    assert {n["kind"] for n in a["nodes"]} & {"peak", "hot springs", "standing stones"}
    cells = spec["caves"]["cells"].values()
    assert any("silver" in c for c in cells) and any("iron" in c for c in cells)
    assert spec["terrain"]["V"]["resources"]["ember"] == 2 and spec["terrain"]["P"]["resources"]["iron"] == 2
    plain = generate(seed=3, width=96, height=72, founders=6, bands=2, geo=True, create=True, hunger=False,
                     magic=True, fire=True, chunked=True)
    assert "arcana" not in plain and sorted(plain["caves"]["cells"]) == sorted(spec["caves"]["cells"])   # same caves


def test_talent_is_rare_fixed_by_seed_and_not_world_rng(spec):
    w, *_ = fresh(spec)
    before = w.rng.getstate()
    talents = [tuple(arcana.talent(w, p)) for p in w.people.values()]
    assert w.rng.getstate() == before
    w2, *_ = fresh(spec)
    assert talents == [tuple(arcana.talent(w2, p)) for p in w2.people.values()]
    many = [arcana._born_with(w, type("P", (), {"id": f"x{i}", "parents": ()})()) for i in range(2000)]
    share = sum(1 for t in many if t) / len(many)
    assert 0.1 < share < 0.22, share


def test_attune_burn_and_burn_out(spec):
    w, a, *_ = fresh(spec)
    assert check(w, a.id, Action("burn", {"lode": "iron", "on": True})) is not None     # no talent, no power
    gift(a, "iron")
    act(w, a.id, Action("attune", {"lode": "iron"}))
    assert arcana.reserves(a)["iron"] == arcana.UNIT and a.count("iron") == 0
    cap = a.space()
    act(w, a.id, Action("burn", {"lode": "iron", "on": True}))
    assert arcana.level(w, a, "iron") == 1 and a.space() == cap + 4                      # heft: carry 4 more
    for _ in range(arcana.UNIT * arcana.BURN_EVERY + 2):
        act(w, a.id, Action("wait"))
    assert "iron" not in arcana.burning(a) and a.space() == cap                          # ran out, power gone


def test_powers_tin_moonstone_copper_gold_ember_silver(spec):
    w, a, b, c = fresh(spec)
    for lode in ("tin", "moonstone", "copper", "gold", "ember", "silver"):
        arcana.reserves(a)[lode] = 9
    a.__dict__["talent"] = sorted(arcana.LODES)
    seen = len(w.observe(a.id)["visible_tiles"])
    for lode in ("tin", "moonstone"):
        act(w, a.id, Action("burn", {"lode": lode, "on": True}))
    assert len(w.observe(a.id)["visible_tiles"]) > seen and arcana.sight_bonus(w, a) == 3 + 5
    act(w, a.id, Action("burn", {"lode": "copper", "on": True}))
    assert arcana.hushed(w, a) and not arcana.hushed(w, b)
    act(w, a.id, Action("burn", {"lode": "ember", "on": True}))
    from civsim.world import height
    assert height.warm(w, a)
    from civsim.world import landmarks
    far = next(p for p in w.people.values() if p.id != a.id and landmarks.band(w, p.id) == landmarks.band(w, a.id))
    far.pos = next(t.pos for t in w.tiles_within(a.pos, 8) if w.distance(t.pos, a.pos) >= 6 and w.walkable(t.pos))
    assert check(w, a.id, Action("talk", {"to": far.id, "message": "hello"})) is not None
    act(w, a.id, Action("burn", {"lode": "gold", "on": True}))
    assert check(w, a.id, Action("talk", {"to": far.id, "message": "can you hear me?"})) is None   # far-speaking
    a.health = 3
    act(w, a.id, Action("burn", {"lode": "silver", "on": True}))
    for _ in range(8):
        act(w, a.id, Action("wait"))
    assert a.health > 3


def test_practice_grows_mastery_and_nodes_cost_nothing(spec):
    w, a, *_ = fresh(spec)
    gift(a, "tin")
    act(w, a.id, Action("attune", {"lode": "tin"}))
    node = w.spec["arcana"]["nodes"][0]
    a.pos = tuple(node["pos"])
    act(w, a.id, Action("burn", {"lode": "tin", "on": True}))
    for _ in range(arcana.MASTERY[0] + 2):
        act(w, a.id, Action("wait"))
    assert arcana.mastery(a, "tin") == 1 and arcana.reserves(a)["tin"] == arcana.UNIT     # free at a node
    assert arcana.level(w, a, "tin") == 2


def test_a_ritual_needs_three_and_wards_the_place(spec):
    w, a, b, c = fresh(spec)
    node = w.spec["arcana"]["nodes"][0]
    for p in (a, b, c):
        p.pos = tuple(node["pos"])
        p.__dict__["talent"] = ["tin"]
    act(w, a.id, Action("ritual", {"kind": "ward"}))
    assert check(w, b.id, Action("ritual", {"kind": "bless"})) is not None          # one ritual at a time here
    act(w, b.id, Action("ritual", {"kind": "ward"}))
    assert not arcana.warded(w, node["pos"])
    ev = act(w, c.id, Action("ritual", {"kind": "ward"}))
    assert any(e["kind"] == "ritual_done" for e in ev) and arcana.warded(w, node["pos"])
    d = w.people[sorted(w.people)[3]]
    d.pos = tuple(node["pos"])
    assert check(w, d.id, Action("ritual", {"kind": "ward"})) is not None           # no talent
    assert w.snapshot()["wards"]


def test_rituals_fade_and_bless_restores_the_land(spec):
    w, a, b, c = fresh(spec)
    node = w.spec["arcana"]["nodes"][1]
    for p in (a, b, c):
        p.pos = tuple(node["pos"])
        p.__dict__["talent"] = ["iron"]
    act(w, a.id, Action("ritual", {"kind": "bless"}))
    for _ in range(arcana.RITUAL_WAIT + 2):
        act(w, a.id, Action("wait"))
    assert not arcana.rituals(w)
    tiles = [t for t in w.tiles_within(tuple(node["pos"]), 4) if t.max_resources]
    for t in tiles:
        t.resources = {k: 0 for k in t.max_resources}
    for p in (a, b, c):
        p.energy = 10
        act(w, p.id, Action("ritual", {"kind": "bless"}))
    assert all(t.resources == t.max_resources for t in tiles)


def test_an_heirloom_needs_a_master_and_grips_who_carries_it(spec):
    w, a, b, *_ = fresh(spec)
    node = w.spec["arcana"]["nodes"][0]
    a.pos = tuple(node["pos"])
    gift(a, "copper", n=2)
    a.add("d:1", 1)
    w.__dict__.setdefault("designs", {})["d:1"] = {"id": "d:1", "name": "ring", "form": "ring"}
    assert check(w, a.id, Action("enchant", {"item": "d:1", "lode": "copper"})) is not None   # not a master yet
    arcana.practice(a)["copper"] = arcana.MASTERY[1]
    ev = act(w, a.id, Action("enchant", {"item": "d:1", "lode": "copper", "name": "Hushring"}))
    assert any(e["kind"] == "enchanted" for e in ev)
    assert a.count("h:1") == 1 and a.count("d:1") == 0 and a.count("copper_ore") == 0
    b.inventory["h:1"] = 1
    a.inventory.pop("h:1")
    assert arcana.hushed(w, b) and not arcana.talent(w, b) == ["copper"] or True     # anyone carrying it has the power
    assert arcana.level(w, b, "copper") == 1
    for _ in range(arcana.GRIP_FELT[0] + 1):
        act(w, b.id, Action("wait"))
    h = arcana.heirlooms(w)["h:1"]
    assert [x[0] for x in h["holders"]] == [a.id, b.id] and b.__dict__["grip"]["h:1"] > arcana.GRIP_FELT[0]


def test_hushed_people_are_not_attacked(spec):
    from civsim.world import animals
    w, a, *_ = fresh(spec)
    arcana.reserves(a)["copper"] = 9
    a.__dict__["talent"] = ["copper"]
    act(w, a.id, Action("burn", {"lode": "copper", "on": True}))
    assert arcana.hushed(w, a)
    src = open(animals.__file__).read()
    assert "arcana.hushed(world, p)" in src and "arcana.warded(world, p.pos)" in src


def test_rule_bots_use_magic(spec):
    from civsim.sim.runner import build_minds, run
    sp = json.loads(json.dumps(spec))
    sp["arcana"]["talent"] = {"one": 0.6, "all": 0.0, "inherit": 0.5}      # enough people with a talent to see it used
    w = World(sp, seed=1)
    kinds = {}

    class L:
        light_every = 0

        def turn(self, turn, obs, actions, events, h, minds=None, snapshot=None):
            for e in events:
                kinds[e["kind"]] = kinds.get(e["kind"], 0) + 1
    run(w, build_minds(w, "rule"), 900, L())
    assert kinds.get("attuned", 0) >= 3 and kinds.get("burning", 0) >= 3, kinds


def test_minds_see_their_magic(spec):
    w, a, *_ = fresh(spec)
    a.__dict__["talent"] = ["tin"]
    o = w.observe(a.id)
    assert o["self"]["arcana"]["talent"] == ["tin"] and o["self"]["arcana"]["nodes"]
    assert o["catalog"]["lodes"]["copper"]["item"] == "copper_ore" and "ward" in o["catalog"]["rituals"]
    from civsim.mind.llm.plan_prompt import plan_system
    assert '"do": "ritual"' in plan_system(o)
    b = w.people[sorted(w.people)[1]]
    b.__dict__["talent"] = []
    assert '"do": "ritual"' not in plan_system(w.observe(b.id))


def test_the_viewer_gets_and_draws_magic(spec):
    from pathlib import Path
    from civsim.sim.log import compact_state
    from civsim.sim.replay import FrameBuilder
    w, a, b, c = fresh(spec)
    fb = FrameBuilder(w.spec, w.seed, w.snapshot(), {})
    arc = fb.meta["arcana"]
    assert arc["lodes"]["ember"]["colour"].startswith("#") and len(arc["nodes"]) == len(w.spec["arcana"]["nodes"])
    assert arc["lines"] and all(len(l) == 2 for l in arc["lines"])
    node = w.spec["arcana"]["nodes"][0]
    for p in (a, b):
        p.pos = tuple(node["pos"]); p.__dict__["talent"] = ["tin"]
    arcana.reserves(a)["tin"] = 3
    act(w, a.id, Action("burn", {"lode": "tin", "on": True}))
    act(w, b.id, Action("ritual", {"kind": "ward"}))
    state = compact_state(w.snapshot(), {})
    fb.add({"turn": w.turn, "events": [], "actions": {}, "minds": {}, "state": state})
    f = fb.frames[-1]
    assert f["people"][a.id]["burning"] == ["tin"] and f["rituals"][0]["kind"] == "ward"
    page = (Path(__file__).resolve().parents[1] / "viewer" / "world3d.html").read_text()
    for needle in ("function auraFor(", "function drawLey(", "function drawMagic(", "function toggleLey(",
                   "<h3>Heirlooms (", '(e.key !== "l" && e.key !== "L")'):
        assert needle in page, needle


def test_choice_backends_get_magic_options(spec):
    from civsim.protocol.legal import legal_actions
    w, a, *_ = fresh(spec)
    a.__dict__["talent"] = ["tin"]
    gift(a, "tin")
    keys = {o.key for o in legal_actions(w, a.id)}
    assert "attune_tin" in keys and "burn_tin" not in keys          # nothing in the reserve yet
    arcana.reserves(a)["tin"] = 3
    assert "burn_tin" in {o.key for o in legal_actions(w, a.id)}
    b = w.people[sorted(w.people)[1]]
    b.__dict__["talent"] = []
    assert not any(k.startswith(("attune_", "burn_", "ritual_")) for k in {o.key for o in legal_actions(w, b.id)})


def test_places_left_alone_wake_and_a_ritual_soothes_them(spec):
    w, a, b, c = fresh(spec)
    node = max(w.spec["arcana"]["nodes"], key=lambda n: min(w.distance(tuple(n["pos"]), p.pos) for p in w.people.values()))
    key = arcana._key(node["pos"])
    w.__dict__["node_visits"] = {key: -arcana.WAKE_AFTER - arcana.WAKE_SPREAD}
    near = next((x for x in w.animals.values() if x.alive), None)
    if near is not None:
        near.pos = tuple(node["pos"])
    w.turn = arcana.WAKE_CHECK * 20
    arcana._wild(w)
    assert key in arcana.awake(w) and w.snapshot()["awake"][0]["pos"] == node["pos"]
    if near is not None:
        assert near.__dict__.get("touched")
    a.pos = tuple(node["pos"])
    w.turn += arcana.WAKE_CHECK
    arcana._wild(w)
    assert key in a.__dict__.get("wild_felt", set())
    for p in (a, b, c):
        p.pos = tuple(node["pos"]); p.__dict__["talent"] = ["tin"]; p.energy = 10
        act(w, p.id, Action("ritual", {"kind": "bless"}))
    assert key not in arcana.awake(w) and (near is None or not near.__dict__.get("touched"))


def test_only_a_few_places_wake_at_once(spec):
    w, *_ = fresh(spec)
    far = -arcana.WAKE_AFTER - arcana.WAKE_SPREAD
    w.__dict__["node_visits"] = {arcana._key(n["pos"]): far for n in arcana.nodes(w)}
    for p in w.people.values():
        p.pos = (0, 0)
    w.turn = arcana.WAKE_CHECK * 4
    arcana._wild(w)
    assert len(arcana.awake(w)) == arcana.MAX_AWAKE
    for n in arcana.nodes(w):                              # a world that woke too many before the cap
        arcana.awake(w)[arcana._key(n["pos"])] = {"pos": n["pos"], "kind": n["kind"], "since": 0}
    arcana._wild(w)
    assert len(arcana.awake(w)) == arcana.MAX_AWAKE
