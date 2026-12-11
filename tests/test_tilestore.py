"""W5: chunk-backed tiles. Only awake chunks hold Tile objects; sleeping ones keep only what changed."""
import json
import pickle

from civsim.sim.runner import build_minds, step
from civsim.world import dormancy
from civsim.world.gen import generate
from civsim.world.tilestore import TileStore
from civsim.world.world import World

SPEC = generate(seed=8, width=128, height=96, founders=4, bands=1, fire=True, build=True, chunked=True, dormant=True)


def world(lazy=True, seed=1, spec=SPEC) -> World:
    s = json.loads(json.dumps(spec))
    if not lazy:
        s["chunks"].pop("lazy")
    return World(s, seed)


def full_tiles(w):
    """Every tile's state, without building anything in a lazy world."""
    get = w.tiles.view if isinstance(w.tiles, TileStore) else w.tiles.__getitem__
    out = []
    for p in w.tile_order:
        t = get(p)
        out.append((p, t.terrain, {k: v for k, v in t.resources.items() if v}, dict(t.max_resources),
                    dict(t.regen_every), t.building_id))
    return out


def run(w, turns):
    minds = build_minds(w, "rule")
    for _ in range(turns):
        step(w, minds)
    return w


def test_lazy_tiles_play_exactly_like_built_ones():
    a = world(lazy=True, seed=2)
    a.tiles.keep = 0                                               # pack every sleeping chunk (no L1 budget)
    a, b = run(a, 300), run(world(lazy=False, seed=2), 300)
    assert isinstance(a.tiles, TileStore) and not isinstance(b.tiles, TileStore)
    assert full_tiles(a) == full_tiles(b)                          # tile for tile
    sa, sb = a.snapshot(), b.snapshot()
    for key in ("people", "buildings", "animals", "parts", "weather"):
        assert sa.get(key) == sb.get(key), key
    assert dormancy.asleep(a) == dormancy.asleep(b)
    assert len(sa["tiles"]) < len(sb["tiles"]) * 0.6                # snapshots skip untouched sleeping tiles


def test_packing_a_chunk_and_building_it_again_changes_nothing():
    w = world()
    store = w.tiles
    c = (2, 1)
    pos = next(p for p in store.positions(c) if w.walkable(p))
    t = store[pos]
    t.resources["wood"] = 0
    t.resources.pop("berries", None)
    t.resources["clay"] = 3
    t.max_resources["clay"] = 3
    t.regen_every["berries"] = 4
    t.building_id = "b7"
    before = [(q, store[q].resources.copy(), store[q].max_resources.copy(), store[q].regen_every.copy(),
               store[q].building_id) for q in store.positions(c)]
    store.unload(c)
    assert c not in store.chunks and pos not in store.loaded and len(store.saved[c]) == 1
    assert store.view(pos).resources == t.resources                        # readable without building
    after = [(q, store[q].resources.copy(), store[q].max_resources.copy(), store[q].regen_every.copy(),
              store[q].building_id) for q in store.positions(c)]
    assert after == before and c not in store.saved


def test_far_chunks_are_never_built():
    w = run(world(seed=3), 100)
    store = w.tiles
    asleep = set(dormancy.asleep(w))
    assert asleep and not (store.chunks & asleep)                  # sleeping chunks hold no tiles
    assert len(store.loaded) < len(store) * 0.6
    for c in asleep:
        assert all(p in store.saved.get(c, {}) or p not in store.loaded for p in store.positions(c))


def test_snapshots_report_changes_in_sleeping_chunks():
    w = world(seed=4)
    run(w, 5)
    c = next(iter(dormancy.asleep(w)))
    pos = next(p for p in w.tiles.positions(c) if w.terrain_at(p).resources.get("wood", 0) > 1)
    w.tiles[pos].resources["wood"] = 1
    w.tiles.sleep([c])
    snap = {tuple(t["pos"]): t for t in w.snapshot()["tiles"]}
    assert snap[pos]["resources"]["wood"] == 1
    assert len(snap) < len(w.tiles)


def test_checkpoints_hold_only_the_awake_area():
    big = generate(seed=8, width=256, height=192, founders=4, bands=1, chunked=True, dormant=True)
    lazy, built = run(world(True, 1, big), 30), run(world(False, 1, big), 30)
    small, full = len(pickle.dumps(lazy)), len(pickle.dumps(built))
    assert small < full / 3
    again = pickle.loads(pickle.dumps(lazy))
    assert again.state_hash() == lazy.state_hash()
    run(again, 20)
    run(lazy, 20)
    assert again.state_hash() == lazy.state_hash()                 # a resumed run carries on the same


def test_lazy_runs_reproduce():
    a, b = run(world(seed=5), 200), run(world(seed=5), 200)
    assert a.state_hash() == b.state_hash() and full_tiles(a) == full_tiles(b)


def test_viewers_fill_left_out_tiles_from_their_terrain():
    from pathlib import Path
    from civsim.sim.replay import FrameBuilder
    w = world()
    fb = FrameBuilder(w.spec, w.seed, w.snapshot(), {})
    grass = next(sym for sym, t in w.spec["terrain"].items() if t["name"] == "forest")
    assert fb.meta["terrain_resources"][grass]["wood"] > 0
    for page in ("viewer/viewer.html", "viewer/world3d.html"):
        assert "R.meta.terrain_resources?.[rows[y][x]]" in Path(page).read_text()


def test_sleeping_chunks_stay_built_within_the_budget_and_play_the_same():
    # L1: packing every sleeping chunk at once made people at the edge rebuild the same chunks every turn
    a = world(lazy=True, seed=2)
    a.tiles.keep = 4
    a, b = run(a, 300), run(world(lazy=False, seed=2), 300)
    assert full_tiles(a) == full_tiles(b)
    awake = len(dormancy._state(a)) - len(dormancy.asleep(a))
    assert len(a.tiles.chunks) <= max(4, awake)
