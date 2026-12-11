"""Strongholds of an older age: castles, keeps, watchtowers and dungeons standing when the world begins
(`gen --strongholds`), so people meet great buildings before they can raise their own.

- **Standing from the start:** each is placed at generation with its buildings (a castle, a tower inside a ring of
  walls, a watchtower, a dungeon's stair) and a landmark with a line of lore. They are old: they never fall to
  ruin, and their effects (shelter, safety from animals, sight) work for whoever is there.
- **Claiming** (`claim`): standing at one, a person takes it for their people (or themself, without peoples). A
  stronghold another people holds can only be seized when none of them is near it; seizing sours the ties between
  the two peoples. A held stronghold that none of its people has come near for `lapse_days` days stands empty again.
- **Delving** (`delve`): a dungeon is a chain of rooms under the earth. Each delve works at the next room (some
  take several: rubble, water); a cleared room gives what lies there: goods, an old carving that teaches a recipe,
  and in the last room a hoard (a thing of power in worlds with magic).

Everything is opt-in: worlds without a "strongholds" section never see any of it.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from civsim.world.world import World

REACH = 1                    # how close you must stand to claim or delve
GUARD = 4                    # a held stronghold can't be seized while one of its people is this near
SEIZE_TIES = -8.0            # what seizing another people's stronghold does to the ties between you
KIND_BUILDING = {"castle": "castle", "keep": "tower", "watchtower": "watchtower", "dungeon": "dungeon"}
RECIPES = {                  # added to the world's recipes when missing (kind monument: nobody builds them from this)
    "castle": {"kind": "monument", "cost": {}, "effects": {"rest_bonus": 5, "safe_radius": 3, "sight_bonus": 3, "radius": 2},
               "description": "a castle: shelter, safety and pride"},
    "tower": {"kind": "monument", "cost": {}, "effects": {"sight_bonus": 6, "radius": 1},
              "description": "a tall stone tower: see far"},
    "town_wall": {"kind": "monument", "cost": {}, "effects": {"safe_radius": 2, "radius": 2},
                  "description": "a stone wall: animals keep away from it"},
    "watchtower": {"kind": "monument", "cost": {}, "effects": {"sight_bonus": 4, "radius": 1},
                   "description": "an old watchtower: see far"},
    "dungeon": {"kind": "monument", "cost": {}, "effects": {},
                "description": "a stair down into old halls under the earth"},
}


def enabled(world: "World") -> bool:
    return bool(world.spec.get("strongholds"))


def cfg(world: "World") -> dict:
    return world.spec.get("strongholds") or {}


def state(world: "World") -> dict:
    """Per site: who holds it, which rooms are cleared. Built from the world file the first time it's asked for."""
    st = world.__dict__.get("strongholds")
    if st is None:
        st = world.__dict__["strongholds"] = {}
        for s in cfg(world).get("sites", []):
            st[s["id"]] = {"held_by": None, "holder": None, "since": None, "tended": 0, "room": 0, "work": 0}
    return st


def sites(world: "World") -> dict:
    by = world.__dict__.get("_stronghold_sites")
    if by is None:
        by = world.__dict__["_stronghold_sites"] = {s["id"]: s for s in cfg(world).get("sites", [])}
    return by


def band_of(world, pid) -> int:
    if world.spec.get("peoples") or world.spec.get("landmarks"):
        from civsim.world import landmarks
        return landmarks.band(world, pid)
    return 0


def people_name(world, band) -> str:
    return ((world.spec.get("peoples") or {}).get(str(band)) or {}).get("name", f"band {band}")


# ---------------------------------------------------------------- at the start

def setup(world: "World") -> None:
    """Place every site's buildings (old, unowned) and make sure their recipes exist."""
    from civsim.world.building import Building
    from civsim.world.recipes import load_recipes
    missing = {name: r for name, r in RECIPES.items() if name not in world.recipes}
    if missing:                                     # (gen adds them to the world file; this is for hand-made worlds)
        world.recipes.update(load_recipes(missing))
    for s in cfg(world).get("sites", []):
        for btype, pos in [(KIND_BUILDING[s["kind"]], s["pos"])] + [("town_wall", p) for p in s.get("walls", [])]:
            pos = tuple(pos)
            if not world.in_bounds(pos) or world.tiles[pos].building_id is not None:
                continue
            b = Building(id=world.next_id("b"), type=btype, owner_id=None, pos=pos, built_turn=0)
            b.old = True
            world.buildings[b.id] = b
            world.tiles[pos].building_id = b.id
    state(world)


def buildings_of(world, site: dict) -> list:
    spots = {tuple(site["pos"])} | {tuple(p) for p in site.get("walls", [])}
    return [b for _, b in sorted(world.buildings.items()) if b.pos in spots and getattr(b, "old", False)]


def site_near(world, pos, kind: str | None = None, sid: str | None = None, reach: int = REACH) -> dict | None:
    cands = [s for s in sites(world).values() if (sid is None or s["id"] == sid) and (kind is None or s["kind"] == kind)
             and world.distance(tuple(s["pos"]), pos) <= reach]
    return min(cands, key=lambda s: (world.distance(tuple(s["pos"]), pos), s["id"])) if cands else None


# ---------------------------------------------------------------- claim

def validate_claim(world, person, params) -> str | None:
    if not enabled(world):
        return "there are no strongholds in this world"
    if person.__dict__.get("depth"):
        return "you can't claim anything from underground"
    s = site_near(world, person.pos, sid=params.get("stronghold") or None)
    if s is None:
        return "there is no stronghold within reach (stand at it)"
    st, band = state(world)[s["id"]], band_of(world, person.id)
    if st["held_by"] == band:
        return f"your people already hold {s['name']}"
    if st["held_by"] is not None:
        guards = [q for q in world.living_ids() if band_of(world, q) == st["held_by"]
                  and world.distance(world.people[q].pos, tuple(s["pos"])) <= GUARD]
        if guards:
            return f"the {people_name(world, st['held_by'])} hold {s['name']} and are here to keep it"
    return None


def apply_claim(world, person, params) -> None:
    s = site_near(world, person.pos, sid=params.get("stronghold") or None)
    st, band = state(world)[s["id"]], band_of(world, person.id)
    before = st["held_by"]
    st.update(held_by=band, holder=person.id, since=world.turn, tended=world.turn)
    for b in buildings_of(world, s):
        b.owner_id = person.id
    lm = _landmark(world, s)
    if lm is not None:
        lm["held_by"] = band
    if before is not None and world.spec.get("society"):         # seizing sours the ties between the two peoples
        from civsim.world import society
        if society.enabled(world, "relations"):
            ss = society.state(world)
            tie = ss.setdefault("ties", {}).setdefault(society._pair(band, before), {"score": 0.0, "stance": None})
            tie["score"] = round(tie["score"] + SEIZE_TIES, 3)
    near = [q for q in world.living_ids() if q != person.id and world.distance(world.people[q].pos, person.pos) <= 6]
    world.emit("stronghold_claimed", person.id, {"site": s["id"], "kind": s["kind"], "name": s["name"],
                                                 "pos": list(s["pos"]), "band": band, "from_band": before}, near)


# ---------------------------------------------------------------- delve

BEASTS = ("wolves", "a bear", "boars", "bats")


def lair(s: dict, i: int) -> str | None:
    """Dangers below: some rooms (never the first or the vault) hold a lair, picked from the site and the room (no
    randomness, so old world files get them too). Alone and unarmed, you're driven back hurt."""
    n = len(s.get("rooms", []))
    if not 0 < i < n - 1:
        return None
    h = sum(ord(c) for c in s["id"]) * 31 + i * 7
    return BEASTS[h % len(BEASTS)] if h % 3 == 0 else None


def rooms_left(world, s: dict) -> int:
    return max(0, len(s.get("rooms", [])) - state(world)[s["id"]]["room"])


def validate_delve(world, person, params) -> str | None:
    if not enabled(world):
        return "there are no strongholds in this world"
    s = site_near(world, person.pos, kind="dungeon", sid=params.get("stronghold") or None)
    if s is None:
        return "there is no dungeon within reach (stand at its stair)"
    if not rooms_left(world, s) and not state(world)[s["id"]].get("left"):
        return f"{s['name']} has been searched to its deepest room"
    if person.energy < 3:
        return "you are too tired to go down into the dark"
    if person.__dict__.get("depth"):
        return "you can't reach a dungeon's stair from the caves"
    return None


def apply_delve(world, person, params) -> None:
    s = site_near(world, person.pos, kind="dungeon", sid=params.get("stronghold") or None)
    st = state(world)[s["id"]]
    if st.get("left") and person.space() > 0:         # what someone couldn't carry up last time, first
        took = {}
        for item, n in sorted(st["left"].items()):
            k = min(n, person.space())
            if k > 0:
                person.add(item, k)
                took[item] = k
                st["left"][item] -= k
        st["left"] = {k: v for k, v in st["left"].items() if v > 0}
        world.emit("delved", person.id, {"site": s["id"], "name": s["name"], "room": st["room"], "of": len(s["rooms"]),
                                         "kind": "the way back up", "cleared": True, "found": took, "learned": None})
        return
    if not rooms_left(world, s):
        return
    room = s["rooms"][st["room"]]
    beast = lair(s, st["room"])
    if beast and st["work"] == 0:                     # the first to go in meets what lives there
        from civsim.world import animals
        armed = animals.hunt_bonus(world, person) > 0
        band = band_of(world, person.id)
        company = [q for q in world.living_ids() if q != person.id and band_of(world, q) == band
                   and world.distance(world.people[q].pos, person.pos) <= 2]
        if not armed and not company:
            person.health = max(1, person.health - 1)
            world.emit("delve_driven_back", person.id, {"site": s["id"], "name": s["name"], "room": st["room"] + 1,
                                                        "beast": beast, "health": person.health})
            return
    st["work"] += 1
    if st["work"] < room.get("work", 1):
        if room.get("hazard"):
            person.energy = max(0, person.energy - 1)
        world.emit("delved", person.id, {"site": s["id"], "name": s["name"], "room": st["room"] + 1,
                                         "of": len(s["rooms"]), "kind": room["kind"], "cleared": False,
                                         "hazard": room.get("hazard")})
        return
    st["room"], st["work"] = st["room"] + 1, 0
    found = {}
    for item, n in sorted((room.get("items") or {}).items()):
        if item in world.resource_types or item in world.items:
            k = min(n, person.space()) if hasattr(person, "space") else n
            if k > 0:
                person.add(item, k)
                found[item] = k
            if n - k > 0:                                  # too much to carry: it waits by the stair below
                st.setdefault("left", {})[item] = st.setdefault("left", {}).get(item, 0) + n - k
    learned = None
    teach = room.get("teaches")
    if teach and teach in world.recipes and teach not in person.known_recipes:
        person.known_recipes.add(teach)
        learned = teach
    hoard = _hoard(world, person, s, room) if room.get("hoard") else None
    world.emit("delved", person.id, {"site": s["id"], "name": s["name"], "room": st["room"], "of": len(s["rooms"]),
                                     "kind": room["kind"], "cleared": True, "found": found, "learned": learned,
                                     **({"beast": lair(s, st["room"] - 1)} if lair(s, st["room"] - 1) else {}),
                                     **({"hoard": hoard} if hoard else {})})
    if not rooms_left(world, s):
        world.emit("dungeon_cleared", person.id, {"site": s["id"], "name": s["name"], "pos": list(s["pos"])})


def _hoard(world, person, s, room) -> str | None:
    h = room["hoard"]
    if world.spec.get("arcana") and h.get("lode"):
        from civsim.world import arcana
        if h["lode"] in arcana.lodes(world):
            hs = arcana.heirlooms(world)
            hid = f"h:{len(hs) + 1}"
            hs[hid] = {"id": hid, "name": h["name"], "lode": h["lode"], "power": arcana.lodes(world)[h["lode"]]["power"],
                       "base": "dungeon", "maker": None, "made": None, "pos": list(s["pos"]),
                       "holders": [[person.id, world.turn]]}
            person.add(hid, 1)
            world.emit("hoard_found", person.id, {"id": hid, "name": h["name"], "lode": h["lode"],
                                                  "power": hs[hid]["power"], "dungeon": s["id"]})
            return h["name"]
    return None


# ---------------------------------------------------------------- seats

SEATS = ("castle", "keep")
SEAT_STANDING = 0.5          # a day, to whoever holds a seat for their people


def seats(world) -> dict:
    """{band: pos} of each people's seat: the castle (or else keep) it holds, the one it took first."""
    out: dict = {}
    for sid, v in sorted(state(world).items(), key=lambda kv: (kv[1]["since"] or 0, kv[0])):
        s = sites(world)[sid]
        if v["held_by"] is None or s["kind"] not in SEATS:
            continue
        have = out.get(v["held_by"])
        if have is None or (have[0] == "keep" and s["kind"] == "castle"):
            out[v["held_by"]] = (s["kind"], tuple(s["pos"]))
    return {b: pos for b, (_, pos) in out.items()}


# ---------------------------------------------------------------- each turn

def tick(world: "World") -> None:
    """Held strongholds are tended by their people coming near; one left alone too long stands empty again."""
    if world.turn % world.day_length == 0 and world.spec.get("society"):   # holding a seat is a standing in itself
        from civsim.world import society
        standing = society.state(world)["standing"]
        for sid, v in sorted(state(world).items()):
            if v["holder"] in world.people and world.people[v["holder"]].alive and sites(world)[sid]["kind"] in SEATS:
                standing[v["holder"]] = round(standing.get(v["holder"], 0.0) + SEAT_STANDING, 3)
    if world.turn % 10:
        return
    days = int(cfg(world).get("lapse_days", 20))
    st = state(world)
    held = [(sid, v) for sid, v in sorted(st.items()) if v["held_by"] is not None]
    if not held:
        return
    spots = [(band_of(world, q), world.people[q].pos) for q in world.living_ids()]
    for sid, v in held:
        s = sites(world)[sid]
        holder = world.people.get(v["holder"])
        if holder is None or not holder.alive:          # the holder died: whoever inherited it, or another of them
            heir = next((b.owner_id for b in buildings_of(world, s) if b.owner_id in world.people
                         and world.people[b.owner_id].alive and band_of(world, b.owner_id) == v["held_by"]), None)
            heir = heir or next((q for q in world.living_ids() if band_of(world, q) == v["held_by"]), None)
            if heir is not None:
                v["holder"] = heir
                for b in buildings_of(world, s):
                    b.owner_id = heir
        if any(b == v["held_by"] and world.distance(p, tuple(s["pos"])) <= 3 for b, p in spots):
            v["tended"] = world.turn
        elif world.turn - v["tended"] > days * world.day_length:
            band = v["held_by"]
            v.update(held_by=None, holder=None, since=None)
            for b in buildings_of(world, s):
                b.owner_id = None
            lm = _landmark(world, s)
            if lm is not None:
                lm.pop("held_by", None)
            world.emit("stronghold_abandoned", None, {"site": sid, "name": s["name"], "kind": s["kind"],
                                                      "pos": list(s["pos"]), "band": band})


def _landmark(world, s) -> dict | None:
    lid = s.get("landmark")
    return next((lm for lm in world.spec.get("landmarks", []) if lm.get("id") == lid), None) if lid else None


# ---------------------------------------------------------------- what people see

def view(world, person) -> list[dict]:
    """The strongholds this person knows of (seen or heard of as places), or can see from here."""
    known = set((person.__dict__.get("places") or {}).keys())
    band = band_of(world, person.id)
    seat = seats(world).get(band)                      # (once, not per site)
    out = []
    for sid, s in sorted(sites(world).items()):
        d = world.distance(tuple(s["pos"]), person.pos)
        v = state(world)[sid]
        if s.get("landmark") not in known and d > 8 and v["held_by"] != band:   # (your people's you always know)
            continue
        out.append({"id": sid, "kind": s["kind"], "name": s["name"], "pos": list(s["pos"]), "distance": d,
                    "held_by": None if v["held_by"] is None else people_name(world, v["held_by"]),
                    "ours": v["held_by"] == band,
                    **({"rooms_left": rooms_left(world, s) + (1 if v.get("left") else 0)} if s["kind"] == "dungeon" else {}),
                    **({"seat": True} if v["held_by"] == band and seat == tuple(s["pos"]) else {})})
    return out


def snapshot(world) -> dict:
    """For frames and the viewer: each site's kind, place, holder and rooms."""
    return {sid: {"kind": s["kind"], "name": s["name"], "pos": list(s["pos"]), "walls": s.get("walls", []),
                  "held_by": state(world)[sid]["held_by"],
                  **({"rooms": len(s["rooms"]), "rooms_left": rooms_left(world, s),
                      "room_kinds": [r["kind"] for r in s["rooms"]],
                      "lairs": [i for i in range(len(s["rooms"])) if lair(s, i)]} if s["kind"] == "dungeon" else {})}
            for sid, s in sorted(sites(world).items())}
