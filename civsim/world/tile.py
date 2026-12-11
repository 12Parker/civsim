"""Terrain types and map tiles."""
from __future__ import annotations

from dataclasses import dataclass, field

Pos = tuple[int, int]


@dataclass(frozen=True)
class TerrainType:
    symbol: str
    name: str
    walkable: bool
    buildable: bool
    resources: dict[str, int] = field(default_factory=dict)


@dataclass
class Tile:
    pos: Pos
    terrain: str
    resources: dict[str, int]
    max_resources: dict[str, int]
    building_id: str | None = None
    regen_every: dict[str, int] = field(default_factory=dict)   # per-tile overrides (e.g. farms)
    elevation: int | None = None                                 # 0-9, for worlds with an "elevation" map

    def to_dict(self) -> dict:
        d = {
            "pos": list(self.pos),
            "terrain": self.terrain,
            "resources": {k: v for k, v in self.resources.items() if v > 0},
            "building_id": self.building_id,
        }
        if self.elevation is not None:
            d["elevation"] = self.elevation
        return d


def load_terrain(spec: dict) -> dict[str, TerrainType]:
    out = {}
    for symbol, cfg in spec.items():
        if len(symbol) != 1:
            raise ValueError(f"terrain symbol must be one character, got {symbol!r}")
        out[symbol] = TerrainType(
            symbol=symbol,
            name=cfg["name"],
            walkable=cfg["walkable"],
            buildable=cfg["buildable"],
            resources=dict(cfg.get("resources", {})),
        )
    return out
