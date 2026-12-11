"""Person genomes: a small set of numeric genes, each with a consumer and a cost.

| gene                                   | effect                                                    | cost                          |
| curiosity, social, ambition, hunger,   | how fast that drive builds and how urgent it gets         | time on one drive is time not |
|   rest, safety                         |                                                           |   spent on the others         |
| kin                                    | how fast the wish to start a family builds                | children cost food            |
| metabolism                             | pace of life: hunger and rest recovery x m,               | built in                      |
|                                        |   adulthood and lifespan / m                              |                               |
| vision                                 | how many tiles away they can see (1-3)                    | +15% hunger per tile above 2  |
| hue                                    | lineage colour only: a neutral gene, a reference for drift| none                          |

Day genes (E1 of docs/day-plan.md): only in worlds with real days (`gen --day`, `worldgen --day`), where founders
are given them; a genome without them never grows them, so older worlds draw no extra random numbers.

| chronotype                             | waking hour, 4 to 8 (routine.py)                          | none: a second neutral gene   |
| diligence                              | working hours, 5 to 10 a day                              | tires faster awake (×gene)    |
| hands, mind, vigour                    | how fast making / scholarship / land and building skills  | +15% hunger per point above   |
|                                        |   are learned (skills.py)                                 |   3 in all (a costly body)    |
"""
from __future__ import annotations

import random

DRIVE_GENES = ("curiosity", "social", "ambition", "hunger", "rest", "safety", "kin")
GENES: dict[str, tuple[float, float, float]] = {       # name -> (low, high, default)
    **{g: (0.4, 2.5, 1.0) for g in DRIVE_GENES},
    "metabolism": (0.6, 1.6, 1.0),
    "vision": (1.0, 3.0, 2.0),
    "hue": (0.0, 1.0, 0.5),
}
DAY_GENES: dict[str, tuple[float, float, float]] = {   # E1: only where founders were given them
    "chronotype": (0.0, 1.0, 0.5),
    "diligence": (0.6, 1.25, 1.0),
    "hands": (0.6, 1.6, 1.0),
    "mind": (0.6, 1.6, 1.0),
    "vigour": (0.6, 1.6, 1.0),
}
ALL_GENES = {**GENES, **DAY_GENES}
APTITUDE_COST = 0.15
DAY_WORDS = {"chronotype": ("a night owl", "an early riser"), "diligence": ("hard-working", "leisurely"),
             "hands": ("deft", "clumsy"), "mind": ("bookish", "unlettered"), "vigour": ("strong", "slight")}
VISION_COST = 0.15
MUTATION_RATE = 0.25      # chance each gene mutates in a child
MUTATION_SIGMA = 0.12     # size of a mutation, as a fraction of the gene's range

WORDS = {   # gene -> (word when high, word when low)
    "curiosity": ("curious", "incurious"), "social": ("social", "solitary"),
    "ambition": ("industrious", "easygoing"), "hunger": ("hoards food", "eats lightly"),
    "rest": ("needs rest", "tireless"), "safety": ("cautious", "bold"),
    "kin": ("family-minded", "independent"), "metabolism": ("fast-living", "slow-living"),
}


def default_genome() -> dict[str, float]:
    return {g: d for g, (_, _, d) in GENES.items()}


def clamp(genome: dict[str, float]) -> dict[str, float]:
    out = default_genome()
    for g, (lo, hi, _) in GENES.items():
        if g in genome:
            out[g] = round(max(lo, min(hi, float(genome[g]))), 4)
    for g, (lo, hi, _) in DAY_GENES.items():          # E1: kept when present, never added
        if g in genome:
            out[g] = round(max(lo, min(hi, float(genome[g]))), 4)
    return out


def with_day_genes(genome: dict, rng: random.Random, spread: float = 0.5) -> dict[str, float]:
    """E1: a genome given the day genes (founders of a world with real days), drawn on the caller's stream."""
    out = dict(genome)
    for g, (lo, hi, d) in DAY_GENES.items():
        if g not in out:
            out[g] = d + spread * (rng.uniform(lo, hi) - d)
    return clamp(out)


def genes_of(genome: dict) -> dict:
    """The genes this genome carries (the day genes only where present)."""
    return {g: r for g, r in ALL_GENES.items() if g in genome}


def from_traits(traits: list[str], hue: float = 0.5) -> dict[str, float]:
    """Genome for a hand-written person: the old trait keywords become drive genes."""
    from civsim.mind.drives import trait_multipliers
    mult = trait_multipliers(traits)
    return clamp({**{g: mult.get(g, 1.0) for g in DRIVE_GENES}, "hue": hue})


def random_genome(rng: random.Random, spread: float = 1.0) -> dict[str, float]:
    """A random genome; spread 0 gives the default, 1 covers the full range."""
    out = {}
    for g, (lo, hi, d) in GENES.items():
        v = rng.uniform(lo, hi)
        out[g] = d + spread * (v - d)
    out["hue"] = rng.random()
    return clamp(out)


def crossover(a: dict, b: dict, rng: random.Random) -> dict[str, float]:
    out = {g: (a if rng.random() < 0.5 else b)[g] for g in GENES}
    for g in DAY_GENES:                               # E1: only when both parents carry them
        if g in a and g in b:
            out[g] = (a if rng.random() < 0.5 else b)[g]
    return out


def mutate(genome: dict, rng: random.Random, rate: float = MUTATION_RATE,
           sigma: float = MUTATION_SIGMA) -> dict[str, float]:
    out = dict(genome)
    for g, (lo, hi, _) in GENES.items():
        if rng.random() < rate:
            out[g] = out[g] + rng.gauss(0, sigma * (hi - lo))
            if g == "hue":
                out[g] %= 1.0
    for g, (lo, hi, _) in DAY_GENES.items():
        if g in out and rng.random() < rate:
            out[g] = out[g] + rng.gauss(0, sigma * (hi - lo))
    return clamp(out)


def child_genome(a: dict, b: dict, rng: random.Random, rate: float = MUTATION_RATE,
                 sigma: float = MUTATION_SIGMA) -> dict[str, float]:
    return mutate(crossover(a, b, rng), rng, rate, sigma)


def hunger_rate(genome: dict) -> float:
    """Multiplier on how fast this body gets hungry."""
    rate = genome["metabolism"] * (1 + VISION_COST * (vision(genome) - 2))
    if "hands" in genome:                             # E1: aptitudes are a costly body
        rate *= 1 + APTITUDE_COST * max(0.0, genome["hands"] + genome.get("mind", 1) + genome.get("vigour", 1) - 3)
    return rate


def vision(genome: dict) -> int:
    return int(max(1, min(3, round(genome["vision"]))))


def describe(genome: dict) -> list[str]:
    """Trait words for display and LLM prompts, from bucketed genes."""
    words = []
    for g, (high, low) in WORDS.items():
        lo, hi, d = GENES[g]
        if genome[g] >= d + 0.3 * (hi - d):
            words.append(high)
        elif genome[g] <= d - 0.5 * (d - lo):
            words.append(low)
    if vision(genome) != 2:
        words.append("sharp-eyed" if vision(genome) > 2 else "short-sighted")
    for g, (high, low) in DAY_WORDS.items():
        if g in genome:
            lo, hi, d = DAY_GENES[g]
            if genome[g] >= d + 0.4 * (hi - d):
                words.append(high)
            elif genome[g] <= d - 0.4 * (d - lo):
                words.append(low)
    return words or ["ordinary"]
