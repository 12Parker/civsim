"""Run a world with rule bots and measure what happened."""
from __future__ import annotations

import statistics
import time

from civsim.evo.genome import ALL_GENES
from civsim.sim.runner import build_minds, step
from civsim.world.world import World

SAMPLE_EVERY = 25


def evaluate(spec: dict, turns: int, seed: int | None = None, backend: str = "rule", logger=None) -> dict:
    world = World(spec, seed=seed)
    minds = build_minds(world, backend)
    t0 = time.monotonic()
    births = trades = 0
    deaths: dict[str, int] = {}
    pop, genes, shadow, knowledge = [], [], [], []
    person_turns = extinct_at = 0
    for t in range(turns):
        events = step(world, minds, logger)
        for e in events:
            k = e["kind"]
            if k == "born":
                births += 1
            elif k == "died":
                deaths[e["data"]["cause"]] = deaths.get(e["data"]["cause"], 0) + 1
            elif k == "trade_completed":
                trades += 1
        living = world.living_ids()
        person_turns += len(living)
        if t % SAMPLE_EVERY == 0 or t == turns - 1:
            pop.append(len(living))
            if living:
                carried = [g for g in ALL_GENES if all(g in world.people[p].genome for p in living)]   # E1: day genes too
                genes.append({g: statistics.mean(world.people[p].genome[g] for p in living) for g in carried})
                shadow.append({g: statistics.mean((world.people[p].shadow or world.people[p].genome).get(
                    g, world.people[p].genome[g]) for p in living) for g in carried})
                knowledge.append(statistics.mean(len(world.people[p].known_recipes) for p in living))
        if not living:
            extinct_at = t + 1
            break
    living = world.living_ids()
    lived = extinct_at or turns
    return {
        "turns": lived, "extinct": bool(extinct_at), "persistence": lived / turns,
        "person_turns": person_turns, "final_pop": len(living), "peak_pop": max(pop), "mean_pop": person_turns / lived,
        "pop": pop, "births": births, "deaths": deaths,
        "max_generation": max((p.generation for p in world.people.values()), default=0),
        "living_generation": statistics.mean(world.people[p].generation for p in living) if living else 0,
        "recipes_known": statistics.mean(knowledge) if knowledge else 0.0,
        "recipes_final": knowledge[-1] if knowledge else 0.0,
        "buildings": len(world.buildings), "trades": trades,
        "genes_start": genes[0] if genes else {}, "genes_end": genes[-1] if genes else {}, "genes": genes,
        "shadow_end": shadow[-1] if shadow else {},
        "seconds": time.monotonic() - t0,
    }
