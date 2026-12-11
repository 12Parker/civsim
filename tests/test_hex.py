"""Hex grid: geometry, the hex world, minds and viewer on hexes."""
import shutil
from pathlib import Path

import pytest

from civsim.mind.backends.rule_bot import RuleBackend
from civsim.mind.llm.prompt import render
from civsim.mind.mind import Mind
from civsim.protocol.geometry import HexGrid, SquareGrid, get_grid
from civsim.protocol.legal import legal_actions
from civsim.sim.log import TurnLogger
from civsim.sim.replay import build_replay, write_html
from civsim.sim.runner import DEFAULT_WORLD, LLMOptions, build_minds, run, step
from civsim.world.world import World
from tests.conftest import act, turn

from tests.conftest import HEX
OPPOSITE = {"e": "w", "w": "e", "ne": "sw", "sw": "ne", "nw": "se", "se": "nw"}


@pytest.fixture
def hexworld():
    return World.from_file(HEX)


# ---------------------------------------------------------------- geometry

def test_hex_neighbours_are_one_step_and_reversible():
    g = HexGrid()
    for row in range(5):
        for col in range(5):
            p = (col, row)
            assert len(set(g.neighbors(p))) == 6
            for d in g.dirs:
                q = g.step(p, d)
                assert g.distance(p, q) == 1 and g.step(q, OPPOSITE[d]) == p


def test_hex_distance_is_a_metric():
    g = HexGrid()
    pts = [(c, r) for c in range(6) for r in range(6)]
    for a in pts[::5]:
        for b in pts[::7]:
            assert g.distance(a, b) == g.distance(b, a)
            for c in pts[::11]:
                assert g.distance(a, c) <= g.distance(a, b) + g.distance(b, c)
    assert g.distance((0, 0), (3, 0)) == 3
    assert g.distance((0, 0), (0, 2)) == 2       # two rows down, zig-zag
    assert g.distance((0, 0), (0, 1)) == 1       # from an even row, south-east is straight below
    assert g.distance((1, 1), (2, 2)) == 1       # from an odd row, south-east is one column right


def test_hex_radius_counts():
    g = HexGrid()
    assert len(g.within((5, 5), 1, 20, 20)) == 7
    assert len(g.within((5, 5), 2, 20, 20)) == 19
    assert set(g.within((0, 0), 1, 20, 20)) == {(0, 0), (1, 0), (0, 1)}   # clipped at the corner


def test_hex_descriptions():
    g = HexGrid()
    assert g.describe((2, 2), (2, 2)) == "here"
    assert g.describe((2, 2), (4, 2)) == "2 steps east"
    assert g.describe((2, 2), (2, 1)) == "1 step north-east"
    assert g.describe((2, 2), (1, 1)) == "1 step north-west"
    assert g.describe((2, 2), (2, 0)) == "2 steps north"


def test_square_grid_keeps_old_rules():
    g = SquareGrid()
    assert g.distance((0, 0), (2, 1)) == 2 and g.path_distance((0, 0), (2, 1)) == 3
    assert get_grid(None).name == "square"
    with pytest.raises(ValueError):
        get_grid("triangle")


# ---------------------------------------------------------------- the hex world

def test_the_pair_is_the_default_world():
    assert Path(DEFAULT_WORLD).name == "realm-pair.json" and Path(DEFAULT_WORLD).exists()


def test_hex_world_moves_and_vision(hexworld):
    obs = hexworld.observe("ada")
    assert obs["world"]["grid"] == "hex" and obs["world"]["directions"] == ["e", "ne", "nw", "w", "sw", "se"]
    assert len(obs["visible_tiles"]) == len(HexGrid().within((2, 1), 2, 9, 8))
    moves = [o["key"] for o in obs["options"] if o["key"].startswith("move_")]
    assert len(moves) >= 5
    errs, _ = turn(hexworld, {"ada": act("move", dir="se")})
    assert errs["ada"] is None and hexworld.people["ada"].pos == (3, 2)   # odd row 1: se shifts right
    errs, _ = turn(hexworld, {"ada": act("move", dir="n")})
    assert "dir must be one of" in errs["ada"]                # no plain north on hexes


def test_hex_fishing_uses_hex_adjacency(hexworld):
    bram = hexworld.people["bram"]                              # (3, 4): water to the e and ne
    bram.add("fishing_rod")
    errs, _ = turn(hexworld, {"bram": act("gather", resource="fish")})
    assert errs["bram"] is None and bram.count("fish") == 1


def test_hex_talk_range(hexworld):
    ada, bram = hexworld.people["ada"], hexworld.people["bram"]
    ada.pos, bram.pos = (2, 2), (2, 3)                          # (2,3) is south-east of (2,2)
    assert hexworld.distance(ada.pos, bram.pos) == 1
    errs, _ = turn(hexworld, {"ada": act("talk", to="bram", topic="stone_axe")})
    assert errs["ada"] is None and "stone_axe" in bram.known_recipes


def test_every_hex_option_is_valid():
    world = World.from_file(HEX, seed=5)
    minds = build_minds(world, "rule")
    for _ in range(100):
        for pid in world.living_ids():
            for o in legal_actions(world, pid):
                assert world.validate(world.people[pid], o.action) is None
        step(world, minds)


def test_rule_bots_thrive_on_hexes():
    built, learned = 0, 0
    for seed in range(1, 6):
        world = World.from_file(HEX, seed=seed)
        start = sum(len(p.known_recipes) for p in world.people.values())
        minds = build_minds(world, "rule")
        for _ in range(300):
            step(world, minds)
        assert all(p.alive for p in world.people.values()), f"death on seed {seed}"
        built += len(world.buildings)
        learned += sum(len(p.known_recipes) for p in world.people.values()) - start
        rejected = sum(v["rejected"] for st in world.stats.values() for v in st.values())
        ok = sum(v["ok"] for st in world.stats.values() for v in st.values())
        assert rejected / (ok + rejected) < 0.03
    assert built / 5 >= 5 and learned / 5 >= 8


def test_decisions_backend_on_hexes():
    world = World.from_file(HEX, seed=2)
    minds = build_minds(world, "decisions", LLMOptions(fake=True))
    for _ in range(80):
        events = step(world, minds)
        assert not [e for e in events if e["kind"] == "action_rejected" and e["data"]["stage"] == "submit"]
    text = render(world.observe("ada"), minds["ada"])
    assert "step" in text                                       # hex directions read "N steps <compass>"


def test_rule_bot_paths_around_the_lake(hexworld):
    bram = hexworld.people["bram"]
    bram.pos = (2, 3)                                            # west of the lake
    m = Mind("bram", RuleBackend(0), traits=[])
    m.perceive(hexworld.observe("bram"))
    for _ in range(12):
        obs = hexworld.observe("bram")
        m.perceive(obs)
        a = RuleBackend(0)._step_toward(obs, m, (7, 3), "crossing")
        assert a is not None
        err = hexworld.submit("bram", a)
        hexworld.resolve_turn()
        assert err is None
        if bram.pos == (7, 3):
            break
    assert hexworld.distance(bram.pos, (7, 3)) <= 1


# ---------------------------------------------------------------- viewer

def test_hex_replay_and_viewer(tmp_path):
    world = World.from_file(HEX, seed=1)
    minds = build_minds(world, "rule")
    path = tmp_path / "hex.jsonl"
    with TurnLogger(path) as log:
        log.header(world, {pid: "rule" for pid in minds})
        run(world, minds, 30, log)
        log.footer(world)
    replay = build_replay(path)
    assert replay["meta"]["grid"] == "hex"
    out = write_html(replay, tmp_path / "hex.html")
    pw = pytest.importorskip("playwright.sync_api")
    chrome = shutil.which("google-chrome") or shutil.which("chromium")
    if not chrome:
        pytest.skip("no browser available")
    errors = []
    with pw.sync_playwright() as p:
        b = p.chromium.launch(executable_path=chrome, args=["--no-sandbox"])
        page = b.new_page()
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(out.as_uri())
        page.evaluate("show(29)")
        assert page.locator("#map polygon").count() == 9 * 8
        b.close()
    assert errors == []
