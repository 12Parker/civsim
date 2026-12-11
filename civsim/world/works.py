"""The building track (B1-B3 in docs/terrain-plan.md): reasons to build, ways across, places that grow.

Geo worlds only (their recipes and rules are added when a geo world is made; old worlds never see them).

- **B1, buildings with uses** (effects on the recipe, read here):
  - well: resting within 1 tile also restores a point of health (clean water);
  - lumber mill: +1 wood per gather within 2 tiles; docks: +2 fish per gather within 1 tile (built on a shore);
  - smithy: an item made within 1 tile gives back one of its biggest material;
  - shrine (magic worlds; built within 2 tiles of standing stones): spells cast within 2 tiles use nothing up;
  - watchtower: +4 sight for anyone within 1 tile.
  People figure each out from experience, like storehouses ("discover" rules).
- **B2, ways across:** a **bridge** is built from the bank onto the next river or ford tile, which can then be
  walked. **Roads wear in** where people walk often (ROAD_STEPS trips over a tile); a step from road to road
  costs no energy and no climb.
- **B3, places that grow:** a band builds near its own buildings (`home`), so camps fill in. Once a band has
  SETTLEMENT_SIZE buildings within SETTLEMENT_RADIUS of each other, that's a settlement: founded once, named
  in the band's style, and it counts its buildings as it grows.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from civsim.world.world import World

ROAD_STEPS = 12
SETTLEMENT_SIZE, SETTLEMENT_RADIUS = 5, 5
BRIDGEABLE = ("river", "ford", "lake")     # lakes: a great bridge, segment by segment from the last one
SHORE = ("ocean", "lake", "river", "open sea")


def enabled(world: "World") -> bool:
    return bool(world.spec.get("works"))


# ---------------------------------------------------------------- B1: what buildings do

def _effects_near(world: "World", pos, key: str) -> list:
    return [world.recipes[b.type].effects[key] for b in world.buildings_near(pos, key)]


def gather_bonus(world: "World", pos, resource: str) -> int:
    return max([0] + [eff.get(resource, 0) for eff in _effects_near(world, pos, "gather_bonus")])


def hall(world: "World", pos) -> int:
    """G2: a tavern: how far a performance carries from here."""
    return max([0] + _effects_near(world, pos, "hall"))


def design_bonus(world: "World", pos) -> int:
    """G2: a workshop: how much stronger a design made here can be."""
    return max([0] + _effects_near(world, pos, "design_bonus"))


def power_place(world: "World", pos) -> bool:
    """G2: a temple is a place of power."""
    return bool(world.buildings_near(pos, "power_place"))


RIDING_GROUND = ("grass", "scrub", "alpine meadow", "tundra", "desert", "beach", "road")


def ride_on(world: "World", person, old, d) -> bool:
    """G2: on horseback, a step over open ground carries on one more tile the same way."""
    if person.count("horse") <= 0 or person.__dict__.get("depth", 0):
        return False
    here = world.terrain_at(person.pos).name
    nxt = world.grid.step(person.pos, d)
    if here not in RIDING_GROUND or not world.in_bounds(nxt) or not world.walkable(nxt):
        return False
    if world.terrain_at(nxt).name not in RIDING_GROUND:
        return False
    if world.spec.get("geo"):
        from civsim.world import height
        if height.enabled(world) and abs(height.metres(world, nxt) - height.metres(world, person.pos)) > height.CLIMB_M:
            return False
    before = person.pos
    person.pos = nxt
    world.emit("rode", person.id, {"from": list(before), "to": list(nxt)})
    return True


def sail_on(world: "World", person, d) -> bool:
    """L6: under sail, a step from water onto water carries on one more tile the same way."""
    sails = [it for name, it in world.items.items() if "sailing" in it.properties and person.count(name) > 0]
    if not sails or person.__dict__.get("depth", 0):
        return False
    seas = set().union(*(it.travel for it in sails))
    nxt = world.grid.step(person.pos, d)
    if world.terrain_at(person.pos).name not in seas or not world.in_bounds(nxt) or world.terrain_at(nxt).name not in seas:
        return False
    before = person.pos
    person.pos = nxt
    world.emit("sailed", person.id, {"from": list(before), "to": list(nxt)})
    return True


def rest_heal(world: "World", pos) -> int:
    return max([0] + _effects_near(world, pos, "rest_heal"))


def sight_bonus(world: "World", pos) -> int:
    return max([0] + _effects_near(world, pos, "sight_bonus"))


def smithy_refund(world: "World", person, used: dict) -> dict:
    """An item made by a smithy gives back one of its biggest material."""
    if not used or not world.buildings_near(person.pos, "craft_refund"):
        return {}
    biggest = max(sorted(used), key=lambda k: used[k])
    if used[biggest] < 2:
        return {}
    person.add(biggest, 1)
    return {biggest: 1}


def shrine_refund(world: "World", person, used: dict) -> bool:
    if not used or not world.buildings_near(person.pos, "spell_free"):
        return False
    for k, v in used.items():
        person.add(k, v)
    return True


def placement_error(world: "World", person, btype: str, params: dict) -> str | None:
    """Where some buildings can go: docks on a shore, shrines by standing stones, bridges onto a river."""
    near = world.recipes[btype].effects.get("near")
    if near:
        terrains = set(near["terrain"])
        if not any(world.terrain_at(p).name in terrains for p in world.grid.within(person.pos, near["within"],
                                                                                 world.width, world.height)):
            return f"a {btype} must be within {near['within']} tiles of {' or '.join(sorted(terrains))}"
    return None


# ---------------------------------------------------------------- B2: bridges and roads

def bridge_target(world: "World", person, params: dict):
    d = params.get("dir")
    if d not in world.grid.dirs:
        return None, f"a bridge needs a direction (one of {', '.join(world.grid.dirs)})"
    target = world.grid.step(person.pos, d)
    if not world.in_bounds(target) or world.terrain_at(target).name not in BRIDGEABLE:
        return None, "a bridge goes onto a river, ford or lake next to you"
    if world.tiles[target].building_id is not None:
        return None, "there is already something there"
    return target, None


def bridged(world: "World", pos) -> bool:
    bid = world.tiles[pos].building_id if world.in_bounds(pos) else None
    return bid is not None and world.buildings[bid].type == "bridge"


def roads(world: "World") -> dict:
    """{pos: steps walked onto it}; a tile with ROAD_STEPS or more is road."""
    f = world.__dict__.get("footfall")
    if f is None:                                      # R3: roads of an older age, worn in already
        f = world.__dict__["footfall"] = {tuple(p): ROAD_STEPS * 2 for p in world.spec.get("old_roads", [])}
    return f


def is_road(world: "World", pos) -> bool:
    return roads(world).get(tuple(pos), 0) >= ROAD_STEPS


def after_move(world: "World", person, old) -> bool:
    """Count the step; True when it was road to road (it costs nothing)."""
    steps = roads(world)
    pos = tuple(person.pos)
    steps[pos] = steps.get(pos, 0) + 1
    if steps[pos] == ROAD_STEPS:
        world.emit("road_worn", person.id, {"pos": list(pos)})
    return is_road(world, old) and is_road(world, pos)


# ---------------------------------------------------------------- B3: settlements

def band_of(world: "World", pid: str) -> int:
    from civsim.world import landmarks
    return landmarks.band(world, pid)


def home(world: "World", pid: str):
    """Where a band's buildings are: the position of its oldest one, or None. Someone who moved to a daughter
    village (spec `villages`) lives there."""
    p = world.people.get(pid)
    at = p.__dict__.get("home_at") if p is not None else None
    if at is not None:
        return tuple(at)
    return band_home(world, band_of(world, pid))


def band_home(world: "World", band):
    """A people's first home: the position of its oldest building (or the stronghold it holds), or None."""
    key = (world.turn, len(world.buildings))           # R1: worked out once a turn for every band
    cache = world.__dict__.get("_homes")
    if cache is None or cache[0] != key:
        first: dict = {}
        for b in world.buildings.values():
            if getattr(b, "old", False):                # strongholds count only as seats (below)
                continue
            if b.owner_id in world.people and b.type != "bridge":
                k, cur = band_of(world, b.owner_id), (b.built_turn, b.id, b.pos)
                if k not in first or cur < first[k]:
                    first[k] = cur
        homes = {k: v[2] for k, v in first.items()}
        if world.spec.get("strongholds"):               # a people's seat: the castle or keep it holds
            from civsim.world import strongholds
            homes.update(strongholds.seats(world))
        cache = world.__dict__["_homes"] = (key, homes)
    return cache[1].get(band)


def settlements(world: "World") -> dict:
    return world.__dict__.setdefault("settlements", {})


# G4: a settlement's tier, from its size and the great buildings it has
TIERS = (("hamlet", 0, ()), ("village", 10, ()), ("town", 20, ("great_hall", "tavern", "temple")),
         ("city", 35, ("town_wall", "castle", "citadel")))
TIER_NAMES = tuple(t[0] for t in TIERS)
WALLS = ("town_wall", "castle", "citadel")


def tier_of(size: int, types: set) -> str:
    out = "hamlet"
    for name, need, needs_one in TIERS:
        if size >= need and (not needs_one or types & set(needs_one)):
            out = name
        elif size < need:
            break
    return out


def walled_at(world: "World", pos) -> bool:
    """G3: inside the ring of a walled settlement."""
    return any(s.get("walled") and world.distance(tuple(s["pos"]), tuple(pos)) <= SETTLEMENT_RADIUS
               for s in (world.__dict__.get("settlements") or {}).values())


def _rumour(world: "World", band: int, lm: dict) -> None:
    """R5: word of a new settlement reaches the two nearest other peoples (they know of it, unseen)."""
    from civsim.world import landmarks
    homes: dict = {}
    for pid in world.living_ids():
        b = band_of(world, pid)
        if b != band and b not in homes:
            homes[b] = home(world, pid) or world.people[pid].pos
    near = sorted(homes, key=lambda b: (world.distance(tuple(homes[b]), tuple(lm["pos"])), b))[:2]
    for pid in world.living_ids():
        if band_of(world, pid) in near:
            landmarks.places(world.people[pid]).setdefault(lm["id"], {"seen": False, "from": "rumour", "name": None})
    if near:
        world.emit("rumour", None, {"of": lm["about"], "landmark": lm["id"], "bands": near})


def tick(world: "World") -> None:
    """Every 10 turns: has a band's camp grown into a settlement, or a settlement grown?"""
    if world.turn % 10:
        return
    found = settlements(world)
    by_band: dict = {}
    for b in world.buildings.values():
        if b.type == "bridge" or b.owner_id not in world.people or getattr(b, "old", False):
            continue
        by_band.setdefault(band_of(world, b.owner_id), []).append(b)
    groups = []
    vils = (world.__dict__.get("villages") or {}).get("list") or []
    for band, blds in sorted(by_band.items()):
        for v in (x for x in vils if x["band"] == band):  # daughter villages: settlements of their own
            vb = [b for b in blds if world.distance(b.pos, tuple(v["pos"])) <= SETTLEMENT_RADIUS]
            blds = [b for b in blds if b not in vb]
            if vb:
                groups.append((band, f"{band}:{v['id']}", tuple(v["pos"]), vb, v["name"]))
        if blds:
            centre = min(blds, key=lambda b: (b.built_turn, b.id)).pos
            groups.insert(len(groups) - sum(1 for g in groups if g[0] == band), (band, str(band), centre,
                          [b for b in blds if world.distance(b.pos, centre) <= SETTLEMENT_RADIUS], None))
    for band, key, centre, here, vname in groups:
        if key not in found and len(here) >= SETTLEMENT_SIZE:
            from civsim.mind.naming import place_name
            name = vname or place_name(band, f"settlement-{band}", "settlement")
            found[key] = {"name": name, "band": band, "pos": list(centre), "founded": world.turn, "size": len(here)}
            world.emit("settlement_founded", here[0].owner_id, {"name": name, "band": band, "pos": list(centre),
                                                                "size": len(here)})
            if world.spec.get("landmarks") is not None and world.spec.get("peoples"):   # R5: a place others travel to
                pp = world.spec["peoples"].get(str(band)) or {}
                lms = world.spec["landmarks"]
                lms.append({"id": f"lm{len(lms) + 1}", "kind": "settlement", "pos": list(centre), "size": len(here),
                            "wonder": 0.5, "built_by": band, "about": name,
                            "people": f"the {pp['name']} ({pp['kind']})" if pp else ""})
                world.__dict__.pop("_landmarks", None)
                _rumour(world, band, lms[-1])
        elif key in found and len(here) != found[key]["size"]:
            found[key]["size"] = len(here)
        if key in found:                                         # G3-G4: tiers, and walls round the town
            s = found[key]
            tier = tier_of(len(here), {b.type for b in here})
            walled = any(b.type in WALLS for b in here)
            if walled and not s.get("walled"):
                s["walled"] = True
                world.emit("settlement_walled", here[0].owner_id, {"name": s["name"], "band": band, "pos": s["pos"]})
            if tier != s.get("tier", "hamlet"):
                grew = TIER_NAMES.index(tier) > TIER_NAMES.index(s.get("tier", "hamlet"))
                s["tier"] = tier
                world.emit("settlement_grew" if grew else "settlement_shrank", here[0].owner_id,
                           {"name": s["name"], "band": band, "tier": tier, "size": len(here)})
