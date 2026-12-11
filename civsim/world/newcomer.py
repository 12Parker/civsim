"""A newcomer: someone who walks into the world from outside (god `{"do": "arrive", "name", "pos"?}`), for the
player to be themselves in it rather than take over someone who lives there.

They arrive as a grown stranger with a little food and the common knowledge of the age, and join the people of
whoever lives nearest (they're "one of us" by the end of the day, but nobody knows them yet: no acquaintances,
no family). Everyone within sight sees them arrive (`arrived`). The server plays them at once (`play: {be}`).
"""
from __future__ import annotations

import re
from typing import TYPE_CHECKING

from civsim.body.person import Person
from civsim.evo import genome as G
from civsim.evo import looks as L

if TYPE_CHECKING:
    from civsim.world.world import World

NAME_MAX = 24
TRAITS = ["open-minded", "curious about people"]
FOOD = ("berries", "meat", "fish", "roots", "bread")
SEE = 8


def clean_name(text) -> str:
    t = re.sub(r"[^A-Za-z' -]", "", str(text or "")).strip()
    return " ".join(w[:1].upper() + w[1:] for w in t.split())[:NAME_MAX]


def validate(world: "World", cmd: dict) -> str | None:
    name = clean_name(cmd.get("name"))
    if not name:
        return "the newcomer needs a name (letters)"
    if any(p.name.lower() == name.lower() and p.alive for p in world.people.values()):
        return f"someone called {name} already lives here"
    pos = cmd.get("pos")
    if pos is not None:
        if not isinstance(pos, (list, tuple)) or len(pos) != 2 or not world.in_bounds(tuple(pos)) \
                or not world.walkable(tuple(pos)):
            return "pos must be a walkable tile"
    return None


def _start(world: "World", pos) -> tuple:
    if pos is not None:
        return tuple(pos)
    from civsim.world.party import _start as party_start
    return party_start(world)


def spawn(world: "World", cmd: dict):
    """Bring the newcomer in now (validated first). Returns the `arrived` event."""
    from civsim.world import landmarks
    at = _start(world, cmd.get("pos"))
    name = clean_name(cmd["name"])
    pid = world.next_id("y")
    adult = int(((world.life.adult_age if world.life else 100) + 10) * 1.1)
    p = Person(id=pid, name=name, pos=at, traits=list(TRAITS), genome=G.from_traits(TRAITS, hue=0.58),
               satiety=world.body.max_satiety, health=world.body.max_health, born_turn=world.turn - adult,
               known_recipes=set())
    if world.spec.get("tech"):
        from civsim.world import tech
        p.known_recipes |= tech.common_knowledge(world)
    for f in [f for f in FOOD if f in world.resource_types or f in world.items][:2]:
        p.add(f, 4)
    p.looks = L.child(None, None, world.seed, pid)
    near = sorted((world.distance(world.people[q].pos, at), q) for q in world.living_ids())
    world.add_person(p)
    if near:                                            # one of the people who live nearest
        band = landmarks.band(world, near[0][1])
        landmarks.band(world, pid)
        world.__dict__["_bands"][pid] = band
    seen = [q for q in world.living_ids() if q != pid and world.distance(world.people[q].pos, at) <= SEE]
    return world.emit("arrived", pid, {"name": name, "pos": list(at)}, seen)
