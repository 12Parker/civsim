"""Evolution: genomes, living world, life cycle, world generator, search, long-run replays."""
import random
import statistics

import pytest

from civsim.evo import genome as G
from civsim.evo import search, worldgen
from civsim.evo.metrics import evaluate
from civsim.mind.backends.rule_bot import RuleBackend
from civsim.mind.mind import Mind
from civsim.protocol.legal import legal_actions
from civsim.sim.log import TurnLogger
from civsim.sim.replay import build_replay, write_html
from civsim.sim.runner import build_minds, run, step
from civsim.world import ecology, lifecycle
from civsim.world.world import World
from tests.conftest import PROTO, act, kinds, turn


def gen(seed=1, **kw):
    return worldgen.generate(worldgen.WORLD_DEFAULT, seed=seed, **kw)


# ---------------------------------------------------------------- genomes

def test_founders_get_genomes_from_traits(world):
    ada, cleo = world.people["ada"].genome, world.people["cleo"].genome
    assert ada["curiosity"] == pytest.approx(1.6 * 1.2) and ada["ambition"] == pytest.approx(1.7 * 1.2)
    assert cleo["social"] == pytest.approx(1.8 * 1.2)
    assert ada["metabolism"] == 1.0 and G.vision(ada) == 2


def test_genome_bounds_crossover_mutation():
    rng = random.Random(1)
    a, b = G.random_genome(rng), G.random_genome(rng)
    for _ in range(200):
        c = G.child_genome(a, b, rng, rate=1.0, sigma=0.5)
        for g, (lo, hi, _) in G.GENES.items():
            assert lo <= c[g] <= hi
    c = G.crossover(a, b, rng)
    assert all(c[g] in (a[g], b[g]) for g in G.GENES)
    assert G.mutate(a, rng, rate=0.0) == a
    assert G.clamp({"kin": 99})["kin"] == 2.5


def test_trait_words_come_from_genes():
    g = G.clamp({"curiosity": 2.2, "social": 0.5, "metabolism": 1.5, "vision": 3})
    words = G.describe(g)
    assert {"curious", "solitary", "fast-living", "sharp-eyed"} <= set(words)
    assert G.describe(G.default_genome()) == ["ordinary"]


def test_metabolism_and_vision_cost_food(world):
    ada, bram = world.people["ada"], world.people["bram"]
    ada.genome = G.clamp({**ada.genome, "metabolism": 1.6, "vision": 3})
    bram.genome = G.clamp({**bram.genome, "metabolism": 0.6, "vision": 1})
    for _ in range(12):
        turn(world, {})
    assert ada.satiety < world.people["cleo"].satiety < bram.satiety
    assert len(world.observe("ada")["visible_tiles"]) > len(world.observe("cleo")["visible_tiles"]) \
        > len(world.observe("bram")["visible_tiles"])


def test_fast_metabolism_rests_faster(world):
    ada = world.people["ada"]
    ada.genome = G.clamp({**ada.genome, "metabolism": 1.6})
    ada.energy = 0
    turn(world, {"ada": act("rest")})
    assert ada.energy == 5


def test_mind_takes_drive_multipliers_from_genes(world):
    world.people["ada"].genome = G.clamp({"curiosity": 0.5, "kin": 2.0})
    m = Mind("ada", RuleBackend(0), traits=["curious"])
    m.perceive(world.observe("ada"))
    assert m.drives.mult["curiosity"] == 0.5 and m.drives.mult["kin"] == 2.0


# ---------------------------------------------------------------- world generator

def test_generated_worlds_are_playable():
    rng = random.Random(3)
    made = 0
    for seed in range(40):
        try:
            spec = worldgen.generate(worldgen.random_world(rng), seed=seed)
        except worldgen.InvalidWorld:
            continue
        made += 1
        w = World(spec)
        assert (w.width, w.height) == (16, 12) and len(w.people) == 12 and w.grid.name == "hex"
        land = worldgen._largest_land(spec["map"])
        for p in w.people.values():
            assert w.tiles[p.pos].terrain == "grass" and p.pos in land
            assert lifecycle.is_adult(w, p)
        assert w.life and "ecology" in spec
    assert made >= 30


def test_world_genes_shape_the_map():
    wet = worldgen.generate({**worldgen.WORLD_DEFAULT, "water": 0.2, "forest": 0.1}, seed=1)
    dry = worldgen.generate({**worldgen.WORLD_DEFAULT, "water": 0.03, "forest": 0.4}, seed=1)
    count = lambda spec, c: sum(row.count(c) for row in spec["map"])   # noqa: E731
    assert count(wet, "W") > 3 * count(dry, "W") and count(dry, "F") > 2 * count(wet, "F")
    assert worldgen.generate(worldgen.WORLD_DEFAULT, seed=5) == worldgen.generate(worldgen.WORLD_DEFAULT, seed=5)


# ---------------------------------------------------------------- living world

def test_stripped_tiles_stay_barren_until_recolonised():
    spec = gen()
    spec["ecology"]["berries"] = {"growth": 0.5, "spread": 0.0}
    w = World(spec)
    grass = next(p for p in w.tile_order if w.tiles[p].terrain == "grass")
    w.tiles[grass].resources["berries"] = 0
    half = next(p for p in w.tile_order if w.tiles[p].terrain == "grass" and p != grass)
    w.tiles[half].resources["berries"] = 1
    for _ in range(60):
        w.resolve_turn()
    assert w.tiles[grass].resources["berries"] == 0          # no spread: barren for good
    assert w.tiles[half].resources["berries"] == w.tiles[half].max_resources["berries"]
    spec["ecology"]["berries"]["spread"] = 0.1
    w2 = World(spec)
    w2.tiles[grass].resources["berries"] = 0
    for _ in range(60):
        w2.resolve_turn()
    assert w2.tiles[grass].resources["berries"] > 0           # neighbours reseed it


def test_seasons_cycle_and_winter_slows_growth():
    w = World(gen())
    names = []
    for _ in range(4):
        names.append(ecology.season(w)[0])
        w.turn += 30
    assert names == ["spring", "summer", "autumn", "winter"]
    w.turn = 95
    assert ecology.season(w) == ("winter", 0.5)
    assert w.observe("f0")["world"]["season"] == "winter"


def test_ecology_is_deterministic():
    a, b = World(gen(), seed=4), World(gen(), seed=4)
    ma, mb = build_minds(a, "rule"), build_minds(b, "rule")
    run(a, ma, 200)
    run(b, mb, 200)
    assert a.state_hash() == b.state_hash()


# ---------------------------------------------------------------- life cycle

def _pair(spec=None):
    w = World(spec or gen())
    a, b = w.people["f0"], w.people["f1"]
    b.pos = w.neighbors(a.pos)[0] if w.walkable(w.neighbors(a.pos)[0]) else a.pos
    a.inventory = {"wood": 6, "stone": 2}
    assert w.submit("f0", act("build", type="hut")) is None
    w.resolve_turn()
    return w, a, b


def test_family_needs_consent_from_both():
    w, a, b = _pair()
    n = len(w.people)
    _, ev = turn(w, {"f0": act("start_family", **{"with": "f1"})})
    assert "family_proposed" in kinds(ev, "f0") and len(w.people) == n
    assert w.observe("f1")["self"]["proposals"] == ["f0"]
    _, ev = turn(w, {"f1": act("start_family", **{"with": "f0"})})
    born = next(e for e in ev if e["kind"] == "born")
    child = w.people[born["data"]["child"]]
    assert child.parents == ("f0", "f1") and child.generation == 1 and child.known_recipes == set()
    assert not lifecycle.is_adult(w, child) and child.capacity == 10
    assert w.distance(child.pos, b.pos) <= 1
    assert a.satiety <= 7 and a.last_family_turn == b.last_family_turn
    for g in G.GENES:
        lo, hi, _ = G.GENES[g]
        assert lo <= child.genome[g] <= hi


def test_family_requirements():
    w, a, b = _pair()
    b.satiety = 3
    errs, _ = turn(w, {"f0": act("start_family", **{"with": "f1"})})
    assert "not well fed" in errs["f0"]
    b.satiety = 10
    for bld in list(w.buildings.values()):
        bld.type = "fire"
    errs, _ = turn(w, {"f0": act("start_family", **{"with": "f1"})})
    assert "no hut" in errs["f0"]
    errs, _ = turn(World.from_file(PROTO), {"ada": act("start_family", **{"with": "bram"})})
    assert "not part of this world" in errs["ada"]


def test_no_families_with_close_kin_or_children():
    w, a, b = _pair()
    turn(w, {"f0": act("start_family", **{"with": "f1"})})
    _, ev = turn(w, {"f1": act("start_family", **{"with": "f0"})})
    child = w.people[next(e for e in ev if e["kind"] == "born")["data"]["child"]]
    child.pos = a.pos
    a.last_family_turn = -999
    errs, _ = turn(w, {"f0": act("start_family", **{"with": child.id})})
    assert "too young" in errs["f0"]
    child.born_turn = -500
    a.satiety = child.satiety = 10
    errs, _ = turn(w, {"f0": act("start_family", **{"with": child.id})})
    assert "close family" in errs["f0"]


def test_children_join_the_turn_loop_and_grow_up():
    w, a, b = _pair()
    minds = build_minds(w, "rule")
    w.submit("f0", act("start_family", **{"with": "f1"}))
    w.resolve_turn()
    w.submit("f1", act("start_family", **{"with": "f0"}))
    ev = w.resolve_turn()
    cid = next(e for e in ev if e["kind"] == "born")["data"]["child"]
    step(w, minds)
    assert cid in minds and minds[cid].traits == w.people[cid].traits
    w.people[cid].born_turn = w.turn - 400
    ev = w.resolve_turn()
    assert any(e["kind"] == "came_of_age" and e["actor"] == cid for e in ev)
    assert w.people[cid].capacity == 20


def test_old_age_ends_lives_and_frees_minds():
    w = World(gen())
    minds = build_minds(w, "rule")
    w.people["f0"].born_turn = -5000
    died = False
    for _ in range(400):
        ev = step(w, minds)
        if any(e["kind"] == "died" and e["actor"] == "f0" and e["data"]["cause"] == "old age" for e in ev):
            died = True
            break
    assert died and "f0" not in minds and "f0" not in w.living_ids()


def test_inherit_knowledge_switch():
    w, a, b = _pair(gen(life={"inherit_knowledge": True}))
    turn(w, {"f0": act("start_family", **{"with": "f1"})})
    _, ev = turn(w, {"f1": act("start_family", **{"with": "f0"})})
    child = w.people[next(e for e in ev if e["kind"] == "born")["data"]["child"]]
    assert child.known_recipes == a.known_recipes | b.known_recipes


def test_family_options_are_legal_and_described():
    w, a, b = _pair()
    turn(w, {"f0": act("start_family", **{"with": "f1"})})
    opts = {o.key: o for o in legal_actions(w, "f1")}
    assert opts["family_f0"].description.startswith("Agree to start a family")
    assert w.validate(b, opts["family_f0"].action) is None


def test_rule_bot_agrees_only_with_trusted_people():
    w, a, b = _pair()
    turn(w, {"f0": act("start_family", **{"with": "f1"})})
    m = Mind("f1", RuleBackend(0), traits=[])
    m.perceive(w.observe("f1"))
    m.drives.values["kin"] = 0.8
    assert RuleBackend(0)._answer_proposal(w.observe("f1"), m) is None        # stranger
    m.relations.get("f0").trust = 0.9
    ans = RuleBackend(0)._answer_proposal(w.observe("f1"), m)
    assert ans.type == "start_family" and ans.params["with"] == "f0"


# ---------------------------------------------------------------- whole societies

@pytest.fixture(scope="module")
def society():
    return [evaluate(gen(seed), 1500, seed) for seed in (4, 5, 7)]


def test_societies_span_generations_within_food_limits(society):
    thriving = [m for m in society if not m["extinct"] and m["births"] >= 20 and m["max_generation"] >= 4]
    assert len(thriving) >= 2                          # founder luck matters; most groups take hold
    for m in society:
        assert m["peak_pop"] < 150                     # food, not the safety cap (200), sets the ceiling
        assert m["deaths"].get("old age", 0) > 0


def test_neutral_control_runs():
    m = evaluate(gen(2, life={"inheritance": "neutral"}), 600, 2)
    assert m["turns"] == 600 and set(m["genes_end"]) == set(G.GENES)


def test_search_smoke():
    res = search.map_elites(iterations=2, batch=3, turns=150, seeds=1, workers=1)
    assert res["cells"] and all("world" in c for c in res["cells"].values())
    html = search.archive_html(res)
    assert html.startswith("<!DOCTYPE html>") and "World archive" in html
    best = search.ga(generations=1, pop_size=3, turns=120, seeds=1, workers=1)
    assert set(best["best_genome"]) == set(G.GENES)
    assert search._bin(20, search.POP_BINS) == 2 and search._bin(999, search.POP_BINS) == 5


def test_light_log_and_family_replay(tmp_path):
    w = World(gen(2), seed=2)
    minds = build_minds(w, "rule")
    path = tmp_path / "evo.jsonl"
    with TurnLogger(path, light_every=5) as log:
        log.header(w, {})
        run(w, minds, 700, log)
        log.footer(w)
    assert path.stat().st_size < 6_000_000
    r = build_replay(path, every=2)
    assert r["meta"]["families"] and len(r["frames"]) == 70
    assert len(r["series"]["pop"]) == 70 and r["series"]["pop"][-1] == len(r["frames"][-1]["people"])
    born = [pid for pid, p in r["people"].items() if p["generation"] > 0]
    assert born and all(r["people"][b]["color"].startswith("hsl(") for b in born)
    tiles = dict(r["initial"]["tiles"])
    for f in r["frames"]:
        tiles.update(f["tiles"])
    assert statistics.mean(len(f["people"]) for f in r["frames"]) >= 5
    html = write_html(r, tmp_path / "evo.html").read_text()
    assert "The society over time" in html


def test_shadow_genomes_change_nothing_and_follow_the_family_tree():
    runs = {}
    for on in (False, True):
        w = World(gen(4, life={"shadow": on}), seed=4)
        run(w, build_minds(w, "rule"), 400)
        runs[on] = w
    assert runs[True].state_hash() == runs[False].state_hash()          # its own stream: the run is the same
    children = [p for p in runs[True].people.values() if p.parents]
    assert children and all(p.shadow and set(p.shadow) == set(G.GENES) for p in children)
    assert all(p.shadow is None for p in runs[False].people.values())
    assert any(p.shadow != p.genome for p in children)                  # the shadow drifts on its own


def test_shadow_control_reports_real_and_shadow_shifts():
    res = search.shadow_control(turns=300, seeds=1, workers=1, world=None)
    assert set(res["genes"]) == set(G.GENES)
    assert all({"real", "shadow", "gap", "gap_sd", "selected"} <= set(d) for d in res["genes"].values())
