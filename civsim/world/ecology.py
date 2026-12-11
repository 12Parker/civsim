"""A living world: resources grow like populations, spread, and can be wiped out locally.

Enabled by an `ecology` section in the world file, e.g.
    "ecology": {"berries": {"growth": 0.25, "spread": 0.04}, "fish": {...}, "wood": {...}},
    "seasons": {"days_per_season": 3, "amplitude": 0.5}
A resource's ecology entry may list "seasons": ["spring", "summer"] to grow only then.

Per turn, for each tile and each listed resource (n = amount, cap = the tile's maximum):
- 0 < n < cap: gains 1 with probability growth x season x 4 x (n/cap) x (1 - n/cap) (logistic:
  fastest when half full), with a floor so a single survivor can still recover.
- n == 0: the tile is barren. It is recolonised with probability spread x season per
  neighbouring tile that still holds the resource.
Tiles with their own regrowth (farms) keep their steady timer instead.
"""
from __future__ import annotations

import math
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from civsim.world.world import World

SEASONS = ("spring", "summer", "autumn", "winter")
MIN_GROWTH_SHAPE = 0.35


def season(world: "World") -> tuple[str, float]:
    return season_at(world, world.turn)


def _season_length(world: "World") -> int | None:
    cfg = world.spec.get("seasons")
    return max(1, int(cfg.get("days_per_season", 3))) * world.day_length if cfg else None


def season_at(world: "World", turn: int) -> tuple[str, float]:
    cfg = world.spec.get("seasons")
    if not cfg:
        return "summer", 1.0
    name = SEASONS[(turn // _season_length(world)) % 4]
    a = float(cfg.get("amplitude", 0.5))
    return name, {"spring": 1.0, "summer": 1.0 + a, "autumn": 1.0, "winter": max(0.0, 1.0 - a)}[name]


def season_end(world: "World", turn: int) -> float:
    """The first turn of the next season (infinite without seasons)."""
    length = _season_length(world)
    return math.inf if length is None else (turn // length + 1) * length


def tick(world: "World", next_turn: int) -> None:
    eco = world.spec["ecology"]
    now, mult = season(world)
    rng = world.rng
    grows = []
    from civsim.world import commons, dormancy
    shared = commons.tiles(world)                             # B2: commons grow as a whole, at dawn
    for pos in dormancy.ticking_tiles(world):
        tile = world.tiles[pos]
        for res, cap in tile.max_resources.items():
            if shared and (pos, res) in shared:
                continue
            if res in tile.regen_every:                       # cultivated: steady timer
                every = tile.regen_every[res]
                if every and next_turn % every == 0 and tile.resources.get(res, 0) < cap:
                    grows.append((tile, res))
                continue
            cfg = eco.get(res)
            if not cfg or cap <= 0:
                continue
            if "seasons" in cfg and now not in cfg["seasons"]:     # grows only in some seasons
                continue
            n = tile.resources.get(res, 0)
            if n >= cap:
                continue
            if n > 0:
                shape = max(MIN_GROWTH_SHAPE, 4 * (n / cap) * (1 - n / cap))
                p = cfg.get("growth", 0.0) * mult * shape
            else:
                k = sum(1 for q in world.neighbor_cache[pos] if world.tiles[q].resources.get(res, 0) > 0)
                p = cfg.get("spread", 0.0) * mult * k
            if p > 0 and rng.random() < p:
                grows.append((tile, res))
    for tile, res in grows:                                    # apply after, so order doesn't matter
        tile.resources[res] = tile.resources.get(res, 0) + 1
