"""A person as the world sees them: position, inventory, knowledge, energy.

Drives, mood and memory belong to the Mind, not here.
"""
from __future__ import annotations

from dataclasses import dataclass, field

Pos = tuple[int, int]

INVENTORY_CAP = 20
MAX_ENERGY = 10
REST_GAIN = 3


@dataclass(frozen=True)
class BodyRules:
    """Physical needs. Overridable per world via the `body` section of the world file."""
    max_satiety: int = 10
    max_health: int = 5
    hunger_every: int = 3        # lose 1 satiety every N turns
    starve_damage: int = 1       # health lost per turn at 0 satiety
    heal_every: int = 5          # regain 1 health every N turns ...
    heal_min_satiety: int = 6    # ... while satiety is at least this
    hunger: bool = True          # K0: False pauses hunger (fullness stays; nobody starves; eating still works)

    @classmethod
    def from_spec(cls, spec: dict | None) -> "BodyRules":
        return cls(**{k: v for k, v in (spec or {}).items() if k in cls.__dataclass_fields__})   # (body_clock reads the rest)


@dataclass
class Person:
    id: str
    name: str
    pos: Pos
    inventory: dict[str, int] = field(default_factory=dict)
    known_recipes: set[str] = field(default_factory=set)
    traits: list[str] = field(default_factory=list)
    energy: int = MAX_ENERGY
    capacity: int = INVENTORY_CAP
    satiety: int = 10
    health: int = 5
    alive: bool = True
    current_task: str | None = None
    genome: dict = field(default_factory=dict)
    born_turn: int = 0
    parents: tuple = ()
    generation: int = 0
    last_family_turn: int = -10_000
    hunger_acc: float = 0.0
    base_capacity: int = INVENTORY_CAP
    acquaintances: dict = field(default_factory=dict)   # person id -> trust at the start (a founding band)
    wet_until: int = -1           # soaked by rain until this turn (M30 climate)
    looks: dict | None = None     # cosmetic genes (civsim/evo/looks.py); not part of to_dict or the state hash
    shadow: dict | None = None    # life.shadow: a genome inherited like the real one that does nothing (a control)

    def count(self, name: str) -> int:
        return self.inventory.get(name, 0)

    def total_items(self) -> int:
        return sum(self.inventory.values())

    def space(self) -> int:
        # A1: iron lets you carry more. Never below 0: an heir (L5) or someone who lost a cart can hold more than
        # they could pick up, and "min(n, space())" would then ask for a negative amount (a soak crash at turn ~1,700)
        return max(0, self.capacity + self.__dict__.get("heft", 0) - self.total_items())

    def has_all(self, cost: dict[str, int]) -> bool:
        return all(self.count(k) >= v for k, v in cost.items())

    def add(self, name: str, n: int = 1) -> None:
        if n < 0:
            raise ValueError("use remove() for negative amounts")
        if n:
            self.inventory[name] = self.count(name) + n

    def remove(self, name: str, n: int = 1) -> None:
        have = self.count(name)
        if have < n:
            raise ValueError(f"{self.id} has {have} {name}, cannot remove {n}")
        if have == n:
            del self.inventory[name]
        else:
            self.inventory[name] = have - n

    def remove_all(self, cost: dict[str, int]) -> None:
        for k, v in cost.items():
            self.remove(k, v)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "pos": list(self.pos),
            "inventory": dict(sorted(self.inventory.items())),
            "known_recipes": sorted(self.known_recipes),
            "energy": self.energy,
            "capacity": self.capacity,
            "satiety": self.satiety,
            "health": self.health,
            "alive": self.alive,
            "born": self.born_turn,
            **({"places": {k: dict(v) for k, v in sorted(self.__dict__["places"].items())}}
               if self.__dict__.get("places") else {}),                     # T6: landmarks seen or heard of
            **({"depth": self.__dict__["depth"]} if self.__dict__.get("depth") else {}),   # T7: underground
            **({"held": dict(sorted(self.__dict__["held"].items()))} if self.__dict__.get("held") else {}),   # B2
            **({"insight": dict(sorted(self.__dict__["insight"].items()))} if self.__dict__.get("insight") else {}),   # T2
            **({"doing": {k: v for k, v in self.__dict__["activity"].items() if k in ("action", "params", "until")}}
               if self.__dict__.get("activity") else {}),                    # C3: what they're busy with
            **({"energy_frac": self.__dict__["_energy_frac"]} if self.__dict__.get("_energy_frac") else {}),   # C4
            **({"skills": {k: round(v, 1) for k, v in sorted(self.__dict__["skills"].items()) if v >= 0.5}}
               if self.__dict__.get("skills") else {}),                      # W1
            **({"designs": sorted(self.__dict__["designs"])} if self.__dict__.get("designs") else {}),   # K1
            **({"talent": list(self.__dict__["talent"])} if self.__dict__.get("talent") else {}),   # A1-A3: magic
            **({"burning": list(self.__dict__["burning"])} if self.__dict__.get("burning") else {}),
            **({"magus": True} if self.__dict__.get("magus") else {}),
            **({"reserves": {k: v for k, v in sorted(self.__dict__["reserves"].items()) if v}}
               if any(self.__dict__.get("reserves", {}).values()) else {}),
            "parents": list(self.parents),
            "generation": self.generation,
        }
