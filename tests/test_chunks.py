"""W2: chunked generation. Terrain is a pure function of the seed; files keep only what changed."""
import json

from civsim.protocol.geometry import get_grid
from civsim.sim.runner import build_minds, step
from civsim.world import chunkgen
from civsim.world.gen import generate
from civsim.world.world import World
from tests.conftest import act, turn


def chunked(seed=8, w=64, h=48, **kw):
    return generate(seed=seed, width=w, height=h, founders=6, bands=2, fire=True, build=True, chunked=True, **kw)


def test_a_chunked_file_keeps_no_map():
    spec = chunked()
    assert "map" not in spec and "elevation" not in spec and spec["chunks"]["size"] == 32
    assert spec["delta"] == {}
    full = chunkgen.expand(spec)
    assert len(full["map"]) == 48 and len(full["map"][0]) == 64


def test_each_chunk_can_be_computed_alone():
    spec = chunked()
    p = spec["chunks"]
    terrain, elev = chunkgen.rows(p)
    grid = get_grid("hex")
    alone = chunkgen.chunk(p, 1, 1, grid)                       # x 32..63, y 32..47
    assert all(terrain[y][x] == s and int(elev[y][x]) == d for (x, y), (s, d) in alone.items())
    assert len(alone) == 32 * 16
    other = chunkgen.chunk(chunkgen.params(9, 64, 48), 1, 1, grid)
    assert other != alone


def test_a_chunked_world_plays_exactly_like_its_twin_with_the_map_written_out():
    spec = chunked()
    twin = chunkgen.expand(json.loads(json.dumps(spec)))
    twin.pop("chunks")

    def run(s):
        w = World(json.loads(json.dumps(s)), seed=3)
        minds = build_minds(w, "rule")
        for _ in range(300):
            step(w, minds)
        return w.state_hash(), len(w.living_ids()), len(w.buildings)
    assert run(spec) == run(twin)


def test_the_file_grows_with_changes_not_with_area():
    small, big = chunked(w=64, h=48), chunked(w=192, h=144)
    s, b = len(json.dumps(small)), len(json.dumps(big))
    assert b < s * 1.3                                            # 9x the area, about the same file
    full = len(json.dumps(chunkgen.expand(big)))
    assert full > b + 192 * 144                                   # the written-out map is what's saved


def test_deltas_record_only_what_people_changed():
    spec = chunked()
    w = World(spec, seed=1)
    assert chunkgen.delta(w) == {}
    p = next(iter(w.people.values()))
    tile = next(t for t in w.tiles.values() if t.resources.get("wood", 0) > 2 and w.walkable(t.pos))
    p.pos = tile.pos
    turn(w, {p.id: act("gather", resource="wood")})
    d = chunkgen.delta(w)
    key = f"{tile.pos[0]},{tile.pos[1]}"
    assert key in d and d[key]["resources"]["wood"] == tile.resources["wood"]
    saved = dict(spec, delta=d)
    again = World(json.loads(json.dumps(saved)), seed=1)
    assert again.tiles[tile.pos].resources["wood"] == tile.resources["wood"]


def test_terrain_changes_live_in_the_delta_too():
    spec = generate(seed=8, width=64, height=48, founders=4, bands=1, magic=True, chunked=True)
    stones = {k for k, v in spec["delta"].items() if v.get("terrain") == "L"}
    assert len(stones) == 4
    w = World(spec)
    assert all(w.tiles[tuple(int(v) for v in k.split(","))].terrain == "standing stones" for k in stones)


def test_chunked_worlds_have_the_old_mix_of_land():
    terrain, _ = chunkgen.rows(chunked(w=96, h=72)["chunks"])
    cells = "".join(terrain)
    share = lambda s: sum(cells.count(c) for c in s) / len(cells)     # noqa: E731
    assert 0.3 < share("~") < 0.45                                   # about 38% sea, as before
    for sym in "GFOHMPrCs":
        assert sym in cells, sym
