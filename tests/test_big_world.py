"""M28: bigger worlds with several founding bands; the animal update stays fast and exact."""
import hashlib
import json
from pathlib import Path

from civsim.evo import looks as L
from civsim.sim.culture import Culture
from civsim.world.animals import _Near
from civsim.world.gen import ANIMALS, BASE_AREA, generate
from civsim.world.world import World

WORLDS = Path(__file__).resolve().parents[1] / "worlds"


def test_single_band_worlds_are_unchanged():
    made = json.loads(json.dumps(generate(seed=7, name="frontier")))       # tuples become lists, as in the old file
    digest = hashlib.sha256(json.dumps(made, sort_keys=True).encode()).hexdigest()[:16]
    assert digest == "3f3685f69fdfdef0"                                   # worlds/frontier.json before it was removed


def test_bands_settle_apart_with_their_own_camp_and_friends():
    spec = generate(seed=8, width=64, height=48, founders=6, bands=3)
    people = spec["people"]
    by_band = {}
    for p in people:
        by_band.setdefault(p["band"], []).append(p)
    assert sorted(by_band) == [0, 1, 2] and all(len(v) == 6 for v in by_band.values())
    for band, members in by_band.items():
        ids = {m["id"] for m in members}
        for m in members:
            assert set(m["acquaintances"]) == ids - {m["id"]}          # they know their own band only
    assert len(spec["buildings"]) == 6                                   # a hut and a fire each
    world = World(spec)
    camps = [b.pos for b in world.buildings.values() if b.type == "hut"]
    assert min(world.distance(a, b) for i, a in enumerate(camps) for b in camps[i + 1:]) >= 8


def test_bigger_maps_scale_rivers_islands_and_animals():
    big = generate(seed=8, width=64, height=48)
    ratio = 64 * 48 / BASE_AREA
    assert big["animals"]["deer"]["start"] == round(ANIMALS["deer"]["start"] * ratio)
    assert sum(row.count("r") for row in big["map"]) > 0


def test_each_band_has_its_own_look_and_dress():
    spec = generate(seed=8, width=64, height=48, founders=6, bands=3)
    looks = L.founders(spec, 8)
    band_of = {p["id"]: p["band"] for p in spec["people"]}
    mean_skin = {b: sum(looks[p]["skin"] for p in band_of if band_of[p] == b) / 6 for b in range(3)}
    assert len({round(v, 2) for v in mean_skin.values()}) == 3
    c = Culture(8, list(band_of), band_of)
    for b in range(3):
        styles = [c.style[p] for p in band_of if band_of[p] == b]
        assert max(styles.count(s) for s in set(styles)) >= 3          # each band mostly dresses alike


def test_spatial_buckets_find_exactly_what_a_scan_finds():
    import random

    class A:
        def __init__(self, pos):
            self.pos = pos
    rng = random.Random(3)
    world = World.from_file(WORLDS / "realm.json")
    things = [A((rng.randrange(world.width), rng.randrange(world.height))) for _ in range(400)]
    grid = _Near(things)
    for _ in range(200):
        pos, radius = (rng.randrange(world.width), rng.randrange(world.height)), rng.randrange(1, 6)
        scan = [a for a in things if world.distance(a.pos, pos) <= radius]
        assert [a for a in grid.near(pos, radius) if world.distance(a.pos, pos) <= radius] == scan


def test_realm_world_loads():
    w = World.from_file(WORLDS / "realm.json")
    assert (w.width, w.height) == (96, 72) and len(w.people) == 40
    assert len({p.get("band") for p in w.spec["people"]}) == 4


def test_a_fixed_cast_with_fewer_animals():
    spec = generate(seed=8, width=64, height=48, founders=2, bands=1, lifecycle=False, animal_scale=0.1)
    assert "life" not in spec and len(spec["people"]) == 2
    ratio = 64 * 48 / BASE_AREA
    assert spec["animals"]["wolf"]["start"] == max(1, round(ANIMALS["wolf"]["start"] * ratio * 0.1))
    pair = World.from_file(WORLDS / "realm-pair.json")
    assert pair.life is None and len(pair.people) == 2
