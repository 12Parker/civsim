"""K4 of docs/creation-plan.md: monuments and castles, built together from a blueprint library.

A person **founds** a site from a blueprint where its footprint fits (open, buildable land, nothing built there),
choosing what it's dedicated to and what's written on it (and, for a statue, what it's made of). Anyone of their
band can **contribute** to the current stage, with materials it still needs and with work (labour: each turn of
work counts 1, more with something that rolls heavy loads, K1). Stages are done in order; when the last is done
the monument stands: a building with real effects, and a landmark others see, name, visit and read.

Bigger blueprints open up as a band's settlement grows (B3): a band may have one open site at a time.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from civsim.world.world import World

# footprint: directions from the centre (hex); stages: what each needs, labour included; need: settlement size
BLUEPRINTS = {
    "statue": {"footprint": [], "need": 0, "wonder": 0.55,
               "stages": [{"labour": 8}], "material": ("stone", "wood", "clay", "copper", "crystal", "tin"),
               "material_units": 8, "effects": {},
               "description": "a figure of someone or something remembered, with an inscription"},
    "stone_circle": {"footprint": ["e", "w", "ne", "nw", "se", "sw"], "need": 0, "wonder": 0.7,
                     "stages": [{"stone": 18, "labour": 12}], "effects": {"radius": 1},
                     "description": "a ring of standing stones raised together"},
    "tower": {"footprint": [], "need": 3, "wonder": 0.6,
              "stages": [{"stone": 10, "labour": 8}, {"stone": 12, "wood": 4, "labour": 10}, {"wood": 6, "labour": 6}],
              "effects": {"sight_bonus": 6, "radius": 1}, "description": "a tall stone tower: see far"},
    "great_hall": {"footprint": ["e", "se", "sw"], "need": 5, "wonder": 0.6,
                   "stages": [{"stone": 12, "labour": 10}, {"wood": 20, "stone": 8, "labour": 15},
                              {"wood": 12, "fiber": 6, "labour": 10}],
                   "effects": {"rest_bonus": 4, "radius": 2}, "description": "a hall for the whole band"},
    "town_wall": {"footprint": ["e", "w"], "need": 5, "wonder": 0.4,
                  "stages": [{"stone": 15, "labour": 10}], "effects": {"safe_radius": 2, "radius": 2},
                  "description": "a stone wall: animals keep away from it"},
    "castle": {"footprint": ["e", "w", "ne", "nw", "se", "sw"], "need": 8, "wonder": 0.9,
               "stages": [{"stone": 30, "labour": 20}, {"stone": 30, "wood": 10, "labour": 20},
                          {"stone": 20, "wood": 10, "labour": 20}, {"wood": 15, "fiber": 5, "labour": 15}],
               "effects": {"rest_bonus": 5, "safe_radius": 3, "sight_bonus": 3, "radius": 2},
               "description": "a castle: shelter, safety and pride"},
}
# G5: the grand works of towns and cities
BLUEPRINTS.update({
    "lighthouse": {"footprint": [], "need": 8, "wonder": 0.65, "near": {"terrain": ["ocean", "open sea"], "within": 1},
                   "stages": [{"stone": 12, "labour": 8}, {"stone": 10, "wood": 6, "labour": 8}],
                   "effects": {"sight_bonus": 8, "radius": 1}, "description": "a light on the coast: see far out to sea"},
    "mage_tower": {"footprint": [], "need": 5, "wonder": 0.75, "near_power": 3,
                   "stages": [{"stone": 12, "labour": 10}, {"stone": 10, "wood": 4, "labour": 10}, {"wood": 6, "labour": 6}],
                   "effects": {"power_place": True, "sight_bonus": 3, "radius": 1},
                   "description": "a tower by a place of power: itself a place of power"},
    "citadel": {"footprint": ["e", "w", "ne", "nw", "se", "sw"], "need": 30, "wonder": 1.0,
                "stages": [{"stone": 40, "labour": 25}, {"stone": 40, "wood": 10, "labour": 25},
                           {"stone": 30, "wood": 15, "labour": 25}, {"stone": 20, "wood": 20, "fiber": 10, "labour": 20}],
                "effects": {"rest_bonus": 6, "safe_radius": 5, "sight_bonus": 4, "radius": 3},
                "description": "a city's citadel: the greatest work a people can raise"},
})
ORDER = ("statue", "stone_circle", "tower", "great_hall", "town_wall", "castle", "mage_tower", "lighthouse", "citadel")
CONTRIBUTE_RANGE = 2
MAX_TEXT = 80


def enabled(world: "World") -> bool:
    return bool(world.spec.get("monuments"))


def sites(world: "World") -> dict:
    return world.__dict__.setdefault("sites", {})


def band_of(world, pid) -> int:
    from civsim.world import landmarks
    return landmarks.band(world, pid)


def settlement_size(world, band: int) -> int:
    s = (world.__dict__.get("settlements") or {}).get(str(band))
    return s["size"] if s else 0


def stages(site: dict) -> list:
    bp = BLUEPRINTS[site["blueprint"]]
    st = [dict(s) for s in bp["stages"]]
    if site.get("material"):
        st[0] = {**st[0], site["material"]: bp["material_units"]}
    return st


def needs(site: dict) -> dict:
    """What the current stage still needs."""
    if site["done"]:
        return {}
    want = stages(site)[site["stage"]]
    got = site["progress"]
    return {k: v - got.get(k, 0) for k, v in want.items() if got.get(k, 0) < v}


def tiles(world, pos, blueprint, params=None) -> list:
    out = [tuple(pos)]
    for d in BLUEPRINTS[blueprint]["footprint"]:
        out.append(world.grid.step(tuple(pos), d))
    return out


def open_site(world, band: int) -> dict | None:
    return next((s for s in sites(world).values() if s["band"] == band and not s["done"]), None)


# ---------------------------------------------------------------- actions

def validate_found(world, person, params) -> str | None:
    if not enabled(world):
        return "this world has no monuments"
    bp = params.get("blueprint")
    if bp not in BLUEPRINTS or bp not in world.recipes:      # (a world made before a blueprint existed lacks it)
        return f"blueprint must be one of {', '.join(b for b in BLUEPRINTS if b in world.recipes)}"
    lacking = [d for d in world.recipes[bp].requires_known if d not in person.known_recipes]
    if lacking:                                              # tech: a castle needs fortification
        return f"a {bp.replace('_', ' ')} needs knowledge of {', '.join(x.replace('_', ' ') for x in lacking)}"
    band = band_of(world, person.id)
    if open_site(world, band):
        return "your band already has a site going; finish it first"
    if settlement_size(world, band) < BLUEPRINTS[bp]["need"]:
        return f"a {bp.replace('_', ' ')} needs a settlement of {BLUEPRINTS[bp]['need']} buildings first"
    for key in ("dedication", "inscription"):
        v = params.get(key)
        if v is not None and (not isinstance(v, str) or len(v) > MAX_TEXT):
            return f"{key} must be up to {MAX_TEXT} characters"
    if "material" in BLUEPRINTS[bp] and params.get("material") not in BLUEPRINTS[bp]["material"]:
        return f"a {bp} is made of one of {', '.join(BLUEPRINTS[bp]['material'])}"
    rule = BLUEPRINTS[bp]
    if rule.get("near") and not any(world.terrain_at(q).name in rule["near"]["terrain"]
                                    for q in world.grid.within(tuple(person.pos), rule["near"]["within"], world.width, world.height)):
        return f"a {bp.replace('_', ' ')} stands by {' or '.join(rule['near']['terrain'])}"
    if rule.get("near_power"):
        from civsim.world import arcana
        if not arcana.enabled(world) or not any(world.distance(tuple(n["pos"]), tuple(person.pos)) <= rule["near_power"]
                                                for n in arcana.nodes(world)):
            return f"a mage tower is raised within {rule['near_power']} tiles of a place of power"
    taken = {tuple(t) for s in sites(world).values() for t in s["tiles"]}
    for t in tiles(world, person.pos, bp):
        if not world.in_bounds(t) or not world.walkable(t) or not world.terrain_at(t).buildable:
            return f"the {bp.replace('_', ' ')} doesn't fit here (it needs open, buildable ground)"
        if world.tiles[t].building_id is not None or t in taken:
            return "something is already built where it would go"
    return None


def apply_found(world, person, params) -> None:
    bp = params["blueprint"]
    sid = f"site{len(sites(world)) + 1}"
    site = {"id": sid, "blueprint": bp, "pos": list(person.pos), "tiles": [list(t) for t in tiles(world, person.pos, bp)],
            "band": band_of(world, person.id), "founder": person.id, "started": world.turn, "stage": 0,
            "progress": {}, "done": False, "finished": None, "workers": [person.id],
            "dedication": (params.get("dedication") or "").strip(), "inscription": (params.get("inscription") or "").strip(),
            "material": params.get("material")}
    sites(world)[sid] = site
    world.emit("site_founded", person.id, {"site": sid, "blueprint": bp, "pos": list(person.pos),
                                           "dedication": site["dedication"], "needs": needs(site)})


def validate_contribute(world, person, params) -> str | None:
    s = sites(world).get(params.get("site"))
    if s is None or s["done"]:
        return "no such site being built"
    if world.distance(person.pos, tuple(s["pos"])) > CONTRIBUTE_RANGE:
        return "go to the site first"
    items = params.get("items") or {}
    if not isinstance(items, dict) or not all(isinstance(v, int) and not isinstance(v, bool) and v > 0 for v in items.values()):
        return "items must be {item: count}"
    if not person.has_all(items):
        return f"you don't have {items}"
    return None


def apply_contribute(world, person, params) -> None:
    s = sites(world)[params["site"]]
    want = needs(s)
    given = {}
    for k, v in (params.get("items") or {}).items():
        n = min(v, want.get(k, 0))
        if n:
            person.remove(k, n)
            s["progress"][k] = s["progress"].get(k, 0) + n
            given[k] = n
    work = 0
    if want.get("labour"):
        work = 1
        if world.spec.get("designs"):                         # K1: something that rolls heavy loads
            from civsim.world import designs
            work += designs.strength(world, person, "rolls")
        if world.spec.get("arcana"):                          # A1: iron, heft
            from civsim.world import arcana
            work += arcana.labour_bonus(world, person)
        s["progress"]["labour"] = s["progress"].get("labour", 0) + work
    if person.id not in s["workers"]:
        s["workers"].append(person.id)
    world.emit("contributed", person.id, {"site": s["id"], "blueprint": s["blueprint"], "items": given, "labour": work})
    if not needs(s):
        s["stage"] += 1
        s["progress"] = {}
        if s["stage"] >= len(stages(s)):
            _finish(world, s)
        else:
            world.emit("site_stage", person.id, {"site": s["id"], "blueprint": s["blueprint"], "stage": s["stage"]},
                       [w for w in s["workers"] if w != person.id])


def _finish(world, s) -> None:
    from civsim.world.building import Building
    s["done"], s["finished"] = True, world.turn
    centre = tuple(s["pos"])
    b = Building(id=world.next_id("b"), type=s["blueprint"], owner_id=s["founder"], pos=centre, built_turn=world.turn)
    if s.get("material"):
        b.material = s["material"]                             # a statue shows what it's made of
    world.buildings[b.id] = b
    for t in s["tiles"]:
        world.tiles[tuple(t)].building_id = b.id if tuple(t) == centre else world.tiles[tuple(t)].building_id
    lm = {"id": f"lm{len(world.spec.setdefault('landmarks', [])) + 1}", "kind": s["blueprint"].replace("_", " "),
          "pos": list(centre), "size": len(s["workers"]), "wonder": BLUEPRINTS[s["blueprint"]]["wonder"],
          "built_by": s["band"], "dedication": s["dedication"], "inscription": s["inscription"]}
    world.spec["landmarks"].append(lm)
    world.__dict__.pop("_landmarks", None)                   # the landmark list changed
    world.emit("monument_finished", s["founder"], {"site": s["id"], "blueprint": s["blueprint"], "pos": list(centre),
                                                   "dedication": s["dedication"], "inscription": s["inscription"],
                                                   "workers": len(s["workers"]), "turns": world.turn - s["started"]},
               [w for w in s["workers"] if w != s["founder"]])


def safe(world, pos) -> bool:
    """Animals keep away from walls and castles."""
    return bool(world.buildings_near(pos, "safe_radius"))


def view(world, person) -> list[dict]:
    band = band_of(world, person.id)
    return [{"site": s["id"], "blueprint": s["blueprint"], "pos": s["pos"], "stage": s["stage"] + 1,
             "of": len(stages(s)), "needs": needs(s), "dedication": s["dedication"]}
            for s in sorted(sites(world).values(), key=lambda s: s["id"]) if s["band"] == band and not s["done"]]


def catalog(world, person) -> dict:
    size = settlement_size(world, band_of(world, person.id))

    def lacking(bp):                                  # tech: the ideas a blueprint needs that this person lacks
        r = world.recipes.get(bp)
        return [d for d in (r.requires_known if r is not None else ()) if d not in person.known_recipes]
    return {bp: {"open": size >= b["need"] and not lacking(bp), "need_settlement": b["need"], "tiles": 1 + len(b["footprint"]),
                 **({"needs_ideas": lacking(bp)} if lacking(bp) else {}),
                 "stages": [dict(s) for s in b["stages"]], "does": b["description"],
                 **({"materials": list(b["material"])} if "material" in b else {})}
            for bp, b in BLUEPRINTS.items()}
