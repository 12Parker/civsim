"""Item / tool types and their effects on actions."""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class ItemType:
    name: str
    gather_bonus: dict[str, int] = field(default_factory=dict)  # resource -> multiplier
    enables: tuple[str, ...] = ()                               # resources this tool unlocks
    travel: tuple[str, ...] = ()                                # terrains you can cross while carrying it
    properties: tuple[str, ...] = ()                            # qualities when used as a material
    hunt_bonus: float = 0.0                                     # added to the chance of landing a blow
    heal: int = 0                                               # L6: health restored when used (eat)
    carry: int = 0                                              # L6: more you can carry while you have one (a cart)
    guards: int = 0                                             # B2: held in the off hand, wounds from beasts this much less


def load_items(spec: dict) -> dict[str, ItemType]:
    return {
        name: ItemType(name=name,
                       gather_bonus=dict(cfg.get("gather_bonus", {})),
                       enables=tuple(cfg.get("enables", ())),
                       travel=tuple(cfg.get("travel", ())),
                       properties=tuple(cfg.get("properties", ())),
                       hunt_bonus=float(cfg.get("hunt_bonus", 0.0)),
                       heal=int(cfg.get("heal", 0)),
                       carry=int(cfg.get("carry", 0)),
                       guards=int(cfg.get("guards", 0)))
        for name, cfg in spec.items()
    }
