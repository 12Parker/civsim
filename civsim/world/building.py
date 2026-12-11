"""Buildings placed on tiles. Effects come from the recipe; material, hit points and fire from elements.py."""
from __future__ import annotations

from dataclasses import dataclass

Pos = tuple[int, int]


@dataclass
class Building:
    id: str
    type: str
    owner_id: str
    pos: Pos
    built_turn: int
    material: str | None = None    # what its walls are made of (worlds with a "materials" section)
    hp: int = 0                    # hit points from the material's strength; 0 = can't be damaged
    burning: bool = False
    wet_until: int = -1            # soaked by rain or dousing: won't catch fire until after this turn

    def to_dict(self) -> dict:
        d = {"id": self.id, "type": self.type, "owner_id": self.owner_id,
             "pos": list(self.pos), "built_turn": self.built_turn}
        if self.material:
            d.update(material=self.material, hp=self.hp, burning=self.burning)
        if getattr(self, "old", False):
            d["old"] = True                          # a stronghold of an older age
        return d
