"""Chunked world generation (W2 of docs/world-scale-plan.md): terrain as a pure function of the seed.

The old generator (gen.py) builds the whole map at once: noise lattices drawn from one random stream,
biome shares by percentile over every tile, rivers traced downhill, islands dropped into open sea. None of
that can be computed for one part of the map on its own. Here every tile's terrain and height depend only
on (seed, x, y) and a few cut-offs:

- noise is hashed from integer lattice coordinates, so any tile can be computed alone;
- a coarse whole-world pass (every 4th tile in each direction) fixes the cut-offs once: sea level, hills and
  peaks, moisture bands. They're stored with the world, so later chunks never need the whole map;
- rivers are a thin meandering band of a separate noise; fords are a hashed fraction of river tiles;
- islands are bumps of a fine noise rising out of the sea.

A chunked world file keeps {"chunks": {...params, "cuts": {...}}} instead of "map" and "elevation" rows, and a
"delta" of tiles that differ from what the seed makes. `rows()` rebuilds the map; in W2 every chunk is built
up front (all active). Later milestones build chunks on demand.
"""
from __future__ import annotations

import bisect
import math

VERSION = 1
CHUNK = 32
COARSE = 4                         # the whole-world pass samples every 4th tile in each direction
SEA_SHARE, HILL_SHARE, PEAK_SHARE = 0.38, 0.16, 0.04
RIVER_WIDTH = 0.011
ISLE_SHARE = 0.012                 # of open-sea samples


def _rand(seed: int, salt: int, i: int, j: int) -> float:
    """A hash of integer coordinates to [0, 1): the same inputs always give the same number."""
    h = (i * 73856093) ^ (j * 19349663) ^ (seed * 83492791) ^ (salt * 2654435761)
    h &= 0xFFFFFFFF
    h ^= h >> 16
    h = (h * 0x45D9F3B) & 0xFFFFFFFF
    h ^= h >> 16
    h = (h * 0x45D9F3B) & 0xFFFFFFFF
    h ^= h >> 16
    return h / 4294967296.0


def _noise(seed: int, salt: int, x: float, y: float, width: int, height: int, octaves: int, first: int = 1) -> float:
    """Layered value noise in [0, 1], scaled to the map like gen._value_noise but computed one point at a time."""
    total = amp_sum = 0.0
    for o in range(octaves):
        cells, amp = 2 ** (o + first), 0.5 ** o
        fx, fy = x / max(1, width - 1) * cells, y / max(1, height - 1) * cells
        i, j = int(fx), int(fy)
        tx, ty = fx - i, fy - j
        tx, ty = tx * tx * (3 - 2 * tx), ty * ty * (3 - 2 * ty)
        s = salt * 16 + o
        a = _rand(seed, s, i, j) * (1 - tx) + _rand(seed, s, i + 1, j) * tx
        b = _rand(seed, s, i, j + 1) * (1 - tx) + _rand(seed, s, i + 1, j + 1) * tx
        total += amp * (a * (1 - ty) + b * ty)
        amp_sum += amp
    return total / amp_sum


def elevation(seed, x, y, width, height) -> float:
    """Continent-shaped height: noise, lowered toward the edges so the land is ringed by sea."""
    v = _noise(seed, 1, x, y, width, height, 4)
    cx, cy = (width - 1) / 2, (height - 1) / 2
    return v * 0.7 + 0.5 - 0.6 * math.hypot((x - cx) / (width / 2), (y - cy) / (height / 2)) ** 2


def moisture(seed, x, y, width, height) -> float:
    return _noise(seed, 2, x, y, width, height, 3)


def _river(seed, x, y, width, height) -> float:
    return abs(_noise(seed, 3, x, y, width, height, 3, first=2) - 0.5)


def _isle(seed, x, y, width, height) -> float:
    return _noise(seed, 4, x, y, width, height, 2, first=4)


def cuts(seed: int, width: int, height: int) -> dict:
    """The coarse whole-world pass: cut-offs that stand in for the old percentiles, from every 4th tile."""
    elev, moist, sea_isle = [], [], []
    for y in range(0, height, COARSE):
        for x in range(0, width, COARSE):
            elev.append(elevation(seed, x, y, width, height))
    elev.sort()
    sea = elev[int(SEA_SHARE * (len(elev) - 1))]
    land = [e for e in elev if e >= sea]
    for y in range(0, height, COARSE):
        for x in range(0, width, COARSE):
            e = elevation(seed, x, y, width, height)
            if e >= sea:
                moist.append(moisture(seed, x, y, width, height))
            else:
                sea_isle.append(_isle(seed, x, y, width, height))
    moist.sort()
    sea_isle.sort()
    q = lambda xs, f: round(xs[min(len(xs) - 1, int(f * (len(xs) - 1)))], 6)      # noqa: E731
    return {"sea": round(sea, 6), "land": [round(e, 6) for e in land[:: max(1, len(land) // 64)]],
            "hills": q(land, 1 - HILL_SHARE - PEAK_SHARE), "peaks": q(land, 1 - PEAK_SHARE),
            "moist": [q(moist, f) for f in (0.16, 0.52, 0.8, 0.86)], "isle": q(sea_isle, 1 - ISLE_SHARE)}


def _land_rank(c: dict, e: float) -> float:
    """Where a height sits among the coarse land samples, 0..1 (the old per-map percentile)."""
    land = c["land"]
    return bisect.bisect_left(land, e) / max(1, len(land))


def tile(seed: int, x: int, y: int, width: int, height: int, c: dict, grid) -> tuple[str, int]:
    """(terrain symbol, elevation digit 0-9) for one tile, from the seed and the cut-offs alone."""
    e = elevation(seed, x, y, width, height)
    if e < c["sea"]:
        if _isle(seed, x, y, width, height) >= c["isle"] and 1 <= x < width - 1 and 1 <= y < height - 1:
            return "I", 1
        return "~", 0
    rank = _land_rank(c, e)
    digit = max(1, min(9, 1 + int(rank * 8.99)))
    if e >= c["peaks"]:
        return "P", digit
    if e >= c["hills"]:
        return ("C" if _rand(seed, 11, x, y) < 0.18 else "H"), digit
    if _river(seed, x, y, width, height) < RIVER_WIDTH:
        return ("=" if _rand(seed, 12, x, y) < 0.25 else "r"), max(1, digit - 1)
    m = moisture(seed, x, y, width, height)
    dry, wet, wetter, wettest = c["moist"]
    if m > wettest and rank < 0.35:
        sym = "M"
    elif m > wetter:
        sym = "O"
    elif m > wet:
        sym = "F" if _rand(seed, 13, x, y) < 0.8 else "G"
    elif m < dry:
        sym = "D"
    else:
        sym = "G"
    if sym in "GDF" and _rand(seed, 14, x, y) < 0.6:          # beaches where land meets the sea
        for n in grid.neighbors((x, y)):
            if 0 <= n[0] < width and 0 <= n[1] < height and elevation(seed, n[0], n[1], width, height) < c["sea"] \
                    and not (_isle(seed, n[0], n[1], width, height) >= c["isle"]):
                return "s", digit
    return sym, digit


def chunk(params: dict, cx: int, cy: int, grid) -> dict:
    """{(x, y): (symbol, digit)} for one chunk."""
    if params.get("version") == 2:                     # T1-T3: geography from the stored coarse field
        from civsim.world import geo
        size, width, height = params["size"], params["width"], params["height"]
        return {(x, y): geo.tile(params, x, y, grid)
                for y in range(cy * size, min(height, (cy + 1) * size))
                for x in range(cx * size, min(width, (cx + 1) * size))}
    seed, width, height, size, c = params["seed"], params["width"], params["height"], params["size"], params["cuts"]
    out = {}
    for y in range(cy * size, min(height, (cy + 1) * size)):
        for x in range(cx * size, min(width, (cx + 1) * size)):
            out[(x, y)] = tile(seed, x, y, width, height, c, grid)
    return out


def rows(params: dict) -> tuple[list[str], list[str]]:
    """The whole map as text rows (terrain and elevation), built chunk by chunk."""
    from civsim.protocol.geometry import get_grid
    grid = get_grid("hex")
    width, height, size = params["width"], params["height"], params["size"]
    cells: dict = {}
    for cy in range((height + size - 1) // size):
        for cx in range((width + size - 1) // size):
            cells.update(chunk(params, cx, cy, grid))
    terrain = ["".join(cells[(x, y)][0] for x in range(width)) for y in range(height)]
    elev = ["".join(str(cells[(x, y)][1]) for x in range(width)) for y in range(height)]
    return terrain, elev


def params(seed: int, width: int, height: int, size: int = CHUNK) -> dict:
    return {"version": VERSION, "seed": seed, "width": width, "height": height, "size": size,
            "cuts": cuts(seed, width, height)}


def expand(spec: dict) -> dict:
    """A chunked world spec with its map rebuilt (and its delta applied to the terrain), ready to load."""
    terrain, elev = rows(spec["chunks"])
    for key, d in sorted((spec.get("delta") or {}).items()):
        if "terrain" in d:
            x, y = (int(v) for v in key.split(","))
            terrain[y] = terrain[y][:x] + d["terrain"] + terrain[y][x + 1:]
    return {**spec, "map": terrain, "elevation": elev}


def delta(world) -> dict:
    """Tiles whose resources differ from what their terrain starts with: all a saved chunked world needs."""
    out = {}
    lazy = getattr(world, "_lazy", False)
    for pos in (world.tiles.changed() if lazy else world.tile_order):
        t = world.tiles.view(pos) if lazy else world.tiles[pos]
        base = world.terrain_by_name[t.terrain].resources
        diff = {k: t.resources.get(k, 0) for k in sorted(set(base) | set(t.resources))
                if t.resources.get(k, 0) != base.get(k, 0)}
        if diff:
            out[f"{pos[0]},{pos[1]}"] = {"resources": diff}
    return out
