"""Drives: numeric needs (0 = satisfied, 1 = desperate) that drift every turn.

Body drives (hunger, rest, safety) are read from the body's state in the observation.
Psychological drives (curiosity, social, ambition) drift upward on their own and are
satisfied by what actually happened (events). Traits scale both drift and urgency, so
two people in the same world end up wanting different things.
"""
from __future__ import annotations

from dataclasses import dataclass, field

BODY_DRIVES = ("hunger", "rest", "safety")
PSYCH_DRIVES = ("curiosity", "social", "ambition", "kin")
DRIVES = BODY_DRIVES + PSYCH_DRIVES

BASE_DRIFT = {"curiosity": 0.025, "social": 0.015, "ambition": 0.02, "kin": 0.012}
CRISIS_GAIN = 4.0   # body-drive urgency multiplier at value 1.0 is (1 + CRISIS_GAIN)
BASE_WEIGHT = {"hunger": 1.6, "rest": 1.3, "safety": 1.4, "curiosity": 1.0, "social": 1.0, "ambition": 1.0,
               "kin": 1.0}
START = {"curiosity": 0.3, "social": 0.2, "ambition": 0.2}

# How much an event satisfies a psychological drive (subtracted, clamped at 0).
SATISFACTION = {
    "new_tile": {"curiosity": 0.12},
    "learned_recipe": {"curiosity": 0.3, "ambition": 0.1},
    "talked": {"social": 0.35},
    "talked_to_me": {"social": 0.2},
    "trade_completed": {"social": 0.2, "ambition": 0.15},
    "gathered": {"ambition": 0.03},
    "crafted": {"ambition": 0.5},
    "built": {"ambition": 0.6},
    "placed": {"ambition": 0.2},
    "shaped": {"ambition": 0.1},
    "born": {"kin": 1.0, "social": 0.3},
}

# Trait keyword -> multiplier on a drive's drift and urgency. Matched as substrings, case-insensitive.
TRAIT_MODIFIERS: dict[str, dict[str, float]] = {
    "curious": {"curiosity": 1.6},
    "bored": {"curiosity": 1.4},
    "making things": {"ambition": 1.7},
    "impatient": {"curiosity": 1.2, "ambition": 1.2},
    "ambitious": {"ambition": 1.5},
    "cautious": {"safety": 1.5, "curiosity": 0.6},
    "hoards food": {"hunger": 1.4},
    "social": {"social": 1.8},
    "bargain": {"social": 1.2, "ambition": 1.2},
    "shy": {"social": 0.5},
    "lazy": {"rest": 1.5, "ambition": 0.6},
}


def trait_multipliers(traits: list[str]) -> dict[str, float]:
    mult = {d: 1.0 for d in DRIVES}
    for trait in traits:
        t = trait.lower()
        for key, mods in TRAIT_MODIFIERS.items():
            if key in t:
                for d, m in mods.items():
                    mult[d] *= m
    return mult


def _clamp(x: float) -> float:
    return max(0.0, min(1.0, x))


@dataclass
class Drives:
    traits: list[str] = field(default_factory=list)
    values: dict[str, float] = field(default_factory=dict)
    mult: dict[str, float] = field(default_factory=dict)
    extra: dict[str, float] = field(default_factory=dict)   # learned multipliers (interests), set by the Mind

    def m(self, d: str) -> float:
        return self.mult[d] * self.extra.get(d, 1.0)

    def __post_init__(self):
        self.mult = trait_multipliers(self.traits)
        if not self.values:
            self.values = {d: START.get(d, 0.0) for d in DRIVES}

    def update(self, obs: dict, new_tiles: int = 0) -> None:
        me = obs["self"]
        self.values["hunger"] = _clamp(1 - me["satiety"] / me["max_satiety"])
        self.values["rest"] = _clamp(1 - me["energy"] / me["max_energy"])
        self.values["safety"] = _clamp(1 - me["health"] / me["max_health"])
        danger = [a["distance"] for a in obs.get("animals_nearby", []) if a.get("danger")]
        if danger:                                        # a predator close by is frightening
            fear = 0.85 if min(danger) <= 1 else 0.55
            self.values["safety"] = max(self.values["safety"], fear)

        for d in PSYCH_DRIVES:
            if d == "kin" and not me.get("ready"):         # the wish for a family builds in adults without a newborn
                continue
            self.values[d] = _clamp(self.values[d] + BASE_DRIFT[d] * self.m(d))

        for kind in self._event_kinds(obs, new_tiles):
            for d, amount in SATISFACTION.get(kind, {}).items():
                self.values[d] = _clamp(self.values[d] - amount)

    @staticmethod
    def _event_kinds(obs: dict, new_tiles: int) -> list[str]:
        me = obs["self"]["id"]
        kinds = ["new_tile"] * new_tiles
        for e in obs.get("last_events", []):
            if e["kind"] == "talked" and e["actor"] != me:
                kinds.append("talked_to_me")
            elif e["kind"] == "born" and me in e["data"]["parents"]:
                kinds.append("born")
            elif e["kind"] == "trade_completed" or e["actor"] == me:
                kinds.append(e["kind"])
        return kinds

    def urgency(self) -> dict[str, float]:
        """Body drives escalate steeply near 1 so no personality can out-want survival."""
        out = {}
        for d in DRIVES:
            v = self.values[d]
            u = v * BASE_WEIGHT[d] * self.m(d)
            if d in BODY_DRIVES:
                u *= 1 + CRISIS_GAIN * v ** 3
            out[d] = u
        return out

    def ranked(self) -> list[tuple[str, float]]:
        return sorted(self.urgency().items(), key=lambda kv: (-kv[1], kv[0]))

    def to_dict(self) -> dict:
        return {d: round(v, 3) for d, v in self.values.items()}
