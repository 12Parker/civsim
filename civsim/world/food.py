"""Food chains and farming over days (K2-K3 of docs/day-plan.md); on with `gen --day`.

**Food chains.** Grain is milled at a quern (flour), baked at an oven (bread); meat and roots make stew at a fire;
fish and meat are smoked or dried at a fire, which keeps them. Bread fills 6, stew 7, smoked fish 5, dried meat 6
(berries fill 2, raw fish 4). The cook's skill (cooking) speeds it and sets how well it's made.

**Farming.** A `field` (a building: 2 wood) holds grain but grows it only when tended: `tend` is work, an hour of it
at a time, and at each dawn a field grows 0.6 grain per hour tended the day before, times the season (spring 1,
summer 1.2, autumn 0.8, winter none), up to 12. The farming skill (practised by tending and harvesting) brings more
in at harvest. Wild grain grows thinly on grassland, to start from.

**A farming calendar** (`day.calendar`): a field is sown by tending it in spring; one not sown this year grows at
half in summer and autumn. What a people's fields grow in the year is its harvest, celebrated at the autumn
festival (`festival` with `harvest`; each farmer who brought grain in gains standing). Working days bend with the
seasons: an hour longer in autumn (the harvest), an hour and a half shorter in winter (`routine.work_hours`).

**Spoilage** (worlds where hunger is on): at dawn, raw food carried spoils, a tenth of each kind (at least one of a
kind held three or more); bread, smoked fish and dried meat keep.

In a world with technology, the field and the quern wait on agriculture, the oven on pottery, smoking on firemaking.
Without, they're discovered like other recipes (by doing related things).
"""
from __future__ import annotations

import copy
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from civsim.world.world import World

RESOURCES = {
    "grain": {"food": False, "regen_every": 8, "properties": ["light"]},
    "flour": {"food": False, "regen_every": 0, "properties": ["light"]},
    "bread": {"food": True, "nutrition": 6, "regen_every": 0, "properties": ["edible"]},
    "stew": {"food": True, "nutrition": 7, "regen_every": 0, "properties": ["edible"]},
    "smoked_fish": {"food": True, "nutrition": 5, "regen_every": 0, "properties": ["edible"]},
    "dried_meat": {"food": True, "nutrition": 6, "regen_every": 0, "properties": ["edible"]},
}
KEEPS = {"bread", "smoked_fish", "dried_meat", "flour", "grain"}
FIELD_CAP = 12
GROW = 0.6
UNSOWN = 0.5                # day.calendar: a field not sown in spring grows at half
SEASON = {"spring": 1.0, "summer": 1.2, "autumn": 0.8, "winter": 0.0}
SPOIL = 0.1

RECIPES = {
    "field": {"kind": "building", "cost": {"wood": 2}, "hours": 2,
              "description": "A tilled field: grows grain when tended (tend it, an hour at a time; it grows at dawn).",
              "effects": {"tile_resources": {"grain": {"max": FIELD_CAP, "regen_every": 0}}, "field": True},
              "discover": {"after": {"gathered:grain": 6}}, "idea": "agriculture", "skill": "farming"},
    "quern": {"kind": "building", "cost": {"stone": 3}, "hours": 1.5, "spacing": 2,
              "description": "A hand mill: grain becomes flour near it.", "effects": {"station": True},
              "discover": {"after": {"gathered:grain": 10}}, "idea": "agriculture", "skill": "stonework"},
    "oven": {"kind": "building", "cost": {"stone": 4, "clay": 2}, "hours": 3, "spacing": 2,
             "description": "A clay oven: bread is baked near it, and food eaten near it is cooked.",
             "effects": {"cook_bonus": {"berries": 1, "fish": 2, "meat": 2}, "radius": 1},
             "discover": {"after": {"crafted:flour": 2}}, "idea": "pottery", "skill": "building"},
    "flour": {"kind": "item", "cost": {"grain": 3}, "makes": 2, "station": "quern", "hours": 1,
              "description": "Grain ground to flour.", "discover": {"after": {"built:quern": 1}}, "idea": "agriculture",
              "skill": "cooking"},
    "bread": {"kind": "item", "cost": {"flour": 2}, "makes": 3, "station": "oven", "hours": 1.5,
              "description": "Bread: fills 6, and keeps.", "discover": {"after": {"crafted:flour": 1}}, "idea": "pottery",
              "skill": "cooking"},
    "stew": {"kind": "item", "cost": {"meat": 1, "roots": 1}, "makes": 2, "station": "fire", "hours": 1,
             "description": "A stew of meat and roots: fills 7.", "discover": {"after": {"ate:meat": 3}},
             "idea": "firemaking", "skill": "cooking"},
    "smoked_fish": {"kind": "item", "cost": {"fish": 3}, "makes": 3, "station": "fire", "hours": 2,
                    "description": "Fish smoked over a fire: fills 5, and keeps.", "discover": {"after": {"gathered:fish": 8}},
                    "idea": "firemaking", "skill": "cooking"},
    "dried_meat": {"kind": "item", "cost": {"meat": 2}, "makes": 2, "station": "fire", "hours": 2,
                   "description": "Meat dried and smoked: fills 6, and keeps.", "discover": {"after": {"hunted": 3}},
                   "idea": "firemaking", "skill": "cooking"},
}


def enabled(world: "World") -> bool:
    return bool((world.spec.get("day") or {}).get("food"))


def add_food(spec: dict) -> None:
    """Writes the food chains into a generated world (gen --day)."""
    tech = bool(spec.get("tech"))
    for name, cfg in RESOURCES.items():
        spec["resources"].setdefault(name, copy.deepcopy(cfg))
    for t in spec["terrain"].values():                  # wild grain, thin, on open grassland
        if t.get("name") in ("grass", "grassland", "meadow", "steppe", "savanna"):
            t.setdefault("resources", {}).setdefault("grain", 2)
    for name, cfg in RECIPES.items():
        if name in spec["recipes"]:
            continue
        r = {k: copy.deepcopy(v) for k, v in cfg.items() if k != "idea"}
        idea = cfg["idea"]
        if tech and idea in spec["recipes"]:
            r["requires_known"] = [idea]
            r["discover"] = {**r["discover"], "requires_known": [idea]}
        spec["recipes"][name] = r
    spec.setdefault("day", {})["food"] = True
    if (spec.get("body") or {}).get("hunger", True):
        spec["day"]["spoil"] = True


# ---------------------------------------------------------------- tending

def field_near(world: "World", pos) -> object | None:
    best = None
    for b in world.buildings.values():
        r = world.recipes.get(b.type)
        if r is not None and r.effects.get("field") and world.distance(b.pos, pos) <= 1:
            if best is None or (world.distance(b.pos, pos), b.id) < (world.distance(best.pos, pos), best.id):
                best = b
    return best


def validate_tend(world: "World", person, params) -> str | None:
    if not enabled(world):
        return "there are no fields to tend in this world"
    b = field_near(world, person.pos)
    if b is None:
        return "tend a field you're on or next to"
    from civsim.world import ecology
    if SEASON.get(ecology.season(world)[0], 1.0) == 0:
        return "nothing grows in winter"
    return None


def calendar(world: "World") -> bool:
    """day.calendar, in a world with seasons (without them it's always summer: nothing could be sown)."""
    return bool((world.spec.get("day") or {}).get("calendar")) and bool(world.spec.get("seasons"))


def apply_tend(world: "World", person, params) -> None:
    from civsim.world import clock
    b = field_near(world, person.pos)
    b.__dict__["tended"] = round(b.__dict__.get("tended", 0.0) + clock.hours_per_turn(world), 4)
    if calendar(world):
        from civsim.world import ecology
        if ecology.season(world)[0] == "spring" and not b.__dict__.get("sown"):
            b.__dict__["sown"] = True                  # sowing: this field grows fully this year
            world.emit("sowed", person.id, {"building_id": b.id, "pos": list(b.pos)})


# ---------------------------------------------------------------- dawn

def tick(world: "World") -> None:
    if world.turn % world.day_length:
        return
    from civsim.world import ecology
    from civsim.world.day import rule
    season = ecology.season(world)[0]
    k = SEASON.get(season, 1.0)
    cal = calendar(world)
    for bid in sorted(world.buildings):
        b = world.buildings[bid]
        r = world.recipes.get(b.type)
        if r is None or not r.effects.get("field"):
            continue
        if cal and season == "winter":
            b.__dict__.pop("sown", None)               # the year turns: sow again in spring
        h = b.__dict__.pop("tended", 0.0)
        kk = k * (UNSOWN if cal and season in ("summer", "autumn") and not b.__dict__.get("sown") else 1.0)
        grown = int(h * GROW * rule(world, "field_grow") * kk + 1e-9)
        if grown:
            tile = world.tiles[b.pos]
            tile.resources["grain"] = min(FIELD_CAP, tile.resources.get("grain", 0) + grown)
            world.emit("field_grew", b.owner_id, {"building_id": b.id, "pos": list(b.pos), "grain": grown})
            if cal:                                     # the year's harvest, by people and by farmer
                from civsim.world import society
                band = society.band(world, b.owner_id) if world.spec.get("society") else 0
                hv = world.__dict__.setdefault("harvest", {})
                hv.setdefault(str(band), {})
                hv[str(band)][b.owner_id] = hv[str(band)].get(b.owner_id, 0) + grown
    if not (world.spec.get("day") or {}).get("spoil") or not world.body.hunger:
        return
    for pid in world.living_ids():
        p = world.people[pid]
        lost = {}
        for item, n in sorted(p.inventory.items()):
            rt = world.resource_types.get(item)
            if rt is None or not rt.food or item in KEEPS or n <= 0:
                continue
            sp = SPOIL * rule(world, "spoil")
            k_ = int(n * sp) or (1 if n >= 3 and sp > 0.05 else 0)
            if p.count("barrel"):                      # K5: a barrel keeps it better
                k_ = int(n * sp / 2) or (1 if n >= 6 and sp > 0.05 else 0)
            if k_:
                lost[item] = k_
        if lost:
            p.remove_all(lost)
            world.emit("spoiled", pid, {"lost": lost})
