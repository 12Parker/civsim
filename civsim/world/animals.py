"""Animals: rule-driven creatures with populations that grow, crash and interact with people.

Enabled by an `animals` section in the world file, mapping species to rules, e.g.
    "deer":  {"diet": "grazer", "habitat": ["grass", "forest"], "health": 3, "meat": 4, "hide": 1,
              "flees": 2, "herd": true, "lifespan": 400, "breed": 0.02, "capacity": 2, "start": 30},
    "wolf":  {"diet": "predator", "prey": ["deer", "rabbit"], "habitat": [...], "health": 4, "attack": 2,
              "hunt_range": 3, "bold": 0.15, "breed": 0.01, "hunger_every": 4, "start": 6}

Each turn every animal:
- grazers: eat from their habitat (they go hungry where too many crowd one tile), drift with their
  herd, and run from people and predators within `flees` tiles;
- predators: get hungrier, chase the nearest prey within `hunt_range`, and kill it when they catch it
  (more often when hungry). A hungry, `bold` predator next to a person may attack: the person loses
  `attack` health, and can die of it;
- breed when well fed and their neighbourhood isn't crowded, and die of hunger or old age.
A species that grows rare is slowly replenished by migrants arriving far from people (`migrate`).
People hunt with the `hunt` action. Nothing here asks a mind anything: animals are part of the world.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from civsim.world.world import World

Pos = tuple[int, int]


@dataclass
class Animal:
    id: str
    species: str
    pos: Pos
    health: int
    born_turn: int
    satiety: int = 6
    alive: bool = True
    calm_until: int = 0              # turn until which magic keeps it from attacking

    def to_dict(self) -> dict:
        return {"id": self.id, "species": self.species, "pos": list(self.pos), "health": self.health}


DEFAULTS = {"diet": "grazer", "habitat": [], "health": 3, "meat": 3, "hide": 0, "flees": 2, "herd": False,
            "lifespan": 400, "breed": 0.02, "capacity": 2, "start": 10, "prey": [], "attack": 1,
            "hunt_range": 3, "bold": 0.0, "hunger_every": 5, "max_satiety": 8, "catch": 0.5, "dodge": 0.3}


def rules(world: "World", species: str) -> dict:
    return {**DEFAULTS, **world.spec["animals"][species]}


def populate(world: "World") -> None:
    """Place each species' starting animals on tiles of its habitat."""
    crowded = {t for q in world.people.values() for t in world.grid.within(q.pos, 3, world.width, world.height)
               if world.distance(t, q.pos) <= 3}      # (R1: looked up, not measured against everyone per tile)
    for species in sorted(world.spec["animals"]):
        r = rules(world, species)
        spots = [p for p in world.tile_order if world.terrain_at(p).name in r["habitat"] and world.walkable(p)
                 and p not in crowded]
        for _ in range(min(r["start"], len(spots))):
            pos = world.rng.choice(spots)
            spawn(world, species, pos, age=world.rng.randrange(0, r["lifespan"] // 2))


def spawn(world: "World", species: str, pos: Pos, age: int = 0) -> Animal:
    r = rules(world, species)
    a = Animal(id=world.next_id("a"), species=species, pos=pos, health=r["health"], born_turn=world.turn - age,
               satiety=r["max_satiety"] // 2 + 2)
    world.animals[a.id] = a
    return a


def living(world: "World") -> list[Animal]:
    return [a for a in world.animals.values() if a.alive]


def _can_stand(world: "World", r: dict, pos: Pos) -> bool:
    return world.in_bounds(pos) and world.walkable(pos) and world.terrain_at(pos).name in r["habitat"]


def _step(world: "World", a: Animal, r: dict, toward: Pos | None = None, away: list[Pos] = ()) -> None:
    options = [q for q in world.neighbor_cache[a.pos] if _can_stand(world, r, q)]
    if not options:
        return
    if away:
        best = max(options, key=lambda q: (min(world.distance(q, x) for x in away), world.rng.random()))
    elif toward is not None:
        best = min(options, key=lambda q: (world.distance(q, toward), world.rng.random()))
    else:
        best = world.rng.choice(options)
    a.pos = best


def kill(world: "World", a: Animal, cause: str, by: str | None = None) -> None:
    a.alive = False
    world.emit("animal_died", by or a.id, {"animal": a.id, "species": a.species, "cause": cause, "pos": list(a.pos)},
               [p for p in world.living_ids() if world.distance(world.people[p].pos, a.pos) <= 2])


class _Near:
    """Animals of one species bucketed into coarse cells, so "who is within d tiles" doesn't scan them all.
    Exact: the search covers d + 2 (hex column skew, plus the one tile an animal may move during this
    tick), callers still check the real distance, and results keep the original list order (ties in
    "nearest" depend on it)."""
    SIZE = 6

    def __init__(self, animals: list):
        self.cells: dict = {}
        for i, a in enumerate(animals):
            self.cells.setdefault((a.pos[0] // self.SIZE, a.pos[1] // self.SIZE), []).append((i, a))

    def near(self, pos, radius: int) -> list:
        r, s, found = radius + 2, self.SIZE, []
        for cx in range((pos[0] - r) // s, (pos[0] + r) // s + 1):
            for cy in range((pos[1] - r) // s, (pos[1] + r) // s + 1):
                found.extend(self.cells.get((cx, cy), ()))
        found.sort(key=lambda t: t[0])
        return [a for _, a in found]


def near_grid(world: "World") -> _Near:
    """Living animals bucketed by place, built once per turn for observations (they only move in tick)."""
    cached = getattr(world, "_animal_grid", None)
    if cached is None or cached[0] != world.turn:
        cached = (world.turn, _Near(living(world)))
        world._animal_grid = cached
    return cached[1]


ACTIVE = {"predator": (18.0, 7.0), "grazer": (5.0, 21.0)}   # day.animal_hours: hours of the day each is about
WATCH_RANGE = 3


def awake(world: "World", r: dict) -> bool:
    """Animals keep their own hours (worlds with real days and `day.animal_hours`): predators hunt from dusk to
    dawn, grazers graze by day. A species may set its own `active: [from, to]`."""
    if not (world.spec.get("day") or {}).get("animal_hours"):
        return True
    from civsim.world import clock
    a, b = r.get("active") or ACTIVE.get(r["diet"], (0.0, 24.0))
    h = clock.hour(world)
    return a <= h < b if a < b else (h >= a or h < b)


def watched(world: "World", people) -> object | None:
    """Someone keeping watch (the `watch` activity) within WATCH_RANGE of any of these people."""
    if not (world.spec.get("day") or {}).get("animal_hours"):
        return None
    for pid in world.living_ids():
        q = world.people[pid]
        a = q.__dict__.get("activity")
        if a and a["action"] == "watch" and any(world.distance(q.pos, p.pos) <= WATCH_RANGE for p in people):
            return q
    return None


def tick(world: "World") -> None:
    rng = world.rng
    crowd: dict[Pos, int] = {}
    for a in living(world):
        crowd[a.pos] = crowd.get(a.pos, 0) + 1
    people = [world.people[p] for p in world.living_ids() if not world.people[p].__dict__.get("depth", 0)]   # T7
    by_species: dict[str, list[Animal]] = {}
    for a in living(world):
        by_species.setdefault(a.species, []).append(a)
    grids = {sp: _Near(bs) for sp, bs in by_species.items()}
    folk = _Near(people)                              # people don't move during this tick

    for a in sorted(living(world), key=lambda a: a.id):
        if not a.alive:
            continue
        r = rules(world, a.species)
        if not awake(world, r):                       # its hours of rest: it lies up (hunger still counts)
            if r["diet"] != "grazer" and (world.turn - a.born_turn) % r["hunger_every"] == 0:
                a.satiety -= 1
            continue
        if r["diet"] == "grazer":
            if crowd.get(a.pos, 0) <= r["capacity"]:
                a.satiety = min(r["max_satiety"], a.satiety + 1)
            elif rng.random() < 0.5:
                a.satiety -= 1
            threats = [p.pos for p in folk.near(a.pos, r["flees"]) if world.distance(p.pos, a.pos) <= r["flees"]]
            threats += [b.pos for s in by_species if a.species in rules(world, s)["prey"]
                        for b in grids[s].near(a.pos, r["flees"]) if b.alive and world.distance(b.pos, a.pos) <= r["flees"]]
            if threats:
                _step(world, a, r, away=threats)
            elif r["herd"] and rng.random() < 0.5:
                mates = [b.pos for b in grids[a.species].near(a.pos, 5) if b is not a and b.alive
                         and 1 < world.distance(b.pos, a.pos) <= 5]
                _step(world, a, r, toward=min(mates, key=lambda q: world.distance(q, a.pos)) if mates else None)
            elif rng.random() < 0.3:
                _step(world, a, r)
        else:
            if (world.turn - a.born_turn) % r["hunger_every"] == 0:
                a.satiety -= 1
            prey = [b for s in r["prey"] if s in grids for b in grids[s].near(a.pos, r["hunt_range"]) if b.alive
                    and world.distance(b.pos, a.pos) <= r["hunt_range"]]
            hungry = a.satiety <= r["max_satiety"] // 2
            near_people = [p for p in folk.near(a.pos, 1) if world.distance(p.pos, a.pos) <= 1]
            if near_people and world.spec.get("arcana"):            # A1, A4: hushed people go unnoticed; wards
                from civsim.world import arcana
                near_people = [p for p in near_people if not arcana.hushed(world, p) and not arcana.warded(world, p.pos)]
            guard = watched(world, near_people) if near_people and hungry else None
            if guard is not None:                                     # a watch by the camp drives it off
                _step(world, a, r, away=[p.pos for p in near_people] + [guard.pos])
                world.emit("drove_off", guard.id, {"animal": a.id, "species": a.species},
                           [p.id for p in near_people if p is not guard])
            elif getattr(a, "calm_until", 0) > world.turn:            # calmed by magic: keeps away from people
                close = [p.pos for p in folk.near(a.pos, 3) if world.distance(p.pos, a.pos) <= 3]
                if close:
                    _step(world, a, r, away=close)
            elif near_people and hungry and rng.random() < r["bold"] * (2 if a.__dict__.get("touched") else 1) and not (
                    world.spec.get("monuments") and _walled(world, near_people)) and not (
                    world.spec.get("works") and _in_town(world, near_people)):            # G3: inside the town walls
                victim = min(near_people, key=lambda p: (p.health, p.id))
                hurt = r["attack"]
                if world.spec.get("designs"):                       # K1: something made to protect
                    from civsim.world import designs
                    hurt = max(0, hurt - designs.strength(world, victim, "protects") // 2)
                if world.spec.get("equip"):                         # B2: a shield held in the off hand
                    from civsim.world import equip
                    hurt = max(0, hurt - equip.guard(world, victim))
                victim.health = max(0, victim.health - hurt)
                world.emit("attacked", a.id, {"animal": a.id, "species": a.species, "victim": victim.id,
                                              "damage": r["attack"], "health": victim.health},
                           [victim.id] + [p.id for p in folk.near(a.pos, 2) if p is not victim and world.distance(p.pos, a.pos) <= 2])
                if victim.health <= 0:
                    world.kill(victim.id, "attack")
            elif prey and hungry:
                target = min(prey, key=lambda b: (world.distance(b.pos, a.pos), b.id))
                if world.distance(target.pos, a.pos) <= 1 and rng.random() < r["catch"]:
                    kill(world, target, "hunted", by=a.id)
                    a.satiety = r["max_satiety"]
                else:
                    _step(world, a, r, toward=target.pos)
            elif rng.random() < 0.4:
                _step(world, a, r)

        age = world.turn - a.born_turn
        if a.satiety <= 0:
            kill(world, a, "starvation")
        elif age > r["lifespan"] and rng.random() < 0.02:
            kill(world, a, "old age")
        elif a.satiety >= r["max_satiety"] - 1 and age > r["lifespan"] // 8 and rng.random() < r["breed"]:
            spots = [q for q in world.neighbor_cache[a.pos] if _can_stand(world, r, q)]
            near = sum(1 for b in grids[a.species].near(a.pos, 2) if b.alive and world.distance(b.pos, a.pos) <= 2)
            if spots and near <= r["capacity"] * 3:      # crowded neighbourhoods don't breed
                spawn(world, a.species, rng.choice(spots))
                a.satiety -= 2
    # Migration: a rare species is slowly replenished from the wild, far from people. Local
    # over-hunting still empties a region; it just doesn't erase a species from the world for ever.
    from civsim.world import dormancy
    held = dormancy.sleeping_counts(world)              # W4: animals held as counts in sleeping chunks
    for species in sorted(world.spec["animals"]):
        r = rules(world, species)
        here = len(by_species.get(species, [])) + held.get(species, 0)
        if here < max(2, r["start"] // 3) and rng.random() < r.get("migrate", 0.03):
            spots = [p for p in dormancy.ticking_tiles(world) if world.terrain_at(p).name in r["habitat"]
                     and world.walkable(p) and all(world.distance(p, q.pos) > 6 for q in people)]
            if spots:
                spawn(world, species, rng.choice(spots), age=r["lifespan"] // 4)
    world._animal_grid = None
    if world.turn % 50 == 0:                        # forget the dead now and then, so memory stays bounded
        world.animals = {k: a for k, a in world.animals.items() if a.alive}


# ---------------------------------------------------------------- hunting (the `hunt` action)

def validate_watch(world: "World", person, params) -> str | None:
    if not (world.spec.get("day") or {}).get("animal_hours"):
        return "there's no keeping watch in this world"
    if person.__dict__.get("depth", 0):
        return "not underground"
    return None


def hunt_error(world: "World", person, animal_id) -> str | None:
    a = world.animals.get(animal_id) if isinstance(animal_id, str) else None
    if a is None or not a.alive:
        return f"there is no animal '{animal_id}' here"
    if world.distance(person.pos, a.pos) > 1:
        return f"the {a.species} is too far away"
    return None


def _in_town(world, people) -> bool:
    from civsim.world import works
    return any(works.walled_at(world, p.pos) for p in people)


def _walled(world, people) -> bool:
    from civsim.world import monuments
    return any(monuments.safe(world, p.pos) for p in people)


def hunt_bonus(world: "World", person) -> float:
    b = max([0.0] + [it.hunt_bonus for n, it in world.items.items() if person.count(n) > 0])
    if world.spec.get("designs"):                                    # K1
        from civsim.world import designs
        b = max(b, 0.12 * designs.strength(world, person, "hunts"))
    if world.spec.get("equip"):                                      # B2: a weapon held ready counts for more
        from civsim.world import equip
        b = max(b, equip.held_hunt_bonus(world, person))
    return b


def apply_hunt(world: "World", person, animal_id: str) -> None:
    a = world.animals[animal_id]
    r = rules(world, a.species)
    others = [p for p in world.living_ids() if p != person.id and world.distance(world.people[p].pos, a.pos) <= 1]
    chance = max(0.05, min(0.95, 0.35 + hunt_bonus(world, person) + 0.15 * len(others) - r["dodge"]))
    if world.rng.random() < chance:
        a.health -= 2 if hunt_bonus(world, person) > 0 else 1
    if a.health > 0:
        fights = r["diet"] == "predator" or r["bold"] > 0
        if fights:
            hurt = r["attack"]
            if world.spec.get("equip"):                             # B2: a shield held in the off hand
                from civsim.world import equip
                hurt = max(0, hurt - equip.guard(world, person))
            person.health = max(0, person.health - hurt)
            world.emit("attacked", a.id, {"animal": a.id, "species": a.species, "victim": person.id,
                                          "damage": r["attack"], "health": person.health}, [person.id])
            if person.health <= 0:
                world.kill(person.id, "attack")
                return
        else:
            _step(world, a, r, away=[person.pos])
        world.emit("hunt_failed", person.id, {"animal": a.id, "species": a.species}, others)
        return
    kill(world, a, "hunted", by=person.id)
    got = {}
    for res in ("meat", "hide"):
        n = min(r[res], person.space() - sum(got.values()))
        if n > 0 and res in world.resource_types:
            person.add(res, n)
            got[res] = n
    world.emit("hunted", person.id, {"animal": a.id, "species": a.species, "got": got}, others)
