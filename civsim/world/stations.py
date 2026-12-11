"""Stations (M31): recipes that need a place to be made, as Valheim's workbench does.

A recipe with "station": "kiln" can only be crafted within RADIUS tiles of a kiln: a piece of that shape in
a centre slot (build grid), or a building of that type. Some stations have stand-ins: charcoal needs "fire",
which an open fire (building) or a hearth (piece) both provide. A burning station doesn't count.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from civsim.world.world import World

RADIUS = 2
ALIASES = {"fire": ("fire", "hearth")}


def kinds(station: str) -> tuple:
    return ALIASES.get(station, (station,))


def near(world: "World", pos, station: str) -> bool:
    names = kinds(station)
    for b in world.buildings.values():
        if b.type in names and not b.burning and world.distance(b.pos, pos) <= RADIUS:
            return True
    for (p, slot), part in world.placed.items():
        if part.shape in names and slot.startswith("centre@") and not part.burning \
                and world.distance(p, pos) <= RADIUS:
            return True
    return False
