"""Geography with cause and effect (T1-T3 of docs/terrain-plan.md): chunkgen version 2.

The expensive, whole-world physics runs once, on a coarse grid (every STEP-th tile), when the world is made:

- **T2, water that flows:** a priority flood fills every closed basin to its spill height: big basins become
  lakes at that level, small pits are filled. The flood's tree drains every cell to the sea; flow gathered along
  it makes rivers that start in high ground, merge, widen downstream, pass through lakes and reach the sea.
  Steep drops make waterfalls; big rivers end in marshy deltas.
- **T3, climate:** temperature falls to the north and with height; a prevailing wind (east or west, by seed)
  carries rain in from the sea, and air rising over mountains drops it, so ranges cast a rain shadow. Rivers swell
  with the rain. Biomes come from temperature and rain (as in a Whittaker diagram): tundra and glaciers in the
  cold, taiga, forests where it's wet, desert and scrub where it's dry, alpine meadows high up, hot springs by the
  mountains.
- **T1, shape:** plates (some continental, some oceanic) give one continent, two across a strait, or an
  archipelago depending on the seed; ridged noise along converging plate borders raises mountain ranges; domain
  warping bends coasts and ranges; stream-power erosion carves valleys. Height is in metres (sea level 0).

The result is stored with the world (a few small packed arrays), so every tile is still a pure function of
(seed, x, y) and the stored field: chunks generate on their own and match the whole-map build exactly.
"""
from __future__ import annotations

import array
import base64
import heapq
import math
import random

from civsim.world.chunkgen import _noise, _rand

VERSION = 2
STEP = 4                    # coarse cell spacing, in tiles
MAX_M, MIN_M = 2600, -1800  # metres: highest land and deepest sea the coarse field is scaled to
SHELF_M = -60               # shallower than this is shelf ("~"); deeper is open sea
HILL_M, PEAK_M = 1100, 2000
LAKE_MIN_CELLS = 2          # smaller basins are filled, not lakes
LAKE_DEPTH_M = 3            # a cell this far below its basin's spill height is lake
RIVER_SHARE = 0.07          # of land cells with the most water passing through: rivers
FALL_M = 140                # a river dropping this much between coarse cells has a waterfall
DELTA_FLOW = 5.0            # a river mouth carrying this many times the river threshold spreads into marsh
SHAPES = ("plates", "continent")


# ---------------------------------------------------------------- packing the coarse field

def pack(values, code: str = "h") -> str:
    a = array.array(code, values)
    if array.array("h", [1]).tobytes()[0] == 0:          # store little-endian everywhere
        a.byteswap()
    return base64.b64encode(a.tobytes()).decode()


def unpack(text: str, code: str = "h") -> list:
    a = array.array(code)
    a.frombytes(base64.b64decode(text))
    if array.array("h", [1]).tobytes()[0] == 0:
        a.byteswap()
    return a.tolist()


# ---------------------------------------------------------------- T1: plates, ranges, erosion

def _plates(seed: int, cw: int, ch: int, shape: str):
    """Plate centres with a kind: (x, y, continental?). The share of continental plates sets the land."""
    rng = random.Random(seed * 7919 + 17)
    n = max(5, min(14, round(cw * ch / 260)))
    style = rng.choice(["continent", "strait", "archipelago"]) if shape == "plates" else "continent"
    out = []
    for k in range(n):
        x, y = rng.uniform(0, cw - 1), rng.uniform(0, ch - 1)
        dist = math.hypot((x - cw / 2) / (cw / 2), (y - ch / 2) / (ch / 2))
        if style == "continent":
            land = dist < 0.75 and rng.random() < 0.85
        elif style == "strait":
            land = abs((x - cw / 2) / (cw / 2)) > 0.12 and dist < 0.95 and rng.random() < 0.8
        else:
            land = rng.random() < 0.45
        out.append((x, y, land))
    if not any(p[2] for p in out):
        out[0] = (out[0][0], out[0][1], True)
    return out, style


def _coarse_heights(seed: int, cw: int, ch: int, shape: str) -> tuple[list[float], str]:
    plates, style = _plates(seed, cw, ch, shape)
    h = [0.0] * (cw * ch)
    for j in range(ch):
        for i in range(cw):
            # domain warp: bend the plate borders and coasts
            wx = i + 6 * (_noise(seed, 21, i, j, cw, ch, 3) - 0.5)
            wy = j + 6 * (_noise(seed, 22, i, j, cw, ch, 3) - 0.5)
            d = sorted((math.hypot(wx - px, wy - py), k) for k, (px, py, _) in enumerate(plates))
            (d1, k1), (d2, k2) = d[0], d[1]
            land1, land2 = plates[k1][2], plates[k2][2]
            base = 0.62 if land1 else 0.22
            # near a border, blend toward the other plate so plates don't end in cliffs
            edge = d2 - d1
            blend = max(0.0, 1 - edge / 2.5) * 0.5
            base = base * (1 - blend) + (0.62 if land2 else 0.22) * blend
            # converging borders raise ranges: strongest where land meets land, weaker at coasts
            if land1 or land2:
                conv = 0.5 + 0.5 * math.sin(k1 * 12.9898 + k2 * 78.233)        # a fixed "push" per plate pair
                strength = (0.42 if land1 and land2 else 0.26) * conv
                ridge = 1 - abs(_noise(seed, 23, wx, wy, cw, ch, 4, first=2) * 2 - 1)   # ridged noise
                base += strength * math.exp(-(edge / 1.8) ** 2) * (0.55 + 0.45 * ridge ** 2)
            base += 0.16 * (_noise(seed, 24, wx, wy, cw, ch, 5, first=2) - 0.5)
            if shape == "continent" and style == "continent":
                base -= 0.35 * math.hypot((i - cw / 2) / (cw / 2), (j - ch / 2) / (ch / 2)) ** 2
            border = min(i, j, cw - 1 - i, ch - 1 - j)               # the map's edge is sea
            if border < 3:
                base -= (3 - border) * 0.12
            h[j * cw + i] = base
    return h, style


def _neighbours(i: int, j: int, cw: int, ch: int):
    for di, dj, dist in ((1, 0, 1.0), (-1, 0, 1.0), (0, 1, 1.0), (0, -1, 1.0),
                         (1, 1, 1.414), (1, -1, 1.414), (-1, 1, 1.414), (-1, -1, 1.414)):
        a, b = i + di, j + dj
        if 0 <= a < cw and 0 <= b < ch:
            yield b * cw + a, dist


def erode(h: list[float], cw: int, ch: int, sea: float, iterations: int = 24, k: float = 0.0016) -> list[float]:
    """Stream-power erosion: water gathers downhill and cuts in proportion to sqrt(area) x slope; a little
    slope relaxation keeps ridges from going needle-sharp. Sea cells barely change."""
    h = list(h)
    n = cw * ch
    for _ in range(iterations):
        order = sorted(range(n), key=lambda c: -h[c])
        recv = [-1] * n
        slope = [0.0] * n
        for c in range(n):
            i, j = c % cw, c // cw
            best, bs = -1, 0.0
            for nb, dist in _neighbours(i, j, cw, ch):
                s = (h[c] - h[nb]) / dist
                if s > bs:
                    best, bs = nb, s
            recv[c], slope[c] = best, bs
        area = [1.0] * n
        for c in order:
            if recv[c] >= 0:
                area[recv[c]] += area[c]
        for c in range(n):
            if recv[c] >= 0 and h[c] > sea:
                cut = min(k * math.sqrt(area[c]) * slope[c], 0.5 * (h[c] - h[recv[c]]))
                h[c] -= cut
        for c in range(n):                                    # talus: soften the steepest slopes
            i, j = c % cw, c // cw
            for nb, dist in _neighbours(i, j, cw, ch):
                d = h[c] - h[nb]
                if d > 0.09 * dist:
                    move = (d - 0.09 * dist) * 0.25
                    h[c] -= move
                    h[nb] += move
    return h


def _hypsometry(raw: list[float], sea: float) -> list[int]:
    """Metres from raw heights by rank, so the land has a real shape: mostly low ground, hills, a few peaks
    (height = MAX_M x rank^3.5), and seas that shelve gently near coasts before falling away (depth =
    MIN_M x rank^2.2). Order is kept, so valleys and ranges stay where erosion put them."""
    land = sorted((v, c) for c, v in enumerate(raw) if v >= sea)
    sea_cells = sorted(((sea - v, c) for c, v in enumerate(raw) if v < sea))
    out = [0] * len(raw)
    for r, (_, c) in enumerate(land):
        out[c] = max(1, round(MAX_M * ((r + 1) / len(land)) ** 3.5))
    for r, (_, c) in enumerate(sea_cells):
        out[c] = min(-1, round(MIN_M * ((r + 1) / len(sea_cells)) ** 2.2))
    return out


def _sea_level(h: list[float], share: float) -> float:
    s = sorted(h)
    return s[int(share * (len(s) - 1))]


def build(seed: int, width: int, height: int, shape: str = "plates", size: int = 32) -> dict:
    """The whole-world pass: coarse heights in metres, and what later layers add. Stored as the world's
    chunk params (version 2)."""
    if shape not in SHAPES:
        raise ValueError(f"shape must be one of {SHAPES}")
    cw, ch = width // STEP + 2, height // STEP + 2
    raw, style = _coarse_heights(seed, cw, ch, shape)
    share = {"continent": 0.42, "strait": 0.45, "archipelago": 0.6}[style]
    sea = _sea_level(raw, share)
    raw = erode(raw, cw, ch, sea)
    sea = _sea_level(raw, share)
    metres = _hypsometry(raw, sea)
    for c in range(cw * ch):                                  # the map's edge is always open water
        i, j = c % cw, c // cw
        if min(i, j, cw - 1 - i, ch - 1 - j) < 2:
            metres[c] = min(metres[c], -300)
    temp, rain, wind = climate(seed, metres, cw, ch)
    lake, recv, flow, thr = hydrology(metres, cw, ch, rain)    # (fills small pits in metres)
    return {"version": VERSION, "seed": seed, "width": width, "height": height, "size": size, "shape": shape,
            "style": style, "step": STEP, "cw": cw, "ch": ch, "h": pack(metres),
            "lake": pack(lake), "recv": pack(recv, "i"), "flow": pack([min(2**31 - 1, round(f * 10)) for f in flow], "i"),
            "river": round(thr * 10), "wind": wind,
            "temp": pack([round(t * 100) for t in temp]), "rain": pack([round(r * 100) for r in rain])}


# ---------------------------------------------------------------- T3: climate

LAPSE = 0.22               # temperature (0..1) lost per 1000 m of height


def climate(seed: int, metres: list[int], cw: int, ch: int):
    """(temperature 0..1, rain 0..1, wind direction) per coarse cell. North (the top) is cold."""
    n = cw * ch
    wind = 1 if random.Random(seed * 31 + 5).random() < 0.5 else -1     # +1: from the west
    temp = [0.0] * n
    for c in range(n):
        i, j = c % cw, c // cw
        lat = j / max(1, ch - 1)
        t = 0.28 + 0.62 * lat - LAPSE * max(0, metres[c]) / 1000 + 0.1 * (_noise(seed, 41, i, j, cw, ch, 2) - 0.5)
        temp[c] = max(0.0, min(1.0, t))
    rain = [0.0] * n
    for j in range(ch):
        moist, prev = 1.0, None
        cols = range(cw) if wind > 0 else range(cw - 1, -1, -1)
        for i in cols:
            c = j * cw + i
            if metres[c] < 0:
                moist = min(1.0, moist + 0.2)
                rain[c] = 0.5 * moist
            else:
                rise = max(0.0, metres[c] - (max(0, metres[prev]) if prev is not None else 0)) / 500
                fall = moist * (0.04 + min(0.55, rise))
                rain[c] = fall
                moist = max(0.0, min(1.0, moist - fall * 0.6 + 0.012))     # plants give some back
            prev = c
    for _ in range(2):                                         # the wind wanders: soften it across rows
        rain = [(rain[c] * 2 + sum(rain[nb] for nb, _ in _neighbours(c % cw, c // cw, cw, ch)) / 8) / 3
                for c in range(n)]
    rain = [r + 0.1 * (_noise(seed, 42, c % cw, c // cw, cw, ch, 3) - 0.5) for c, r in enumerate(rain)]
    # by rank over the land: where it's wet is the wind's doing; how much of the land is wet is set here
    land = sorted((rain[c], c) for c in range(n) if metres[c] >= 0)
    out = [0.6] * n
    for r, (_, c) in enumerate(land):
        out[c] = (r + 0.5) / len(land)
    return temp, out, wind


# ---------------------------------------------------------------- T2: lakes and rivers

def hydrology(metres: list[int], cw: int, ch: int, rain: list[float] | None = None):
    """(lake level per cell or 0, downstream cell or -1, water passing through each cell, river threshold)."""
    n = cw * ch
    filled = [None] * n
    recv = [-1] * n
    heap, order = [], []
    for c in range(n):                                         # outlets: the sea
        if metres[c] < 0:
            filled[c] = metres[c]
            heapq.heappush(heap, (metres[c], c))
    while heap:
        level, c = heapq.heappop(heap)
        order.append(c)
        i, j = c % cw, c // cw
        for nb, _ in _neighbours(i, j, cw, ch):
            if filled[nb] is None:
                filled[nb] = max(metres[nb], level)
                recv[nb] = c
                heapq.heappush(heap, (filled[nb], nb))
    # lakes: connected cells under their spill level; tiny ones are just filled ground
    lake = [0] * n
    wet = {c for c in range(n) if metres[c] >= 0 and filled[c] - metres[c] >= LAKE_DEPTH_M}
    seen = set()
    for start in sorted(wet):
        if start in seen:
            continue
        group, stack = [], [start]
        seen.add(start)
        while stack:
            c = stack.pop()
            group.append(c)
            for nb, _ in _neighbours(c % cw, c // cw, cw, ch):
                if nb in wet and nb not in seen and filled[nb] == filled[c]:
                    seen.add(nb)
                    stack.append(nb)
        if len(group) >= LAKE_MIN_CELLS:
            for c in group:
                lake[c] = filled[c]
    for c in range(n):                                         # small pits fill in: the ground rises to the water
        if metres[c] >= 0 and not lake[c] and filled[c] > metres[c]:
            metres[c] = filled[c]
    flow = [0.0] * n
    for c in range(n):
        if metres[c] >= 0:
            flow[c] = rain[c] if rain else 1.0
    for c in reversed(order):                                  # from the heads of the tree to the sea
        if recv[c] >= 0:
            flow[recv[c]] += flow[c]
    land = sorted(flow[c] for c in range(n) if metres[c] >= 0 and not lake[c])
    thr = land[int((1 - RIVER_SHARE) * (len(land) - 1))] if land else 1.0
    return lake, recv, flow, max(thr, 3.0)


# ---------------------------------------------------------------- one tile, from the stored field

class Field:
    """The unpacked coarse field of a geo world (cached per params object)."""

    def __init__(self, p: dict):
        self.p, self.cw, self.ch, self.step = p, p["cw"], p["ch"], p["step"]
        self.h = unpack(p["h"])
        self.lake = unpack(p["lake"]) if "lake" in p else [0] * len(self.h)
        self.recv = unpack(p["recv"], "i") if "recv" in p else [-1] * len(self.h)
        self.flow = [v / 10 for v in unpack(p["flow"], "i")] if "flow" in p else [0.0] * len(self.h)
        self.temp = [v / 100 for v in unpack(p["temp"])] if "temp" in p else None
        self.rain = [v / 100 for v in unpack(p["rain"])] if "rain" in p else None
        self.thr = p.get("river", 10 ** 9) / 10
        self.rivers = {c for c in range(len(self.h)) if self.flow[c] >= self.thr and self.recv[c] >= 0
                       and self.h[c] >= 0 and not self.lake[c]}
        self.mouths = [c for c in self.rivers if self.h[self.recv[c]] < 0 and self.flow[c] >= DELTA_FLOW * self.thr]

    def pos(self, c: int) -> tuple[float, float]:
        return (c % self.cw) * self.step, (c // self.cw) * self.step

    def lake_level(self, x: float, y: float) -> int:
        i, j = min(int(x / self.step), self.cw - 2), min(int(y / self.step), self.ch - 2)
        return max(self.lake[j * self.cw + i], self.lake[j * self.cw + i + 1],
                   self.lake[(j + 1) * self.cw + i], self.lake[(j + 1) * self.cw + i + 1])

    def river(self, x: float, y: float):
        """(width, drop in metres, where along the reach 0..1) of the river this tile lies on, or None."""
        i0, j0 = int(x / self.step), int(y / self.step)
        best = None
        for j in range(j0 - 1, j0 + 3):
            for i in range(i0 - 1, i0 + 3):
                if not (0 <= i < self.cw and 0 <= j < self.ch):
                    continue
                c = j * self.cw + i
                if c not in self.rivers:
                    continue
                (ax, ay), (bx, by) = self.pos(c), self.pos(self.recv[c])
                dx, dy = bx - ax, by - ay
                t = max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / max(1e-9, dx * dx + dy * dy)))
                d = math.hypot(ax + t * dx - x, ay + t * dy - y)
                width = max(0.75, min(2.2, 0.75 + 0.45 * math.log2(self.flow[c] / self.thr)))
                if d <= width and (best is None or d < best[0]):
                    best = (d, width, self.h[c] - max(0, self.h[self.recv[c]]), t)
        return None if best is None else best[1:]

    def at(self, values: list, x: float, y: float) -> float:
        u, v = x / self.step, y / self.step
        i, j = min(int(u), self.cw - 2), min(int(v), self.ch - 2)
        tx, ty = u - i, v - j
        c = j * self.cw + i
        a = values[c] * (1 - tx) + values[c + 1] * tx
        b = values[c + self.cw] * (1 - tx) + values[c + self.cw + 1] * tx
        return a * (1 - ty) + b * ty


_FIELDS: dict = {}


def field(p: dict) -> Field:
    key = (p["seed"], p["width"], p["height"], p["h"][:64], len(p["h"]))
    f = _FIELDS.get(key)
    if f is None:
        if len(_FIELDS) > 8:
            _FIELDS.clear()
        f = _FIELDS[key] = Field(p)
    return f


def height_m(p: dict, x: int, y: int) -> float:
    """Metres above (or below) sea level at a tile: the coarse field plus a little local relief."""
    f = field(p)
    if min(x, y, p["width"] - 1 - x, p["height"] - 1 - y) < 1:
        return -300.0
    base = f.at(f.h, x, y)
    rough = 18 + min(160, abs(base) * 0.06)
    return base + rough * (_noise(p["seed"], 31, x, y, p["width"], p["height"], 3, first=5) - 0.5) * 2


def climate_at(p: dict, x: int, y: int, m: float | None = None) -> tuple[float, float]:
    """(temperature, rain), both 0..1, at a tile: the coarse climate, corrected for the tile's own height."""
    f = field(p)
    if f.temp is None:
        return 0.5, 0.5
    m = height_m(p, x, y) if m is None else m
    t = f.at(f.temp, x, y) - LAPSE * (max(0, m) - max(0, f.at(f.h, x, y))) / 1000
    r = f.at(f.rain, x, y) + 0.08 * (_noise(p["seed"], 43, x, y, p["width"], p["height"], 3, first=4) - 0.5)
    return max(0.0, min(1.0, t)), max(0.0, min(1.0, r))


def _biome(p, f, x, y, m, d, grid) -> tuple[str, int]:
    seed, w, h = p["seed"], p["width"], p["height"]
    t, r = climate_at(p, x, y, m)
    if m > PEAK_M:
        return ("K" if t < 0.22 else "P"), d
    if t < 0.08:
        return ("K" if m > 700 else "T"), d
    if m > HILL_M:
        if t < 0.45 and r > 0.35 and _rand(seed, 15, x, y) < 0.65:
            return "A", d
        return ("C" if _rand(seed, 11, x, y) < 0.16 else "H"), d
    if m > 600 and _rand(seed, 16, x, y) < 0.004 and t > 0.15:
        return "V", d
    if t < 0.2:
        sym = "T"
    elif t < 0.34:
        sym = "B" if r > 0.3 else "T"
    elif r < 0.08 and t > 0.55:
        sym = "Y"
    elif r < 0.17:
        sym = "D"
    elif r > 0.8 and m < 50:
        sym = "M"
    elif r > 0.78 and t > 0.4:
        sym = "O"
    elif r > 0.48:
        sym = "F" if _rand(seed, 13, x, y) < 0.85 else "G"
    else:
        sym = "G"
    if sym in "GDFYT" and m < 25:                             # beaches where land meets the sea
        for n in grid.neighbors((x, y)):
            if 0 <= n[0] < w and 0 <= n[1] < h and height_m(p, n[0], n[1]) < 0:
                return "s", d
    return sym, d


def digit(m: float) -> int:
    return 0 if m < 0 else max(1, min(9, 1 + int(m / MAX_M * 8.99)))


def tile(p: dict, x: int, y: int, grid) -> tuple[str, int]:
    """(terrain symbol, elevation digit) for one tile."""
    seed, w, h = p["seed"], p["width"], p["height"]
    m = height_m(p, x, y)
    if min(x, y, w - 1 - x, h - 1 - y) < 1:              # the map's edge is open water
        m = min(m, -300.0)
    f = field(p)
    level = f.lake_level(x, y)
    if level and m < level:                                  # T2: a lake at its own level
        return "l", digit(level)
    if m < 0:
        return ("~" if m > SHELF_M else "d"), 0
    d = digit(m)
    reach = f.river(x, y)
    if reach is not None:
        width, drop, t = reach
        if drop >= FALL_M and 0.3 <= t <= 0.7:
            return "W", d
        if width < 0.9 and _rand(seed, 12, x, y) < 0.15:
            return "=", d
        return "r", d
    for c in f.mouths:                                       # deltas: big rivers spread into marsh at the sea
        mx, my = f.pos(c)
        if (mx - x) ** 2 + (my - y) ** 2 <= 2.6 ** 2:
            return "M", d
    if f.temp is not None:
        return _biome(p, f, x, y, m, d, grid)
    if m > PEAK_M:
        return "P", d
    if m > HILL_M:
        return ("C" if _rand(seed, 11, x, y) < 0.16 else "H"), d
    moist = _noise(seed, 2, x, y, w, h, 3)
    if moist > 0.62:
        sym = "O" if moist > 0.7 else "F"
    elif moist > 0.45:
        sym = "F" if _rand(seed, 13, x, y) < 0.7 else "G"
    elif moist < 0.3:
        sym = "D"
    else:
        sym = "G"
    if sym in "GDF" and m < 25:                                  # beaches where land meets the sea
        for n in grid.neighbors((x, y)):
            if 0 <= n[0] < w and 0 <= n[1] < h and height_m(p, n[0], n[1]) < 0:
                return "s", d
    return sym, d


# ---------------------------------------------------------------- T5: heights for the viewer

def tile_heights(p: dict) -> list[int]:
    """Metres for every tile, row by row: the ground, or for a lake its water level (the 3D viewer draws the
    land from these; the sim still reads the 0-9 digit)."""
    f = field(p)
    out = []
    for y in range(p["height"]):
        for x in range(p["width"]):
            m = height_m(p, x, y)
            level = f.lake_level(x, y)
            out.append(int(level) if level and m < level else int(round(m)))
    return out
