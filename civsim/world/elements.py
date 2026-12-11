"""Materials with innate properties, and the elements that act on them (weather and fire).

Follows the chemistry-engine idea: a few universal rules over a property table. Materials never
change each other; elements (fire, rain, wind) change materials, and each other (rain puts out fire,
wind carries it). Adding a material is adding a row in the world file's "materials" section.

World file sections (all optional; each mechanic is off unless its section is present):
- "materials": {name: {"flammability": 0-1, "strength": hit points, "insulation": rest multiplier,
                "density": water = 1}}
- "weather":   {"rain": chance a dry turn turns rainy, "rain_stops": chance rain stops,
                "wind_change": chance the wind shifts, "max_wind": strongest wind (0-2)}
- "fire":      {"sources": building types that are open flames (default ["fire"]),
                "spark": chance a flame lights a flammable neighbour, "spread": chance a burning
                building lights one, "wind_bonus": extra chance per wind strength downwind,
                "burn_damage": hit points lost per burning turn, "rain_douse": chance rain puts it out,
                "douse": chance a person puts it out, "wet_turns": turns a soaked building won't light}
A building recipe opts in to a material choice with "material": {"slot": "wood", "options": [...]}:
the cost entry named by slot is swapped for the chosen material, which sets the building's hit
points, how easily it catches fire, and (for shelter) how well it keeps people warm.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from civsim.world.building import Building
    from civsim.world.world import World

FIRE_DEFAULTS = {"sources": ["fire"], "spark": 0.02, "spread": 0.25, "wind_bonus": 0.5,
                 "burn_damage": 1, "rain_douse": 0.5, "douse": 0.7, "wet_turns": 3}
WEATHER_DEFAULTS = {"rain": 0.06, "rain_stops": 0.3, "wind_change": 0.1, "max_wind": 2,
                    "storms": 0.0, "storm_ends": 0.15, "lightning": 0.15}   # storms: off unless a world asks
WARN_RADIUS = 3      # people this close hear that a building caught fire or burned down


@dataclass(frozen=True)
class Material:
    name: str
    flammability: float = 0.0
    strength: int = 5
    insulation: float = 1.0
    density: float = 1.0

    @property
    def floats(self) -> bool:
        return self.density < 1.0


def load_materials(spec: dict) -> dict[str, Material]:
    out = {}
    for name, cfg in spec.items():
        m = Material(name=name, flammability=float(cfg.get("flammability", 0.0)),
                     strength=int(cfg.get("strength", 5)), insulation=float(cfg.get("insulation", 1.0)),
                     density=float(cfg.get("density", 1.0)))
        if not 0 <= m.flammability <= 1:
            raise ValueError(f"material {name}: flammability must be between 0 and 1")
        if m.strength <= 0:
            raise ValueError(f"material {name}: strength must be positive")
        out[name] = m
    return out


@dataclass
class Weather:
    wind: str               # a direction from the world's grid
    strength: int = 1       # 0 calm, 1 breeze, 2 strong
    raining: bool = False
    storm: bool = False      # a storm: strong wind, rain, and now and then lightning

    def to_dict(self) -> dict:
        return {"wind": self.wind, "strength": self.strength, "raining": self.raining, **({"storm": True} if self.storm else {})}


def fire_rules(world: "World") -> dict | None:
    cfg = world.spec.get("fire")
    return None if cfg is None else {**FIRE_DEFAULTS, **cfg}


def weather_rules(world: "World") -> dict | None:
    cfg = world.spec.get("weather")
    return None if cfg is None else {**WEATHER_DEFAULTS, **cfg}


def start_weather(world: "World") -> Weather | None:
    return Weather(wind=world.grid.dirs[0]) if world.spec.get("weather") is not None else None


# ---------------------------------------------------------------- building materials

def material_options(recipe) -> list[str]:
    cfg = getattr(recipe, "material", None) or {}
    return list(cfg.get("options", []))


def default_material(recipe) -> str | None:
    return (getattr(recipe, "material", None) or {}).get("slot")


def cost_with(recipe, material: str | None) -> dict:
    """The recipe's exact cost with its material slot swapped for `material`."""
    cost = dict(recipe.cost)
    slot = default_material(recipe)
    if material is None or slot is None or material == slot:
        return cost
    n = cost.pop(slot, 0)
    cost[material] = cost.get(material, 0) + n
    return cost


def material_error(world: "World", recipe, material) -> str | None:
    if material is None:
        return None
    if not isinstance(material, str):
        return "material must be a name"
    opts = material_options(recipe)
    if not opts:
        return f"a {recipe.name} can't be made from a chosen material"
    if material not in opts:
        return f"a {recipe.name} can be made from {', '.join(opts)}, not {material}"
    return None


def init_building(world: "World", b: "Building", material: str | None) -> None:
    """Give a new building its material and hit points."""
    recipe = world.recipes[b.type]
    b.material = material or default_material(recipe)
    m = world.materials.get(b.material) if b.material else None
    b.hp = m.strength if m else 0


def insulation(world: "World", b: "Building") -> float:
    m = world.materials.get(b.material) if b.material else None
    return m.insulation if m else 1.0


def flammability(world: "World", b: "Building") -> float:
    m = world.materials.get(b.material) if b.material else None
    return m.flammability if m else 0.0


def can_ignite(world: "World", b: "Building") -> bool:
    return (not b.burning and flammability(world, b) > 0 and b.wet_until < world.turn
            and b.type not in fire_rules(world)["sources"])


# ---------------------------------------------------------------- per-turn element update

def tick(world: "World") -> None:
    """Weather changes, rain soaks and douses, fire spreads and burns. Uses world.rng only."""
    if world.weather is not None:
        _tick_weather(world)
    if fire_rules(world) is not None:
        _tick_fire(world)


def _tick_weather(world: "World") -> None:
    rules, w, rng = weather_rules(world), world.weather, world.rng
    was = w.raining
    if w.raining:
        w.raining = rng.random() >= rules["rain_stops"]
    else:
        w.raining = rng.random() < rules["rain"]
    if rng.random() < rules["wind_change"]:
        w.wind = rng.choice(world.grid.dirs)
        w.strength = rng.randint(0, int(rules["max_wind"]))
    if w.raining != was:
        world.emit("rain_started" if w.raining else "rain_stopped", None, {})
    w.__dict__.setdefault("storm", False)              # (weather from older checkpoints)
    if w.storm and (not w.raining or rng.random() < rules["storm_ends"]):
        w.storm = False
        world.emit("storm_passed", None, {})
    elif not w.storm and w.raining and rules["storms"] > 0 and rng.random() < rules["storms"]:
        w.storm, w.strength = True, int(rules["max_wind"])
        world.emit("storm_began", None, {}, list(world.living_ids()))
    if w.storm and rng.random() < rules["lightning"]:
        _lightning(world, rng)


def _lightning(world: "World", rng) -> None:
    """A strike near someone (they're where we look): a dry building there catches fire; whoever stands there is hurt."""
    people = world.living_ids()
    if not people:
        return
    near = world.people[people[rng.randrange(len(people))]].pos
    pos = (near[0] + rng.randint(-6, 6), near[1] + rng.randint(-6, 6))
    if not world.in_bounds(pos):
        return
    data = {"pos": list(pos)}
    bid = world.tiles[pos].building_id
    if bid is not None and fire_rules(world) is not None:
        b = world.buildings[bid]
        if not b.burning and can_ignite(world, b):
            b.burning = True
            data["struck"] = b.type
    for q in people:
        p = world.people[q]
        if p.pos == pos and not p.__dict__.get("depth"):
            p.health = max(0, p.health - 2)
            data.setdefault("hurt", []).append(q)
            if p.health <= 0:
                world.kill(q, "lightning")
    world.emit("lightning", None, data, _people_near(world, pos, None))


def _people_near(world: "World", pos, owner: str | None) -> list[str]:
    near = [pid for pid in world.living_ids() if world.distance(world.people[pid].pos, pos) <= WARN_RADIUS]
    if owner and owner in world.people and world.people[owner].alive and owner not in near:
        near.append(owner)
    return sorted(near)


def _wind_factor(world: "World", src, dst, rules: dict) -> float:
    w = world.weather
    if w is None or w.strength == 0:
        return 1.0
    if world.grid.step(src, w.wind) == dst:
        return 1.0 + rules["wind_bonus"] * w.strength
    return 1.0


def _tick_fire(world: "World") -> None:
    rules, rng = fire_rules(world), world.rng
    raining = world.weather is not None and world.weather.raining
    burning = [b for _, b in sorted(world.buildings.items()) if b.burning]

    if raining:
        for b in sorted(world.buildings.values(), key=lambda b: b.id):
            if b.material and world.materials.get(b.material):
                b.wet_until = world.turn + rules["wet_turns"]
        for b in burning:
            if rng.random() < rules["rain_douse"]:
                extinguish(world, b, by=None)
        burning = [b for b in burning if b.burning]

    by_pos = {b.pos: b for b in world.buildings.values()}
    lit: dict[str, tuple] = {}
    sources = [(b, rules["spread"]) for b in burning]
    sources += [(b, rules["spark"]) for _, b in sorted(world.buildings.items())
                if b.type in rules["sources"] and not raining]
    for src, chance in sources:
        for npos in world.neighbor_cache[src.pos]:
            other = by_pos.get(npos)
            if other is None or other.id in lit or not can_ignite(world, other):
                continue
            p = chance * flammability(world, other) * _wind_factor(world, src.pos, npos, rules)
            if rng.random() < p:
                lit[other.id] = (other, src)

    for b in burning:
        b.hp -= rules["burn_damage"]
        if b.hp <= 0:
            destroy(world, b, "burned")

    for _, (b, src) in sorted(lit.items()):
        b.burning = True
        world.emit("ignited", None, {"building_id": b.id, "type": b.type, "material": b.material,
                                     "pos": list(b.pos), "from": src.type, "owner": b.owner_id},
                   _people_near(world, b.pos, b.owner_id))

    if world.placed:                               # pieces burn too (M30); none placed: nothing changes
        from civsim.world import build
        if build.enabled(world):
            _tick_piece_fire(world, rules, raining)


def _piece_flammability(world: "World", part) -> float:
    m = world.materials.get(part.material)
    return m.flammability if m else 0.0


def _tick_piece_fire(world: "World", rules: dict, raining: bool) -> None:
    """Fire through placed pieces: hearths spark, burning pieces and buildings spread, rain soaks what's
    exposed, burned pieces are gone and what they held up may fall."""
    from civsim.world import build, rooms
    rng, placed = world.rng, world.placed

    def covered(pos, lv):
        return (pos, f"roof@{lv}") in placed or (pos, f"floor@{lv + 1}") in placed

    def exposed(key):
        k, lv = build.kind(key[1]), build.split(key[1])[1]
        return not (k in ("centre", "floor") and covered(key[0], lv))
    keys = sorted(placed)
    if raining:
        for key in keys:
            if exposed(key):
                placed[key].wet_until = world.turn + rules["wet_turns"]
        for key in keys:
            part = placed[key]
            if part.burning and exposed(key) and rng.random() < rules["rain_douse"]:
                extinguish_piece(world, part, by=None)
    by_tile: dict = {}
    for key in keys:
        by_tile.setdefault(key[0], []).append(key)
    sources = [(placed[k].pos, rules["spread"], f"{placed[k].material} {placed[k].shape}") for k in keys if placed[k].burning]
    sources += [(placed[k].pos, rules["spark"], "hearth") for k in keys if placed[k].shape == "hearth"]
    sources += [(b.pos, rules["spread"], b.type) for _, b in sorted(world.buildings.items()) if b.burning]
    sources += [(b.pos, rules["spark"], b.type) for _, b in sorted(world.buildings.items())
                if b.type in rules["sources"] and not raining]
    lit: dict = {}
    for src_pos, chance, what in sources:
        for tpos in [src_pos, *world.neighbor_cache[src_pos]]:
            for key in by_tile.get(tpos, ()):
                part = placed[key]
                if key in lit or part.burning or part.wet_until >= world.turn or part.shape == "hearth":
                    continue
                flam = _piece_flammability(world, part)
                if flam <= 0:
                    continue
                wind = _wind_factor(world, src_pos, tpos, rules) if tpos != src_pos else 1.0
                if rng.random() < chance * flam * wind:
                    lit[key] = what
    gone = False
    for key in keys:                               # burning pieces burn down
        part = placed.get(key)
        if part is None or not part.burning:
            continue
        part.hp -= rules["burn_damage"]
        if part.hp <= 0:
            placed.pop(key)
            rooms.on_removed(world, part)
            gone = True
            world.emit("burned", None, {"type": part.shape, "material": part.material, "pos": list(part.pos),
                                        "owner": part.owner_id, "piece": True},
                       _people_near(world, part.pos, part.owner_id))
    for key, what in sorted(lit.items()):
        part = placed.get(key)
        if part is None:
            continue
        part.burning = True
        world.emit("ignited", None, {"type": part.shape, "material": part.material, "pos": list(part.pos),
                                     "from": what, "owner": part.owner_id, "piece": True},
                   _people_near(world, part.pos, part.owner_id))
    if gone:
        build.settle(world)                        # what the burned pieces held up may fall


def extinguish_piece(world: "World", part, by: str | None) -> None:
    part.burning = False
    part.wet_until = world.turn + fire_rules(world)["wet_turns"]
    world.emit("extinguished", by, {"type": part.shape, "pos": list(part.pos), "by_rain": by is None,
                                    "owner": part.owner_id, "piece": True},
               _people_near(world, part.pos, part.owner_id))


def extinguish(world: "World", b: "Building", by: str | None) -> None:
    b.burning = False
    b.wet_until = world.turn + fire_rules(world)["wet_turns"]
    world.emit("extinguished", by, {"building_id": b.id, "type": b.type, "pos": list(b.pos),
                                    "by_rain": by is None, "owner": b.owner_id},
               _people_near(world, b.pos, b.owner_id))


def destroy(world: "World", b: "Building", cause: str) -> None:
    """Remove a building and undo what it did to its tile and owner."""
    tile = world.tiles[b.pos]
    effects = world.recipes[b.type].effects
    base = world.terrain_by_name[tile.terrain].resources
    for res in effects.get("tile_resources", {}):
        tile.regen_every.pop(res, None)
        tile.max_resources[res] = base.get(res, 0)
        if tile.resources.get(res, 0) > tile.max_resources[res]:
            tile.resources[res] = tile.max_resources[res]
    owner = world.people.get(b.owner_id) if b.owner_id else None
    if owner is not None and "owner_capacity" in effects:
        owner.capacity -= effects["owner_capacity"]
    tile.building_id = None
    del world.buildings[b.id]
    if world.spec.get("works"):                             # G1: what burns down or falls leaves a ruin
        world.__dict__.setdefault("ruins", {})[f"{b.pos[0]},{b.pos[1]}"] = {"type": b.type, "turn": world.turn,
                                                                            "pos": list(b.pos)}
    world.emit(cause, None, {"building_id": b.id, "type": b.type, "material": b.material,
                             "pos": list(b.pos), "owner": b.owner_id},
               _people_near(world, b.pos, b.owner_id))
