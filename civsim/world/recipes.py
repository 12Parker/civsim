"""Recipes: the small unlock graph. Items go in inventory; buildings go on tiles."""
from __future__ import annotations

from dataclasses import dataclass, field

KINDS = ("item", "building", "spell", "monument", "idea")   # monument: K4, from a blueprint; idea: tech (gen --tech)


@dataclass(frozen=True)
class Recipe:
    name: str
    kind: str
    cost: dict[str, int]
    requires_known: tuple[str, ...] = ()
    description: str = ""
    effects: dict = field(default_factory=dict)
    discover: dict | None = None      # {"requires_known": [...], "after": {"<event>[:<what>]": count}}
    needs: dict = field(default_factory=dict)   # property -> count: any materials with these qualities
    inventable: bool = False          # hidden until someone invents it by combining the right materials
    spacing: int = 0                  # buildings: no two of this type within this many tiles
    material: dict = field(default_factory=dict)   # buildings: {"slot": "wood", "options": [...]}
    station: str = ""                 # items (M31): only made within reach of this station, e.g. "kiln"
    makes: int = 1                    # items (M31): how many one craft makes
    era: str = ""                     # ideas (tech): the era it belongs to
    insight: int = 0                  # ideas: insight to learn it by study
    branch: str = ""                  # ideas: "arcana" for magic, which counts toward no era
    eureka: dict = field(default_factory=dict)   # ideas: counts of things done that take up to half off
    settlement: str = ""              # ideas: studied only in a settlement this big or bigger
    skill: str = ""                   # skills (W1): the skill making it uses (else worked out from what it costs)
    hours: float = 0.0                # K1: hours of work for a novice (else worked out from its cost)
    min_skill: dict = field(default_factory=dict)   # W2: {"smithing": 4}: levels needed to make it

    def to_dict(self) -> dict:
        d = {"kind": self.kind, "cost": dict(self.cost), "requires_known": list(self.requires_known),
             "description": self.description}
        if self.needs:
            d["needs"] = dict(self.needs)
        if self.spacing:
            d["spacing"] = self.spacing
        if getattr(self, "station", ""):
            d["station"] = self.station
        if getattr(self, "makes", 1) != 1:
            d["makes"] = self.makes
        if self.kind == "idea":
            d.update(era=self.era, insight=self.insight, **({"branch": self.branch} if self.branch else {}))
        if getattr(self, "material", None):
            d["materials"] = list(self.material.get("options", []))
            d["material_slot"] = self.material.get("slot")
        return d


def load_recipes(spec: dict) -> dict[str, Recipe]:
    out = {}
    for name, cfg in spec.items():
        if cfg["kind"] not in KINDS:
            raise ValueError(f"recipe {name}: kind must be one of {KINDS}")
        out[name] = Recipe(
            name=name,
            kind=cfg["kind"],
            cost=dict(cfg["cost"]),
            requires_known=tuple(cfg.get("requires_known", ())),
            description=cfg.get("description", ""),
            effects=dict(cfg.get("effects", {})),
            discover=cfg.get("discover"),
            needs=dict(cfg.get("needs", {})),
            inventable=bool(cfg.get("inventable", False)),
            spacing=int(cfg.get("spacing", 0)),
            material=dict(cfg.get("material", {})),
            station=str(cfg.get("station", "")),
            makes=int(cfg.get("makes", 1)),
            era=str(cfg.get("era", "")),
            insight=int(cfg.get("insight", 0)),
            branch=str(cfg.get("branch", "")),
            eureka=dict(cfg.get("eureka", {})),
            settlement=str(cfg.get("settlement", "")),
            skill=str(cfg.get("skill", "")),
            hours=float(cfg.get("hours", 0.0)),
            min_skill=dict(cfg.get("min_skill", {})),
        )
    for r in out.values():
        if r.material and (r.kind != "building" or r.material.get("slot") not in r.cost
                           or r.material["slot"] not in r.material.get("options", [])):
            raise ValueError(f"recipe {r.name}: material needs a building whose cost includes the slot, "
                             "and the slot among the options")
        deps = list(r.requires_known) + list((r.discover or {}).get("requires_known", []))
        for dep in deps:
            if dep not in out:
                raise ValueError(f"recipe {r.name} requires unknown recipe {dep}")
    return out
