"""Strongholds of an older age: castles, keeps, watchtowers and dungeons standing from the start (gen --strongholds)."""
import json
from functools import lru_cache

from civsim.protocol.actions import Action
from civsim.world.gen import generate
from civsim.world.world import World


@lru_cache(maxsize=1)
def _spec():
    return json.dumps(generate(seed=3, width=96, height=72, founders=4, bands=2, geo=True, peoples=True, society=True,
                               fire=True, build=True, arcana=True, magic=True, ages=True, strongholds=True))


def _world():
    return World(json.loads(_spec()), seed=1)


def _site(w, kind):
    return next(s for s in w.spec["strongholds"]["sites"] if s["kind"] == kind)


def _stand(w, pid, pos):
    w.people[pid].pos = tuple(pos)


def _act(w, pid, action):
    err = w.validate(w.people[pid], action)
    assert err is None, err
    w.submit(pid, action)
    w.resolve_turn()


def _band(w, b):
    return [pid for pid in sorted(w.living_ids()) if next(p for p in w.spec["people"] if p["id"] == pid).get("band") == b]


def test_generation_places_every_kind_with_a_landmark_and_old_buildings():
    w = _world()
    sites = w.spec["strongholds"]["sites"]
    assert {s["kind"] for s in sites} == {"castle", "keep", "watchtower", "dungeon"}
    lms = {lm["id"]: lm for lm in w.spec["landmarks"]}
    for s in sites:
        assert lms[s["landmark"]]["kind"] == "stronghold" and lms[s["landmark"]]["lore"]
        b = w.buildings[w.tiles[tuple(s["pos"])].building_id]
        assert b.old and b.owner_id is None and b.to_dict()["old"] is True
    keep = _site(w, "keep")
    assert keep["walls"] and all(w.buildings[w.tiles[tuple(q)].building_id].type == "town_wall" for q in keep["walls"])
    dungeon = _site(w, "dungeon")
    assert 3 <= len(dungeon["rooms"]) <= 6 and dungeon["rooms"][-1]["kind"] == "vault"
    assert "strongholds" in w.snapshot()


def test_generation_is_the_same_from_the_same_seed_and_off_by_default():
    assert _spec() == json.dumps(generate(seed=3, width=96, height=72, founders=4, bands=2, geo=True, peoples=True,
                                          society=True, fire=True, build=True, arcana=True, magic=True, ages=True,
                                          strongholds=True))
    plain = generate(seed=3, width=48, height=36, founders=4, bands=2, geo=True, peoples=True)
    assert "strongholds" not in plain and "dungeon" not in plain["recipes"]


def test_claiming_a_stronghold_for_your_people():
    w = _world()
    s = _site(w, "castle")
    pid = _band(w, 0)[0]
    _stand(w, pid, s["pos"])
    assert w.observe(pid)["self"]["strongholds"][0]["held_by"] is None
    _act(w, pid, Action("claim", {"stronghold": s["id"]}))
    st = w.__dict__["strongholds"][s["id"]]
    assert st["held_by"] == 0 and st["holder"] == pid
    assert w.buildings[w.tiles[tuple(s["pos"])].building_id].owner_id == pid
    assert any(e["kind"] == "stronghold_claimed" for e in w.last_events[pid])
    mine = next(h for h in w.observe(pid)["self"]["strongholds"] if h["id"] == s["id"])
    assert mine["ours"] and mine["held_by"]
    assert w.validate(w.people[pid], Action("claim", {"stronghold": s["id"]})) is not None   # already ours


def test_seizing_needs_the_holders_away_and_sours_ties():
    w = _world()
    s = _site(w, "keep")
    a, b = _band(w, 0)[0], _band(w, 1)[0]
    _stand(w, a, s["pos"])
    _act(w, a, Action("claim", {"stronghold": s["id"]}))
    _stand(w, b, s["pos"])
    assert "keep it" in w.validate(w.people[b], Action("claim", {"stronghold": s["id"]}))
    far = next(q for q in sorted(w.tiles) if w.walkable(q) and w.distance(q, tuple(s["pos"])) > 10)
    for pid in _band(w, 0):
        _stand(w, pid, far)
    _act(w, b, Action("claim", {"stronghold": s["id"]}))
    assert w.__dict__["strongholds"][s["id"]]["held_by"] == 1
    tie = w.__dict__["society"]["ties"]["0-1"]
    assert tie["score"] <= -8


def test_delving_a_dungeon_room_by_room_to_the_vault():
    w = _world()
    s = _site(w, "dungeon")
    pid = _band(w, 0)[0]
    p = w.people[pid]
    _stand(w, pid, s["pos"])
    p.capacity = 200
    armed = next(n for n, it in sorted(w.items.items()) if it.hunt_bonus > 0)
    p.add(armed, 1)                                            # (lairs drive back the lone and unarmed)
    cleared = 0
    for _ in range(40):
        p.energy = 10
        if w.validate(p, Action("delve", {"stronghold": s["id"]})):
            break
        _act(w, pid, Action("delve", {"stronghold": s["id"]}))
        p.pos = tuple(s["pos"])
        cleared += sum(1 for e in w.last_events[pid] if e["kind"] == "delved" and e["data"]["cleared"])
    assert cleared == len(s["rooms"])
    assert "searched" in w.validate(p, Action("delve", {"stronghold": s["id"]}))
    for room in s["rooms"]:
        if room.get("teaches"):
            assert room["teaches"] in p.known_recipes
    vault = s["rooms"][-1]
    if vault.get("hoard"):
        assert any(k.startswith("h:") for k in p.inventory)
    assert w.observe(pid)["self"]["strongholds"]
    tired = _world()
    q = sorted(tired.living_ids())[0]
    _stand(tired, q, s["pos"])
    tired.people[q].energy = 2
    assert "tired" in tired.validate(tired.people[q], Action("delve", {"stronghold": s["id"]}))


def test_old_strongholds_never_fall_to_ruin_but_claims_lapse():
    w = _world()
    s = _site(w, "watchtower")
    pid = _band(w, 0)[0]
    _stand(w, pid, s["pos"])
    _act(w, pid, Action("claim", {"stronghold": s["id"]}))
    far = next(q for q in sorted(w.tiles) if w.walkable(q) and w.distance(q, tuple(s["pos"])) > 10)
    for q in w.living_ids():
        if w.distance(w.people[q].pos, tuple(s["pos"])) <= 4:
            _stand(w, q, far)
    w.turn += 21 * w.day_length + 10 - w.turn % 10
    w._decay(1)
    from civsim.world import strongholds
    strongholds.tick(w)
    assert w.tiles[tuple(s["pos"])].building_id is not None                  # still standing
    assert w.__dict__["strongholds"][s["id"]]["held_by"] is None             # but nobody's now
    assert w.buildings[w.tiles[tuple(s["pos"])].building_id].owner_id is None


def test_a_rule_bot_sets_out_to_claim_a_stronghold(monkeypatch):
    import civsim.mind.backends.rule_bot as rb
    from civsim.sim.runner import build_minds
    monkeypatch.setattr(rb, "STRONGHOLD", 1.0)
    w = _world()
    minds = build_minds(w, "rule")
    s = _site(w, "castle")
    pid = _band(w, 0)[0]
    near = next(q for q in sorted(w.tiles) if w.walkable(q) and w.distance(q, tuple(s["pos"])) == 4)
    _stand(w, pid, near)
    w.people[pid].energy = 10
    m = minds[pid]
    m.drives.values["curiosity"] = 1.0
    obs = w.observe(pid)
    m.perceive(obs)
    act = m.backend._stronghold(obs, m)
    assert act is not None and act.type == "move" and m.__dict__["stronghold"][1] == "claim"
    _stand(w, pid, s["pos"])
    obs = w.observe(pid)
    m.perceive(obs)
    act = m.backend._stronghold(obs, m)
    assert act.type == "claim"


def test_chronicle_and_planner_know_of_strongholds():
    from civsim.mind.llm import plan_prompt
    from civsim.sim.chronicle import Chronicle
    w = _world()
    s = _site(w, "castle")
    pid = _band(w, 0)[0]
    _stand(w, pid, s["pos"])
    obs = w.observe(pid)
    assert '"do": "claim"' in plan_prompt.plan_system(obs)
    from civsim.sim.runner import build_minds
    m = build_minds(w, "rule")[pid]
    m.perceive(obs)
    assert "Strongholds of an older age you know of" in plan_prompt.build_plan_prompt(obs, m)
    _act(w, pid, Action("claim", {"stronghold": s["id"]}))
    ch = Chronicle()
    lines = [ch.describe(w, e) for e in w.last_events[pid] if e["kind"] == "stronghold_claimed"]
    assert lines and s["name"] in lines[0] and "claimed" in lines[0]


def test_a_held_castle_is_its_peoples_seat_but_a_dungeon_is_not():
    from civsim.world import strongholds, works
    w = _world()
    a, b = _band(w, 0)[0], _band(w, 0)[1]
    before = works.home(w, b)
    d = _site(w, "dungeon")
    _stand(w, a, d["pos"])
    _act(w, a, Action("claim", {"stronghold": d["id"]}))
    w.__dict__.pop("_homes", None)
    assert works.home(w, b) == before                       # a dungeon is held, not lived in
    c = _site(w, "castle")
    _stand(w, a, c["pos"])
    _act(w, a, Action("claim", {"stronghold": c["id"]}))
    w.__dict__.pop("_homes", None)
    assert works.home(w, b) == tuple(c["pos"]) and strongholds.seats(w) == {0: tuple(c["pos"])}
    assert next(h for h in w.observe(b)["self"]["strongholds"] if h["id"] == c["id"]).get("seat")
    for _ in range(10):                                     # old walls don't found a settlement by themselves
        w.turn += 10 - w.turn % 10
        works.tick(w)
    assert str(0) not in (w.__dict__.get("settlements") or {}) or w.__dict__["settlements"]["0"]["pos"] != list(c["pos"])


def test_holding_a_seat_brings_standing_and_passes_on_at_death():
    from civsim.world import strongholds
    w = _world()
    c = _site(w, "castle")
    a = _band(w, 0)[0]
    _stand(w, a, c["pos"])
    _act(w, a, Action("claim", {"stronghold": c["id"]}))
    st = w.__dict__["society"]["standing"]
    s0 = st.get(a, 0)
    w.turn += w.day_length - w.turn % w.day_length
    strongholds.tick(w)
    assert st[a] >= s0 + strongholds.SEAT_STANDING
    w.kill(a, "old age")
    w.turn += 10 - w.turn % 10 if w.turn % 10 else 10
    strongholds.tick(w)
    v = w.__dict__["strongholds"][c["id"]]
    assert v["holder"] != a and w.people[v["holder"]].alive and v["held_by"] == 0


def test_a_people_holds_a_festival_at_its_seat_at_the_seasons_start():
    from civsim.mind.llm.prompt import describe_event
    from civsim.sim.chronicle import Chronicle
    from civsim.world import ecology, society
    w = _world()
    c = _site(w, "castle")
    members = _band(w, 0)
    _stand(w, members[0], c["pos"])
    _act(w, members[0], Action("claim", {"stronghold": c["id"]}))
    n = ecology._season_length(w)
    w.turn = (w.turn // n + 1) * n                                # dawn of the next spring's or autumn's first day
    while ecology.season(w)[0] not in society.FESTIVAL_SEASONS:
        w.turn += n
    assert society.view(w, w.people[members[1]])["festival_today"]["place"] == c["name"]
    for q in members[:3]:
        _stand(w, q, c["pos"])
    w.turn += w.day_length // 2
    w._events = []
    society._festivals(w, society.state(w))
    ev = [e for e in w._events if e.kind == "festival"]
    assert ev and ev[0].data["came"] >= 3 and ev[0].data["place"] == c["name"]
    d = {"kind": "festival", "actor": ev[0].actor, "data": ev[0].data}
    assert "festival" in Chronicle().describe(w, d) and "came" in describe_event(d, "", {})
    w.turn += w.day_length
    assert "festival_today" not in society.view(w, w.people[members[1]])


def test_a_lair_drives_back_the_lone_and_unarmed():
    from civsim.world import strongholds
    w = _world()
    s = next((x for x in w.spec["strongholds"]["sites"] if x["kind"] == "dungeon"
              and any(strongholds.lair(x, i) for i in range(len(x["rooms"])))), None)
    if s is None:
        import pytest
        pytest.skip("no lair in this world's dungeons")
    i = next(i for i in range(len(s["rooms"])) if strongholds.lair(s, i))
    pid = _band(w, 0)[0]
    p = w.people[pid]
    for q in w.living_ids():                                   # nobody else near
        if q != pid and w.distance(w.people[q].pos, tuple(s["pos"])) <= 3:
            w.people[q].pos = next(t for t in sorted(w.tiles) if w.walkable(t) and w.distance(t, tuple(s["pos"])) > 10)
    _stand(w, pid, s["pos"])
    w.__dict__["strongholds"] = None
    st = strongholds.state(w) if w.__dict__.pop("strongholds", None) is None else strongholds.state(w)
    st[s["id"]]["room"] = i
    p.energy, h0 = 10, p.health
    _act(w, pid, Action("delve", {"stronghold": s["id"]}))
    assert any(e["kind"] == "delve_driven_back" for e in w.last_events[pid]) and p.health == max(1, h0 - 1)
    assert st[s["id"]]["room"] == i and st[s["id"]]["work"] == 0
    assert i in w.snapshot()["strongholds"][s["id"]]["lairs"]


def test_what_a_full_pack_cant_carry_waits_below():
    from civsim.world import strongholds
    w = _world()
    s = _site(w, "dungeon")
    pid = _band(w, 0)[0]
    p = w.people[pid]
    _stand(w, pid, s["pos"])
    p.add(next(n for n, it in sorted(w.items.items()) if it.hunt_bonus > 0), 1)
    st = strongholds.state(w)[s["id"]]
    st["room"] = len(s["rooms"]) - 1                          # the vault: gold and silver
    p.capacity = p.total_items()                              # a full pack
    p.energy = 10
    _act(w, pid, Action("delve", {"stronghold": s["id"]}))
    assert st.get("left")                                     # the goods wait by the stair
    p.capacity += 50
    _act(w, pid, Action("delve", {"stronghold": s["id"]}))
    assert not st.get("left") and any(p.count(k) for k in ("gold", "silver"))
