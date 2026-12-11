"""Birth, ageing and death. Enabled by a `life` section in the world file.

Reproduction is deliberately abstract: two adults who both choose `start_family` with each
other (a proposal, then consent within a few turns) have a child, who inherits a mix of their
genes with mutation. Nothing computes fitness; who survives and raises children is the selection.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from civsim.body.person import Person
from civsim.evo import genome as G
from civsim.evo import looks

if TYPE_CHECKING:
    from civsim.world.world import World

SYLLABLES = ["a", "be", "ca", "do", "el", "fa", "gi", "ha", "il", "jo", "ka", "le", "mi", "no",
             "or", "pa", "ri", "sa", "to", "ul", "va", "wen", "ya", "zo", "bri", "den", "lu", "ne"]


@dataclass(frozen=True)
class LifeRules:
    lifespan: int = 700             # turns, before metabolism scaling
    adult_age: int = 100
    cooldown: int = 60              # turns between children, per parent
    min_satiety: int = 6
    child_cost: int = 3             # satiety each parent gives up
    hut_radius: int = 2
    proposal_turns: int = 10
    max_population: int = 200       # safety net only; food limits numbers at roughly 70-100 on a 16x12 map
    old_age_death: float = 0.02     # chance per turn once past lifespan
    inheritance: str = "genetic"    # "genetic" | "neutral" (genes from two random living people)
    inherit_knowledge: bool = False
    mutation_rate: float = G.MUTATION_RATE
    mutation_sigma: float = G.MUTATION_SIGMA
    child_capacity: int = 10
    apprentice_rate: float = 0.0    # chance per turn a child next to a parent learns one of their recipes
    shadow: bool = False            # each child also carries a shadow genome: same parents, no effect (control)
    upbringing: int = 0             # recipes a child has picked up from living parents by coming of age (0 = off)

    @classmethod
    def from_spec(cls, spec: dict | None, day_length: int = 10) -> "LifeRules | None":
        """L4: with "in_days": true, lifespan, adult_age and cooldown are in days (times the day length), so a
        longer day doesn't shorten lives."""
        if spec is None:
            return None
        spec = dict(spec)
        if spec.pop("in_days", False):
            for k in ("lifespan", "adult_age", "cooldown"):
                spec[k] = round(spec.get(k, getattr(cls, k)) * day_length)
        return cls(**spec)


def age(world: "World", p: Person) -> int:
    return world.turn - p.born_turn


def adult_age(world: "World", p: Person) -> float:
    return world.life.adult_age / p.genome.get("metabolism", 1.0)


def lifespan(world: "World", p: Person) -> float:
    return world.life.lifespan / p.genome.get("metabolism", 1.0)


def is_adult(world: "World", p: Person) -> bool:
    return world.life is None or age(world, p) >= adult_age(world, p)


def fertile(world: "World", p: Person) -> bool:
    L = world.life
    return (L is not None and p.alive and is_adult(world, p) and p.satiety >= L.min_satiety
            and world.turn - p.last_family_turn >= L.cooldown)


def ready(world: "World", p: Person) -> bool:
    """Adult and not caring for a newborn (whether or not they are fed enough right now)."""
    return (world.life is not None and p.alive and is_adult(world, p)
            and world.turn - p.last_family_turn >= world.life.cooldown)


def near_hut(world: "World", p: Person) -> bool:
    r = world.life.hut_radius
    return any(b.type == "hut" and world.distance(p.pos, b.pos) <= r for b in world.buildings.values())


def close_kin(a: Person, b: Person) -> bool:
    if a.id in b.parents or b.id in a.parents:
        return True
    return bool(a.parents) and set(a.parents) == set(b.parents)      # full siblings


def family_error(world: "World", me: Person, other: Person) -> str | None:
    L = world.life
    if L is None:
        return "families are not part of this world"
    for p, who in ((me, "you are"), (other, f"{other.name} is")):
        if not is_adult(world, p):
            return f"{who} too young"
        if p.satiety < L.min_satiety:
            return f"{who} not well fed enough"
        if world.turn - p.last_family_turn < L.cooldown:
            return f"{who} still caring for a newborn"
    if close_kin(me, other):
        return "you are close family"
    if not (near_hut(world, me) or near_hut(world, other)):
        return "there is no hut nearby to raise a child in"
    if len(world.living_ids()) >= L.max_population:
        return "the land is too crowded"
    return None


def proposals_to(world: "World", pid: str) -> list[str]:
    L = world.life
    return sorted(frm for (frm, to), t in world.proposals.items()
                  if to == pid and world.turn - t <= L.proposal_turns and world.people[frm].alive)


def start_family(world: "World", me: Person, other: Person) -> None:
    key = (other.id, me.id)
    if key in world.proposals and world.turn - world.proposals[key] <= world.life.proposal_turns:
        del world.proposals[key]
        world.proposals.pop((me.id, other.id), None)
        birth(world, other, me)
    else:
        world.proposals[(me.id, other.id)] = world.turn
        world.emit("family_proposed", me.id, {"to": other.id}, [other.id])


def birth(world: "World", a: Person, b: Person) -> Person:
    L, rng = world.life, world.rng
    if L.inheritance == "neutral":                    # control: genes unrelated to who reproduced
        donors = rng.sample(world.living_ids(), 2) if len(world.living_ids()) >= 2 else [a.id, b.id]
        ga, gb = world.people[donors[0]].genome, world.people[donors[1]].genome
    else:
        ga, gb = a.genome, b.genome
    genome = G.child_genome(ga, gb, rng, L.mutation_rate, L.mutation_sigma)
    spots = [p for p in world.neighbors(b.pos) if world.walkable(p)]
    free = [p for p in spots if not any(o.alive and o.pos == p for o in world.people.values())]
    pos = rng.choice(free or spots or [b.pos])
    cid = world.next_id("c")
    name = _name(world)
    child = Person(id=cid, name=name, pos=pos, genome=genome, traits=G.describe(genome),
                   known_recipes=set(a.known_recipes | b.known_recipes) if L.inherit_knowledge else set(),
                   satiety=6, health=world.body.max_health, born_turn=world.turn,
                   parents=(a.id, b.id), generation=max(a.generation, b.generation) + 1,
                   capacity=L.child_capacity, base_capacity=L.child_capacity,
                   looks=looks.child(a.looks, b.looks, world.seed, cid))
    if world.spec.get("tech"):                       # T1: everyone grows up knowing the Stone Age
        from civsim.world import tech
        child.known_recipes |= tech.common_knowledge(world)
    for p in (a, b):
        p.satiety = max(0, p.satiety - L.child_cost)
        p.last_family_turn = world.turn
    if L.shadow:                                      # on its own stream: the run is the same with it on or off
        child.shadow = G.child_genome(a.shadow or a.genome, b.shadow or b.genome,
                                      looks.stream(world.seed, "shadow", cid), L.mutation_rate, L.mutation_sigma)
    world.add_person(child)
    world.emit("born", b.id, {"child": cid, "name": name, "parents": [a.id, b.id], "genome": genome,
                              "looks": child.looks,
                              "generation": child.generation, "pos": list(pos)}, [a.id, cid])
    home = a.__dict__.get("home_at") or b.__dict__.get("home_at")   # born in a daughter village: it's home
    if home is not None:
        child.__dict__["home_at"] = list(home)
    return child


def _name(world: "World") -> str:
    used = {p.name for p in world.people.values()}
    for _ in range(50):
        name = "".join(world.rng.choice(SYLLABLES) for _ in range(world.rng.choice((2, 2, 3)))).capitalize()
        if name not in used:
            return name
    return f"Child{len(world.people)}"


def _upbringing(world: "World", p: Person, n: int) -> None:
    """A child grows up watching their parents work: at coming of age they know up to n of the recipes their
    living parents know, the ones the parents share first, then the rest by the world's own stream."""
    parents = [world.people[q] for q in p.parents if q in world.people and world.people[q].alive]
    counts: dict[str, int] = {}
    tech_on = bool(world.spec.get("tech"))
    if tech_on:                                      # T7: ideas have their own path (tech.upbring)
        from civsim.world import tech
        tech.upbring(world, p, parents)
    for t in parents:
        for r in t.known_recipes - p.known_recipes:
            if tech_on and world.recipes.get(r) is not None and world.recipes[r].kind == "idea":
                continue
            counts[r] = counts.get(r, 0) + 1
    if not counts:
        return
    shared = sorted(r for r, c in counts.items() if c > 1)
    rest = sorted(r for r, c in counts.items() if c == 1)
    world.rng.shuffle(shared)
    world.rng.shuffle(rest)
    for r in (shared + rest)[:n]:
        p.known_recipes.add(r)
        world.emit("learned_recipe", p.id, {"recipe": r, "from": next(t.id for t in parents if r in t.known_recipes),
                                             "upbringing": True})


def tick(world: "World") -> None:
    """Coming of age and death from old age. Called at the end of every turn."""
    L = world.life
    for pid in world.living_ids():
        p = world.people[pid]
        if p.base_capacity == L.child_capacity and p.parents and is_adult(world, p):
            p.base_capacity = 20
            p.capacity += 20 - L.child_capacity
            world.emit("came_of_age", pid, {})
            if L.upbringing:
                _upbringing(world, p, L.upbringing)
        if age(world, p) > lifespan(world, p) and world.rng.random() < L.old_age_death:
            world.kill(pid, "old age")
            continue
        if L.apprentice_rate and p.parents and world.rng.random() < L.apprentice_rate:
            teachers = [world.people[q] for q in p.parents
                        if q in world.people and world.people[q].alive and world.distance(world.people[q].pos, p.pos) <= 1]
            known = sorted({r for t in teachers for r in t.known_recipes} - p.known_recipes)
            if world.spec.get("tech"):                 # T7: an idea only once you know what it builds on
                from civsim.world import tech
                known = [r for r in known if tech.teachable(world, p, r)]
            if known:
                r = world.rng.choice(known)
                p.known_recipes.add(r)
                world.emit("learned_recipe", pid, {"recipe": r, "from": next(t.id for t in teachers if r in t.known_recipes),
                                                   "watching": True})
    if world.turn % 50 == 0:
        world.proposals = {k: t for k, t in world.proposals.items() if world.turn - t <= L.proposal_turns}
