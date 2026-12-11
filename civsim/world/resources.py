"""Resource types: what can be gathered, from where, and how it regrows."""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class ResourceType:
    name: str
    food: bool = False
    nutrition: int = 0            # satiety restored by eating one unit
    regen_every: int = 0          # +1 per tile every N turns, up to the tile's starting amount; 0 = never
    gather_from: str = "tile"     # "tile" (stand on it) or "adjacent" (stand next to it, e.g. fish)
    requires_tool: str | None = None
    properties: tuple = ()        # e.g. ("sharp", "hard"): what the material is like (used by crafting)
    effects: dict = field(default_factory=dict, hash=False, compare=False)   # on eating, e.g. {"health": -2}


def load_resources(spec: dict) -> dict[str, ResourceType]:
    out = {}
    for name, cfg in spec.items():
        cfg = dict(cfg)
        cfg["properties"] = tuple(cfg.get("properties", ()))
        rt = ResourceType(name=name, **cfg)
        if rt.gather_from not in ("tile", "adjacent"):
            raise ValueError(f"resource {name}: gather_from must be 'tile' or 'adjacent'")
        if rt.food and rt.nutrition <= 0:
            raise ValueError(f"food resource {name} needs a positive nutrition")
        out[name] = rt
    return out
