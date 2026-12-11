"""Daughter villages: when a settlement gets crowded, some of its people go and found a new one.

Spec `villages` (default off; `gen --villages`, needs the building track, `works`):

    "villages": {"crowd": 20, "near": 10, "far": 24, "gap_days": 8}

- **Crowded.** A place is crowded when `crowd` or more living people call it home (a people's home is its oldest
  building or the stronghold it holds, `works.home`; a villager's is their village). Each dawn the world looks for
  good sites for a new village `near` to `far` tiles from each crowded home: buildable ground with food and wood
  around it, not within `near` of any other people's home or village. People of a crowded place see the sites.
- **Found.** `found_village {name?}` on a site (within 2 tiles of one listed, or any buildable tile `near`-`far`
  from home that isn't too close to another place): a new village of your people, and it is your home from now
  on. A people founds at most one every `gap_days`, and not while one of its villages has fewer than half a
  crowd living there (fill that one first).
- **Move.** `move_to {village}` within 2 tiles of a village of your people: it becomes your home. `move_to
  {village: "home"}` goes back to the people's first home.
- **Grows.** Each village is a settlement of its own once it has buildings (`works.tick`): named, tiered,
  walled, with its own board.

Minds see `self.villages`: whether their home is crowded, how many live there, the sites, and their people's
villages (how many live in each, and how many of their own family).
"""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from civsim.world.world import World

DEFAULTS = {"crowd": 20, "near": 10, "far": 24, "gap_days": 8}
SITES, SITE_STEP, AT_SITE = 3, 3, 2
NAME_MAX = 30


def enabled(world: "World") -> bool:
    return bool(world.spec.get("villages")) and bool(world.spec.get("works"))


def rules(world: "World") -> dict:
    spec = world.spec.get("villages")
    return {**DEFAULTS, **(spec if isinstance(spec, dict) else {})}


def state(world: "World") -> dict:
    return world.__dict__.setdefault("villages", {"list": [], "last": {}, "sites": {}, "crowds": {}})


def of_band(world: "World", band) -> list[dict]:
    return [v for v in state(world)["list"] if v["band"] == band]


def home_of(world: "World", pid: str):
    from civsim.world import works
    h = works.home(world, pid)
    return tuple(h) if h is not None else None


def crowds(world: "World") -> dict:
    """{home position: number of living people whose home it is}."""
    out: dict = {}
    for pid in world.living_ids():
        h = home_of(world, pid)
        if h is not None:
            out[h] = out.get(h, 0) + 1
    return out


def places(world: "World") -> list[tuple]:
    """Every people's home and every village: where a new one mustn't crowd."""
    from civsim.world import works
    out = {tuple(v["pos"]) for v in state(world)["list"]}
    for b in sorted({works.band_of(world, pid) for pid in world.living_ids()}, key=str):
        first = works.band_home(world, b)
        if first is not None:
            out.add(tuple(first))
    return sorted(out)


def _food_and_wood(world: "World") -> tuple[set, set]:
    food = {n for n, r in world.resource_types.items() if r.food}
    wood = {n for n in world.resource_types if n in ("wood", "timber", "logs")}
    return food, wood


def site_score(world: "World", pos, food=None, wood=None) -> int:
    """How good a place is to live: buildable here, food and wood around (terrain only: builds no tiles)."""
    if food is None:
        food, wood = _food_and_wood(world)
    t = world.terrain_at(pos)
    if not (t.walkable and t.buildable):
        return 0
    f = w = 0
    for q in world.grid.within(pos, 2, world.width, world.height):
        res = world.terrain_at(q).resources
        f += any(r in food for r in res)
        w += any(r in wood for r in res)
    return 0 if not f or not w else f + w


def too_close(world: "World", pos, near: int) -> bool:
    return any(world.distance(tuple(pos), p) < near for p in places(world))


def family(world: "World", person) -> list[str]:
    """Living parents, children, full siblings and whoever I had children with."""
    out = set(q for q in person.parents if q in world.people)
    for q in world.living_ids():
        o = world.people[q]
        if q == person.id:
            continue
        if person.id in o.parents:
            out.add(q)
            out.update(x for x in o.parents if x != person.id)
        elif person.parents and set(o.parents) == set(person.parents):
            out.add(q)
    return sorted(x for x in out if x in world.people and world.people[x].alive and x != person.id)


def find_sites(world: "World", home) -> list[list[int]]:
    R = rules(world)
    near, far = int(R["near"]), int(R["far"])
    food, wood = _food_and_wood(world)
    taken = places(world)
    scored = []
    for q in world.grid.within(tuple(home), far, world.width, world.height):
        if q[0] % SITE_STEP or q[1] % SITE_STEP:
            continue
        d = world.distance(tuple(home), q)
        if d < near or any(world.distance(q, p) < near for p in taken):
            continue
        s = site_score(world, q, food, wood)
        if s:
            scored.append((-s, d, q))
    scored.sort()
    out: list = []
    for _, _, q in scored:                                 # sites apart from one another
        if all(world.distance(q, tuple(o)) >= near for o in out):
            out.append(list(q))
        if len(out) >= SITES:
            break
    return out


def tick(world: "World") -> None:
    """At dawn: which homes are crowded, and where their people could go."""
    if not enabled(world) or world.turn % world.day_length:
        return
    st = state(world)
    crowd = int(rules(world)["crowd"])
    counts = crowds(world)
    st["crowds"] = {f"{h[0]},{h[1]}": n for h, n in sorted(counts.items())}
    st["sites"] = {f"{h[0]},{h[1]}": find_sites(world, h) for h, n in sorted(counts.items()) if n >= crowd}


def view(world: "World", person) -> dict:
    st, R = state(world), rules(world)
    from civsim.world import works
    h = home_of(world, person.id)
    key = f"{h[0]},{h[1]}" if h else None
    n = st["crowds"].get(key, 0) if key else 0
    band = works.band_of(world, person.id)
    fam = family(world, person)
    out = {"home_people": n, "crowded": n >= int(R["crowd"]), "crowd": int(R["crowd"]),
           "villages": [{"id": v["id"], "name": v["name"], "pos": list(v["pos"]),
                         "people": st["crowds"].get(f'{v["pos"][0]},{v["pos"][1]}', 0),
                         "distance": world.distance(person.pos, tuple(v["pos"])),
                         "mine": person.__dict__.get("home_at") == list(v["pos"]),
                         "family": sum(1 for q in fam if home_of(world, q) == tuple(v["pos"]))}
                        for v in of_band(world, band)]}
    if out["crowded"]:
        out["sites"] = [{"pos": s, "distance": world.distance(person.pos, tuple(s))} for s in st["sites"].get(key, [])]
        out["can_found"] = _found_error(world, band) is None
    return out


# ---------------------------------------------------------------- actions

def _found_error(world: "World", band) -> str | None:
    """A people founds one village every gap_days, and only once its villages have half a crowd each."""
    st, R = state(world), rules(world)
    last = st["last"].get(str(band))
    if last is not None and world.turn - last < int(R["gap_days"]) * world.day_length:
        return "your people founded a village only lately"
    small = [v["name"] for v in of_band(world, band)
             if st["crowds"].get(f'{v["pos"][0]},{v["pos"][1]}', 0) < int(R["crowd"]) // 2]
    if small:
        return f"{small[0]} has room yet: move there instead"
    return None


def validate_found(world: "World", person, params) -> str | None:
    if not enabled(world):
        return "nobody founds villages in this world"
    st, R = state(world), rules(world)
    from civsim.world import works
    h = home_of(world, person.id)
    if h is None:
        return "your people have no home yet to go out from"
    if crowds(world).get(h, 0) < int(R["crowd"]):
        return f"your home isn't crowded (fewer than {R['crowd']} live there): there's room yet"
    err = _found_error(world, works.band_of(world, person.id))
    if err:
        return err
    pos = tuple(person.pos)
    sites = st["sites"].get(f"{h[0]},{h[1]}", [])
    on_site = any(world.distance(pos, tuple(s)) <= AT_SITE for s in sites)
    if not on_site:
        d = world.distance(pos, h)
        if not int(R["near"]) <= d <= int(R["far"]):
            return f"a new village must be {R['near']}-{R['far']} tiles from home (here: {d})"
        if not site_score(world, pos):
            return "this is no place for a village: it needs buildable ground with food and wood about"
        if too_close(world, pos, int(R["near"])):
            return "too close to another home or village"
    if person.__dict__.get("depth"):
        return "not underground"
    return None


def clean_name(text) -> str:
    import re
    t = re.sub(r"[^A-Za-z' -]", "", str(text or "")).strip()
    return " ".join(w.capitalize() for w in t.split())[:NAME_MAX]


def apply_found(world: "World", person, params) -> None:
    from civsim.world import works
    from civsim.mind.naming import place_name
    st = state(world)
    band = works.band_of(world, person.id)
    vid = f"v{len(st['list']) + 1}"
    name = clean_name(params.get("name")) or place_name(band, f"village-{band}-{vid}", "settlement")
    h = home_of(world, person.id)
    v = {"id": vid, "name": name, "band": band, "pos": list(person.pos), "founded": world.turn, "founder": person.id,
         "from": list(h) if h else None}
    st["list"].append(v)
    st["last"][str(band)] = world.turn
    person.__dict__["home_at"] = list(person.pos)
    near = [q for q in world.living_ids() if q != person.id and (works.band_of(world, q) == band
                                                                   or world.distance(world.people[q].pos, person.pos) <= 8)]
    world.emit("village_founded", person.id, {"id": vid, "name": name, "band": band, "pos": list(person.pos),
                                              "from": v["from"]}, near)


def _village(world: "World", person, ref):
    from civsim.world import works
    band = works.band_of(world, person.id)
    ref = str(ref or "").strip().lower()
    return next((v for v in of_band(world, band) if ref in (v["id"], v["name"].lower())), None)


def validate_move(world: "World", person, params) -> str | None:
    if not enabled(world):
        return "nobody founds villages in this world"
    ref = str(params.get("village") or "").strip().lower()
    if ref == "home":
        return None if person.__dict__.get("home_at") else "that's your home already"
    v = _village(world, person, ref)
    if v is None:
        return "no village of your people by that name"
    if person.__dict__.get("home_at") == list(v["pos"]):
        return f"{v['name']} is your home already"
    if world.distance(person.pos, tuple(v["pos"])) > AT_SITE:
        return f"go to {v['name']} first (within {AT_SITE} tiles of {v['pos'][0]},{v['pos'][1]})"
    return None


def apply_move(world: "World", person, params) -> None:
    ref = str(params.get("village") or "").strip().lower()
    if ref == "home":
        person.__dict__.pop("home_at", None)
        world.emit("moved_home", person.id, {"village": None})
        return
    v = _village(world, person, ref)
    person.__dict__["home_at"] = list(v["pos"])
    world.emit("moved_home", person.id, {"village": v["id"], "name": v["name"], "pos": list(v["pos"])})
