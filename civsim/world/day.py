"""`gen --day` (docs/day-plan.md): a world whose days are real days.

Writes the `clock` section (C1: 15-minute turns, 96 a day) and converts what the generator wrote in turns of the old
day into days or hours, so a longer day doesn't make people younger or lives shorter: founders' ages, and the life
cycle (lifespan, coming of age, the wait between children) in days. The later tracks add their own sections here
(routines, skills, crafting hours, study hours).
"""
from __future__ import annotations


def rule(world, name: str, default: float = 1.0) -> float:
    """E4: a number of the day's rules from `day.rules` (evolved by civsim.evo.rules), else its default."""
    return float(((world.spec.get("day") or {}).get("rules") or {}).get(name, default))


def from_archive(spec: dict, rules_from: str | None = None, founders_from: str | None = None) -> dict:
    """E5: start a world from what evolution found. `rules_from`: an archive from civsim.evo.rules (the elite with the
    best fitness gives the day's rules). `founders_from`: a result from civsim.evo.search (`ga`'s best_genome, or a
    `genomes` list): founders take those genes (keeping their day genes and hue), each a little varied."""
    import json
    import random
    from pathlib import Path

    from civsim.evo import genome as G
    if rules_from:
        from civsim.evo.rules import apply_rules
        arch = json.loads(Path(rules_from).read_text())["archive"]
        best = max(arch.values(), key=lambda m: m["fitness"])
        apply_rules(spec, best["rules"])
        spec.setdefault("day", {})["rules_from"] = {"file": Path(rules_from).name, "fitness": best["fitness"]}
    if founders_from:
        res = json.loads(Path(founders_from).read_text())
        pool = res.get("genomes") or ([res["best_genome"]] if res.get("best_genome") else [])
        if not pool:
            raise ValueError(f"{founders_from} has no best_genome or genomes")
        rng = random.Random(f"founders-{spec.get('seed', 0)}")
        for i, p in enumerate(spec.get("people", [])):
            own = p.get("genome") or G.from_traits(p.get("traits", []), hue=(0.03 + 0.31 * i) % 1.0)
            evolved = {k: v for k, v in pool[i % len(pool)].items() if k in G.GENES and k != "hue"}
            p["genome"] = G.mutate({**own, **evolved}, rng, rate=0.3, sigma=0.05)
            p["traits"] = G.describe(p["genome"])
    return spec


def add_day(spec: dict, minutes_per_turn: int = 15) -> dict:
    from civsim.world import clock
    old = int(spec.get("day_length", 10))
    spec["clock"] = {"minutes_per_turn": minutes_per_turn, "day_start": 6, "legacy_minutes": 60}
    new = clock.day_length(spec["clock"])
    spec["day_length"] = new
    if "life" in spec and not spec["life"].get("in_days"):
        L = spec["life"]
        spec["life"] = {**L, "in_days": True, "lifespan": L.get("lifespan", 700) / old,
                        "adult_age": L.get("adult_age", 100) / old, "cooldown": L.get("cooldown", 60) / old}
    if "life" in spec:                             # chances per turn: the same chance per day as before
        L = spec["life"]
        for k, default in (("old_age_death", 0.02), ("apprentice_rate", 0.0)):
            if L.get(k, default):
                L[k] = round(L.get(k, default) * old / new, 6)
        L["proposal_turns"] = round(L.get("proposal_turns", 10) * new / old)
    import random

    from civsim.evo import genome as G
    rng = random.Random(f"day-genes-{spec.get('seed', 0)}")   # E1: founders' day genes (not world.rng)
    for i, p in enumerate(spec.get("people", [])):
        if p.get("age"):
            p["age"] = round(p["age"] * new / old)
        base = p["genome"] if "genome" in p else G.from_traits(p.get("traits", []), hue=(0.03 + 0.31 * i) % 1.0)
        p["genome"] = G.with_day_genes(base, rng)
    spec["day"] = {"routines": True, "forage": True, "calendar": True, "markets": True, "market_pool": True, "guilds": True, **({"animal_hours": True} if spec.get("animals") else {})}
    spec["skills"] = {}                            # W1-W2: skills; K1: crafting and building take hours
    from civsim.world.food import add_food
    add_food(spec)                                 # K2-K3: food chains, fields that grow when tended, spoilage
    from civsim.world.work import add_work
    add_work(spec)                                 # W3, W5, K4-K5: apprentices, orders, more to make
    from civsim.world.projects import add_projects
    add_projects(spec)                             # K6: projects that take days (cart, longboat, bell)
    from civsim.world.lessons import add_schools
    add_schools(spec)                              # R3: schools and universities, with technology
    return spec
