"""Dormant chunks (W3 of docs/world-scale-plan.md): only the parts of the world near people are fully run.

On in a chunked world whose "chunks" section has "dormant_after" (turns), e.g.
    "chunks": {..., "active_margin": 1, "dormant_after": 20}

- Active set: every chunk within `active_margin` chunks of a living person, plus chunks with fire burning.
- A chunk outside the active set for `dormant_after` turns goes dormant: ecology stops growing its tiles.
- When someone comes near again, the chunk catches up once for the turns it slept, then runs as usual.

Catch-up never touches world.rng: when a chunk wakes depends on where people walked, so drawing from the
world's stream would change every later draw. Each wake uses its own stream keyed by (seed, chunk, from,
to), the way looks.py keeps cosmetic genes apart. Growth is replayed event by event (geometric waiting
times per tile and resource, season by season), so a long sleep costs only the growth that happened.
Cultivated tiles (a regen timer) catch up exactly. The result is reproducible, and statistically like
running every turn, not identical to it.

Animals (W4): when a chunk sleeps, its animals become counts per species, so nothing about them runs per
turn. On waking, a population model catches the counts up (grazers grow toward what the chunk's habitat
can carry; wolves grow with prey and eat it), on the chunk's own stream, and individuals are placed back on
their habitat. Animals that wander into a sleeping chunk join its counts.
"""
from __future__ import annotations

import math
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from civsim.world.world import World


def enabled(world: "World") -> bool:
    return bool((world.spec.get("chunks") or {}).get("dormant_after"))


def _cfg(world: "World") -> dict:
    c = world.spec["chunks"]
    return {"size": int(c.get("size", 32)), "margin": int(c.get("active_margin", 1)),
            "after": int(c.get("dormant_after", 20))}


def chunk_of(world: "World", pos) -> tuple:
    size = _cfg(world)["size"]
    return pos[0] // size, pos[1] // size


def _state(world: "World") -> dict:
    """{chunk: {"seen": last turn it was in the active set, "asleep": turn it went dormant or None}}"""
    st = getattr(world, "_chunks", None)
    if st is None:
        size = _cfg(world)["size"]
        # every chunk starts asleep and the first update wakes those near people, so with lazy tiles (W5)
        # tiles far from everyone are never built at all
        st = {(cx, cy): {"seen": world.turn, "asleep": world.turn}
              for cy in range((world.height + size - 1) // size) for cx in range((world.width + size - 1) // size)}
        world._chunks = st
        world._ticking = None
    return st


def active_set(world: "World") -> set:
    cfg = _cfg(world)
    st = _state(world)
    out = set()
    for pid in world.living_ids():
        cx, cy = chunk_of(world, world.people[pid].pos)
        for dx in range(-cfg["margin"], cfg["margin"] + 1):
            for dy in range(-cfg["margin"], cfg["margin"] + 1):
                if (cx + dx, cy + dy) in st:
                    out.add((cx + dx, cy + dy))
    for b in world.buildings.values():
        if b.burning:
            out.add(chunk_of(world, b.pos))
    for part in world.placed.values():
        if part.burning:
            out.add(chunk_of(world, part.pos))
    return out


def update(world: "World") -> None:
    """Once per turn, before ecology: wake chunks people came near, put long-idle ones to sleep."""
    if not enabled(world):
        return
    st, cfg, active, changed = _state(world), _cfg(world), active_set(world), False
    for c, s in sorted(st.items()):
        if c in active:
            if s["asleep"] is not None:
                catch_up(world, c, s["asleep"], world.turn)
                wake_animals(world, c, s, s["asleep"], world.turn)
                s["asleep"], changed = None, True
            s["seen"] = world.turn
        elif s["asleep"] is None and world.turn - s["seen"] >= cfg["after"]:
            s["asleep"], changed = world.turn, True
    if changed:
        world._ticking = None
    if world._lazy:                                  # W5: sleeping chunks keep only their changes
        world.tiles.sleep(c for c, s in st.items() if s["asleep"] is not None)
    if world.spec.get("animals"):                    # animals in sleeping chunks become counts
        for a in [a for a in world.animals.values() if a.alive]:
            s = st[chunk_of(world, a.pos)]
            if s["asleep"] is not None:
                counts = s.setdefault("animals", {})
                counts[a.species] = counts.get(a.species, 0) + 1
                a.alive = False
                del world.animals[a.id]


def ticking_tiles(world: "World") -> list:
    """Tiles ecology should grow this turn, in the usual fixed order."""
    if not enabled(world):
        return world.tile_order
    cached = getattr(world, "_ticking", None)
    if cached is None:
        st = _state(world)
        if world._lazy:
            cached = sorted(p for c in st if st[c]["asleep"] is None for p in world.tiles.positions(c))
        else:
            cached = [p for p in world.tile_order if st[chunk_of(world, p)]["asleep"] is None]
        world._ticking = cached
    return cached


def asleep(world: "World") -> list:
    return sorted(c for c, s in _state(world).items() if s["asleep"] is not None) if enabled(world) else []


# ---------------------------------------------------------------- catching up

def _stream(world: "World", c, start: int, end: int):
    from civsim.evo.looks import stream
    return stream(world.seed, "chunk", c[0], c[1], start, end)


def catch_up(world: "World", c, start: int, end: int) -> None:
    """Grow a chunk's tiles as if the turns start..end had run, from its own random stream."""
    from civsim.world import ecology
    if end <= start:
        return
    rng = _stream(world, c, start, end)
    size = _cfg(world)["size"]
    eco = world.spec.get("ecology") or {}
    for y in range(c[1] * size, min(world.height, (c[1] + 1) * size)):
        for x in range(c[0] * size, min(world.width, (c[0] + 1) * size)):
            tile = world.tiles[(x, y)]
            for res, cap in sorted(tile.max_resources.items()):
                n = tile.resources.get(res, 0)
                every = tile.regen_every.get(res) if res in tile.regen_every else (
                    None if eco else world.resource_types[res].regen_every)
                if every is not None:                       # a steady timer: exact
                    if every and n < cap:
                        ticks = (end // every) - (start // every)
                        tile.resources[res] = min(cap, n + ticks)
                    continue
                cfg = eco.get(res)
                if not cfg or cap <= 0 or n >= cap:
                    continue
                tile.resources[res] = _grow(world, rng, (x, y), res, n, cap, cfg, start, end, ecology)


def _grow(world, rng, pos, res, n, cap, cfg, start, end, ecology) -> int:
    """Event-by-event logistic growth over [start, end): waiting times are geometric in each season block."""
    t = start
    while t < end and n < cap:
        name, mult = ecology.season_at(world, t)
        block_end = min(end, ecology.season_end(world, t))
        if "seasons" in cfg and name not in cfg["seasons"]:
            t = block_end
            continue
        if n > 0:
            shape = max(ecology.MIN_GROWTH_SHAPE, 4 * (n / cap) * (1 - n / cap))
            p = cfg.get("growth", 0.0) * mult * shape
        else:
            k = sum(1 for q in world.neighbor_cache[pos] if world.tiles[q].resources.get(res, 0) > 0)
            p = cfg.get("spread", 0.0) * mult * k
        if p <= 0:
            t = block_end
            continue
        p = min(1.0, p)
        wait = 1 if p >= 1 else 1 + int(math.log(1 - rng.random()) / math.log(1 - p))
        if t + wait > block_end:
            t = block_end                                   # no growth before the season changes
            continue
        t += wait
        n += 1
    return n


# ---------------------------------------------------------------- animals (W4)

STEP = 10                         # turns per step of the population model


def sleeping_counts(world: "World") -> dict:
    """Animals held as counts in sleeping chunks, by species."""
    out: dict = {}
    if not enabled(world):
        return out
    for s in _state(world).values():
        for sp, n in (s.get("animals") or {}).items():
            out[sp] = out.get(sp, 0) + n
    return out


def _habitat(world: "World", c, species: str) -> list:
    from civsim.world.animals import rules
    hab = set(rules(world, species)["habitat"])
    size = _cfg(world)["size"]
    return [(x, y) for y in range(c[1] * size, min(world.height, (c[1] + 1) * size))
            for x in range(c[0] * size, min(world.width, (c[0] + 1) * size))
            if world.walkable((x, y)) and world.terrain_at((x, y)).name in hab]


def carrying(world: "World", c, species: str) -> float:
    """What a chunk's habitat carries: about twice the world's starting density, per habitat tile."""
    from civsim.world.animals import rules
    # "start" is already scaled to this map's area; habitat is about half the map
    return len(_habitat(world, c, species)) * rules(world, species)["start"] * 4 / (world.width * world.height)


def _round(rng, x: float) -> int:
    """Stochastic rounding: 2.3 is 2 seven times in ten and 3 three times."""
    base = math.floor(x)
    return int(base + (1 if rng.random() < x - base else 0))


def populations(world: "World", c, counts: dict, turns: int, rng) -> dict:
    """Step the chunk's populations forward `turns` turns. Grazers grow logistically toward their carrying
    capacity; predators eat prey (about one each per 25 turns) and grow with what they catch."""
    from civsim.world.animals import rules
    n = {sp: float(v) for sp, v in counts.items() if v > 0}
    caps = {sp: max(1.0, carrying(world, c, sp)) for sp in world.spec["animals"]}
    for _ in range(max(0, turns) // STEP):
        for sp in sorted(n):
            r = rules(world, sp)
            if r["diet"] != "grazer":
                continue
            growth = r["breed"] * STEP * 0.6
            n[sp] = min(caps[sp] * 1.2, n[sp] + growth * n[sp] * (1 - n[sp] / caps[sp]))
        for sp in sorted(n):
            r = rules(world, sp)
            if r["diet"] != "predator":
                continue
            prey = [p for p in r["prey"] if n.get(p, 0) > 0]
            food = sum(n[p] for p in prey)
            wanted = n[sp] * STEP / 25
            eaten = min(food * 0.1, wanted)                # prey hide: at most a tenth is caught per step
            for p in prey:
                n[p] = max(0.0, n[p] - eaten * n[p] / food)
            fed = eaten / wanted if wanted else 0.0
            n[sp] = n[sp] + r["breed"] * STEP * 0.6 * n[sp] * fed - n[sp] * (0.002 * STEP if fed > 0.5 else 0.01 * STEP)
            n[sp] = max(0.0, min(n[sp], caps[sp] * 1.2, food / 8 + 1))   # a wolf needs about 8 prey around it
    return {sp: _round(rng, v) for sp, v in sorted(n.items()) if v > 0}


def wake_animals(world: "World", c, s: dict, start: int, end: int) -> None:
    counts = s.pop("animals", None)
    if not counts or not world.spec.get("animals"):
        return
    from civsim.evo.looks import stream
    from civsim.world.animals import rules, spawn
    rng = stream(world.seed, "fauna", c[0], c[1], start, end)
    for sp, k in populations(world, c, counts, end - start, rng).items():
        spots = _habitat(world, c, sp)
        if not spots:
            continue
        life = rules(world, sp)["lifespan"]
        for _ in range(k):
            spawn(world, sp, spots[int(rng.random() * len(spots))], age=int(rng.random() * life / 2))
