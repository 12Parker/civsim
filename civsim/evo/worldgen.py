"""World genomes: a handful of numbers that generate a whole hex world.

    spec = generate(WORLD_DEFAULT, seed=1)        # a dict in world-file format
    World(spec)

The generated world has ecology, seasons and the life cycle switched on. Terrain comes from
smoothed noise; founders start together in a camp on the largest stretch of connected land.
"""
from __future__ import annotations

import json
import random
from collections import deque
from pathlib import Path

from civsim.evo import genome as G
from civsim.protocol.geometry import get_grid

TEMPLATE = Path(__file__).resolve().parents[1] / "world" / "base.json"

WORLD_GENES: dict[str, tuple[float, float, float]] = {     # name -> (low, high, default)
    "water": (0.03, 0.20, 0.08),          # share of tiles
    "forest": (0.10, 0.40, 0.22),
    "rock": (0.03, 0.15, 0.07),
    "clump": (0.0, 3.0, 2.0),             # smoothing passes: 0 = scattered, 3 = big regions
    "berry_cap": (2.0, 6.0, 4.0),         # berries a grass tile can hold
    "berry_growth": (0.03, 0.40, 0.12),
    "berry_spread": (0.005, 0.10, 0.03),
    "fish_growth": (0.03, 0.40, 0.12),
    "wood_growth": (0.01, 0.10, 0.04),
    "season_amp": (0.0, 0.9, 0.5),        # how much seasons swing growth
    "lifespan": (300.0, 1200.0, 700.0),
    "mutation_sigma": (0.02, 0.30, 0.12),
}
WORLD_DEFAULT = {g: d for g, (_, _, d) in WORLD_GENES.items()}
STARTING_RECIPES = ("stone_axe", "fishing_rod", "fire")


class InvalidWorld(ValueError):
    pass


def clamp(genome: dict) -> dict:
    out = dict(WORLD_DEFAULT)
    for g, (lo, hi, _) in WORLD_GENES.items():
        if g in genome:
            out[g] = round(max(lo, min(hi, float(genome[g]))), 4)
    return out


def random_world(rng: random.Random) -> dict:
    return clamp({g: rng.uniform(lo, hi) for g, (lo, hi, _) in WORLD_GENES.items()})


def mutate(genome: dict, rng: random.Random, rate: float = 0.35, sigma: float = 0.15) -> dict:
    out = dict(genome)
    for g, (lo, hi, _) in WORLD_GENES.items():
        if rng.random() < rate:
            out[g] += rng.gauss(0, sigma * (hi - lo))
    return clamp(out)


def _smooth(field: dict, grid, width: int, height: int, passes: int) -> dict:
    for _ in range(passes):
        nxt = {}
        for p, v in field.items():
            ns = [field[q] for q in grid.neighbors(p) if q in field]
            nxt[p] = (v + sum(ns)) / (1 + len(ns))
        field = nxt
    return field


def terrain(genome: dict, rng: random.Random, width: int, height: int) -> list[str]:
    grid = get_grid("hex")
    tiles = [(x, y) for y in range(height) for x in range(width)]
    passes = int(round(genome["clump"]))
    h = _smooth({p: rng.random() for p in tiles}, grid, width, height, passes)
    f = _smooth({p: rng.random() for p in tiles}, grid, width, height, passes)
    by_h = sorted(tiles, key=lambda p: h[p])
    n = len(tiles)
    water = set(by_h[:round(genome["water"] * n)])
    rock = set(by_h[n - round(genome["rock"] * n):])
    land = [p for p in tiles if p not in water and p not in rock]
    forest = set(sorted(land, key=lambda p: -f[p])[:round(genome["forest"] * n)])
    sym = lambda p: "W" if p in water else "R" if p in rock else "F" if p in forest else "G"   # noqa: E731
    return ["".join(sym((x, y)) for x in range(width)) for y in range(height)]


def _largest_land(rows: list[str]) -> set:
    grid = get_grid("hex")
    H, W = len(rows), len(rows[0])
    land = {(x, y) for y in range(H) for x in range(W) if rows[y][x] != "W"}
    best, seen = set(), set()
    for start in sorted(land):
        if start in seen:
            continue
        comp, queue = {start}, deque([start])
        while queue:
            p = queue.popleft()
            for q in grid.neighbors(p):
                if q in land and q not in comp:
                    comp.add(q)
                    queue.append(q)
        seen |= comp
        if len(comp) > len(best):
            best = comp
    return best


def generate(genome: dict, seed: int = 0, width: int = 16, height: int = 12, founders: int = 12,
             founder_genomes: list[dict] | None = None, founder_spread: float = 0.5,
             life: dict | None = None, name: str | None = None, day: bool = False) -> dict:
    """Build a world spec from a world genome. Raises InvalidWorld if no playable map comes out."""
    genome = clamp(genome)
    rng = random.Random(seed)
    grid = get_grid("hex")
    base = json.loads(TEMPLATE.read_text())

    for _ in range(20):
        rows = terrain(genome, rng, width, height)
        land = _largest_land(rows)
        grass = sorted(p for p in land if rows[p[1]][p[0]] == "G")
        if len(grass) >= max(3 * founders, 30) and any(rows[y][x] == "F" for x, y in land):
            break
    else:
        raise InvalidWorld("no map with enough connected grass and some forest")

    centre = rng.choice(grass)
    camp = sorted(grass, key=lambda p: (grid.distance(centre, p), p))[:founders]
    people = []
    for i, pos in enumerate(camp):
        g = founder_genomes[i % len(founder_genomes)] if founder_genomes else G.random_genome(rng, founder_spread)
        g = G.clamp({**g, "hue": (i / founders) if not founder_genomes else g.get("hue", i / founders)})
        people.append({"id": f"f{i}", "name": _name(rng, {p["name"] for p in people}), "pos": list(pos),
                       "traits": G.describe(g), "genome": g, "inventory": {},
                       "known_recipes": ["hut", STARTING_RECIPES[i % 3]],
                       "age": int((100 + rng.randrange(0, 60)) / g["metabolism"]) + 1})   # all founders are adults

    cap = int(round(genome["berry_cap"]))
    spec = {
        "name": name or f"gen-{seed}", "grid": "hex", "seed": seed, "day_length": base.get("day_length", 10),
        "world_genome": genome, "map": rows,
        "terrain": {
            "G": {"name": "grass", "walkable": True, "buildable": True, "resources": {"berries": cap}},
            "F": {"name": "forest", "walkable": True, "buildable": False, "resources": {"wood": 6, "berries": 1}},
            "W": {"name": "water", "walkable": False, "buildable": False, "resources": {"fish": 5}},
            "R": {"name": "rock", "walkable": True, "buildable": False, "resources": {"stone": 12}},
        },
        "resources": base["resources"], "recipes": base["recipes"], "items": base["items"], "body": base["body"],
        "ecology": {"berries": {"growth": genome["berry_growth"], "spread": genome["berry_spread"]},
                    "fish": {"growth": genome["fish_growth"], "spread": 0.05},
                    "wood": {"growth": genome["wood_growth"], "spread": 0.0}},
        "seasons": {"days_per_season": 3, "amplitude": genome["season_amp"]},
        "life": {"lifespan": int(genome["lifespan"]), "mutation_sigma": genome["mutation_sigma"], **(life or {})},
        "people": people,
    }
    if day:                                       # E2: real days, skills, food chains and the day genes
        from civsim.world.day import add_day
        add_day(spec)
    return spec


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description="Generate a hex world with ecology, seasons and families.")
    ap.add_argument("-o", "--out", required=True)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--founders", type=int, default=12)
    ap.add_argument("--width", type=int, default=16)
    ap.add_argument("--height", type=int, default=12)
    ap.add_argument("--random", action="store_true", help="random world genome instead of the default")
    ap.add_argument("--neutral", action="store_true", help="control: children get genes from random people")
    args = ap.parse_args(argv)
    genome = random_world(random.Random(args.seed)) if args.random else WORLD_DEFAULT
    spec = generate(genome, seed=args.seed, width=args.width, height=args.height, founders=args.founders,
                    life={"inheritance": "neutral"} if args.neutral else None, name=Path(args.out).stem)
    Path(args.out).write_text(json.dumps(spec, indent=1) + "\n")
    print(f"wrote {args.out}: {args.width}x{args.height} hexes, {args.founders} founders")


def _name(rng: random.Random, used: set) -> str:
    from civsim.world.lifecycle import SYLLABLES
    while True:
        name = "".join(rng.choice(SYLLABLES) for _ in range(rng.choice((2, 2, 3)))).capitalize()
        if name not in used:
            return name


if __name__ == "__main__":
    main()
