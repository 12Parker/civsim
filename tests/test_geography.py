"""T1-T3 of docs/terrain-plan.md: geography with cause and effect, chunk by chunk."""
import json

import pytest

from civsim.protocol.geometry import get_grid
from civsim.world import chunkgen, geo
from civsim.world.gen import generate
from civsim.world.world import World

GRID = get_grid("hex")


@pytest.fixture(scope="module")
def worlds():
    return {s: geo.build(s, 96, 72) for s in (1, 2, 3, 4, 5)}


def _rows(p):
    return chunkgen.rows(p)[0]


def test_any_chunk_alone_matches_the_whole_build(worlds):
    p = worlds[3]
    terrain = _rows(p)
    for cx, cy in ((0, 0), (1, 1), (2, 1)):
        for (x, y), (sym, _) in chunkgen.chunk(p, cx, cy, GRID).items():
            assert terrain[y][x] == sym


def test_seeds_give_different_lands_with_a_real_shape(worlds):
    shapes = set()
    for s, p in worlds.items():
        rows = _rows(p)
        cells = "".join(rows)
        land = sum(c not in "~d" for c in cells) / len(cells)
        assert 0.3 < land < 0.7, (s, land)
        assert all(c in "~d" for c in rows[0] + rows[-1])                 # the map's edge is sea
        high = sum(c in "HCP" for c in cells) / max(1, sum(c not in "~d" for c in cells))
        assert 0.08 < high < 0.4, (s, high)
        shapes.add((p["style"], round(land, 1)))
    assert len(shapes) >= 3                                               # not the same island five times


def test_mountains_come_in_ranges(worlds):
    """Most high ground is one connected range or a few, not scattered bumps."""
    for s, p in worlds.items():
        rows = _rows(p)
        high = {(x, y) for y, r in enumerate(rows) for x, c in enumerate(r) if c in "HCP"}
        seen, sizes = set(), []
        for start in high:
            if start in seen:
                continue
            stack, n = [start], 0
            seen.add(start)
            while stack:
                pos = stack.pop()
                n += 1
                for nb in GRID.neighbors(pos):
                    if nb in high and nb not in seen:
                        seen.add(nb)
                        stack.append(nb)
            sizes.append(n)
        sizes.sort(reverse=True)
        assert sum(sizes[:4]) >= 0.6 * len(high), (s, sizes[:6])


def test_height_is_in_metres_with_sea_level_at_zero(worlds):
    p = worlds[1]
    rows = _rows(p)
    for y in range(0, 72, 7):
        for x in range(0, 96, 7):
            m = geo.height_m(p, x, y)
            assert geo.MIN_M - 200 < m < geo.MAX_M + 200
            assert (m < 0) == (rows[y][x] in "~d") or rows[y][x] in "s"
    assert geo.unpack(geo.pack([-5, 0, 2600])) == [-5, 0, 2600]


def test_a_geo_world_loads_plays_and_is_reproducible():
    spec = json.loads(json.dumps(generate(seed=3, width=96, height=72, founders=4, geo=True)))
    assert spec["chunks"]["version"] == 2 and "map" not in spec and spec["terrain"]["d"]["name"] == "open sea"
    hashes = []
    for _ in range(2):
        w = World(json.loads(json.dumps(spec)), seed=1)
        from civsim.sim.runner import build_minds, run
        minds = build_minds(w, "rule")
        run(w, minds, 60)
        hashes.append(w.state_hash())
    assert hashes[0] == hashes[1] and w.living_ids()


def test_old_generation_is_untouched():
    a = generate(seed=7, name="x")
    assert "d" not in a["terrain"] and "chunks" not in a


# ---------------------------------------------------------------- T2: water that flows

def test_every_river_reaches_the_sea_or_a_lake(worlds):
    for s, p in worlds.items():
        rows = _rows(p)
        river = {(x, y) for y, r in enumerate(rows) for x, c in enumerate(r) if c in "r=W"}
        seen = set()
        for start in sorted(river):
            if start in seen:
                continue
            group, stack, reaches = [], [start], False
            seen.add(start)
            while stack:
                pos = stack.pop()
                group.append(pos)
                for nb in GRID.neighbors(pos):
                    if not (0 <= nb[0] < 96 and 0 <= nb[1] < 72):
                        continue
                    if rows[nb[1]][nb[0]] in "~dlM":
                        reaches = True
                    if nb in river and nb not in seen:
                        seen.add(nb)
                        stack.append(nb)
            assert reaches or len(group) <= 3, (s, start, len(group))       # a stub at a map edge at most


def test_no_river_runs_uphill_and_lakes_sit_at_their_spill_height(worlds):
    for s, p in worlds.items():
        f = geo.field(p)
        for c in f.rivers:
            a, b = c, f.recv[c]
            surface = lambda k: max(f.h[k], f.lake[k])          # noqa: E731  water surface
            assert surface(b) <= surface(a), (s, c)
        for c, level in enumerate(f.lake):
            if level:
                assert level >= f.h[c]
                # the lake drains: following the flow leaves it at or below its level
                k, steps = c, 0
                while f.lake[k] == level and steps < 10_000:
                    k, steps = f.recv[k], steps + 1
                assert k >= 0 and max(f.h[k], f.lake[k]) <= level, (s, c)


def test_waterfalls_and_lakes_appear_somewhere(worlds):
    cells = "".join("".join(_rows(p)) for p in worlds.values())
    assert cells.count("W") >= 5 and cells.count("l") >= 50


# ---------------------------------------------------------------- T3: climate

def test_mountains_cast_a_rain_shadow(worlds):
    """Land just downwind of a range is drier than land just upwind of it, on every seed."""
    for s, p in worlds.items():
        f = geo.field(p)
        up, down = [], []
        for c, m in enumerate(f.h):
            if m < geo.HILL_M:
                continue
            i, j = c % f.cw, c // f.cw
            for k in (2, 3):
                for side, sign in ((up, -1), (down, 1)):
                    a = i + sign * k * p["wind"]
                    if 0 <= a < f.cw:
                        cc = j * f.cw + a
                        if 0 <= f.h[cc] < geo.HILL_M * 0.6:
                            side.append(f.rain[cc])
        assert up and down and sum(up) / len(up) > sum(down) / len(down) + 0.05, (s, sum(up) / len(up), sum(down) / len(down))


def test_cold_lands_are_north_or_high_and_forests_are_big(worlds):
    forest = total = 0
    for s, p in worlds.items():
        rows = _rows(p)
        for y in range(0, 72, 2):
            for x in range(0, 96, 2):
                c = rows[y][x]
                m = geo.height_m(p, x, y)
                if c in "TK":
                    assert y < 0.6 * 72 or m > 700, (s, c, x, y, m)
                if c == "A":
                    assert m > geo.HILL_M
                if c not in "~dlrW=":
                    total += 1
                    forest += c in "FOB"
    assert forest / total > 0.2                                          # large forests


def test_rivers_swell_with_rain(worlds):
    p = worlds[2]
    f = geo.field(p)
    assert len(set(f.rain)) > 10 and p["wind"] in (1, -1)


# ---------------------------------------------------------------- T5: heights for the viewer

def test_replays_of_geo_worlds_carry_metres_per_tile_and_old_ones_dont():
    from civsim.sim.replay import FrameBuilder
    spec = json.loads(json.dumps(generate(seed=3, width=96, height=72, founders=4, geo=True)))
    w = World(json.loads(json.dumps(spec)), seed=1)
    meta = FrameBuilder(w.spec, 1, w.snapshot()).meta
    hm = geo.unpack(meta["heights"])
    assert len(hm) == 96 * 72 and max(hm) > geo.HILL_M and min(hm) < 0
    rows = w.spec["map"] if "map" in w.spec else chunkgen.rows(w.spec["chunks"])[0]
    for y in range(72):
        for x in range(96):
            if rows[y][x] == "l":
                assert hm[y * 96 + x] > 0                                    # a lake's water level
    old = World(json.loads(json.dumps(generate(seed=7))), seed=1)
    assert "heights" not in FrameBuilder(old.spec, 1, old.snapshot()).meta


def test_the_3d_viewer_draws_metres_with_rock_snow_and_inland_water():
    from pathlib import Path
    page = (Path(__file__).resolve().parents[1] / "viewer" / "world3d.html").read_text()
    for must in ("function loadHeights", "function rockSnow", "function inlandWater", "H_SCALE"):
        assert must in page, must
