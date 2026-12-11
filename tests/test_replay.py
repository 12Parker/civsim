"""Milestone 7: replay export and viewer page."""
import json
import shutil

import pytest

from civsim.sim.log import TurnLogger
from civsim.sim.replay import PLACEHOLDER, VIEWER, build_replay, write_html
from civsim.sim.runner import build_minds, run
from civsim.world.world import World
from tests.conftest import PROTO


@pytest.fixture(scope="module")
def logged(tmp_path_factory):
    path = tmp_path_factory.mktemp("runs") / "run.jsonl"
    world = World.from_file(PROTO, seed=2)
    minds = build_minds(world, "rule")
    with TurnLogger(path) as log:
        log.header(world, {pid: "rule" for pid in minds})
        run(world, minds, 40, log)
        log.footer(world)
    return path, world


def test_log_records_compact_state(logged):
    path, _ = logged
    turns = [json.loads(l) for l in path.read_text().splitlines() if '"type":"turn"' in l]
    assert all("state" in t for t in turns)
    assert len(turns[0]["state"]["people"]) == 3
    assert all(len(t["state"]["tiles"]) < 64 for t in turns[1:])   # only changed tiles


def test_replay_reconstructs_the_world(logged):
    path, world = logged
    r = build_replay(path)
    assert r["meta"]["turns"] == 40 and len(r["frames"]) == 40
    tiles = dict(r["initial"]["tiles"])
    for f in r["frames"]:
        tiles.update(f["tiles"])
    for pos, t in world.tiles.items():
        assert tiles[f"{pos[0]},{pos[1]}"]["r"] == t.to_dict()["resources"]
    from civsim.sim.replay import fill_forward
    last = fill_forward(r["frames"])[-1]                  # R1: frames leave out what didn't change
    for pid, p in world.people.items():
        assert tuple(last["people"][pid]["pos"]) == p.pos
    assert set(last["minds"]["ada"]) >= {"drives", "mood", "recalled", "relations"}
    assert all("text" in e for f in r["frames"] for e in f["events"])


def test_viewer_page_embeds_replay(logged, tmp_path):
    path, _ = logged
    assert PLACEHOLDER in VIEWER.read_text()
    out = write_html(build_replay(path), tmp_path / "v.html")
    html = out.read_text()
    assert PLACEHOLDER not in html and '"frames":[' in html and "</script" not in html.split("const EMBEDDED")[1][:200]


def test_viewer_runs_without_errors(logged, tmp_path):
    pw = pytest.importorskip("playwright.sync_api")
    chrome = shutil.which("google-chrome") or shutil.which("chromium")
    if not chrome:
        pytest.skip("no browser available")
    path, _ = logged
    out = write_html(build_replay(path), tmp_path / "v.html")
    errors = []
    with pw.sync_playwright() as p:
        b = p.chromium.launch(executable_path=chrome, args=["--no-sandbox"])
        page = b.new_page()
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(out.as_uri())
        for t in (0, 9, 10, 39):
            page.evaluate(f"show({t})")
        page.keyboard.press("ArrowLeft")
        page.click("#card-cleo")
        assert "Turn 39" in page.inner_text("#story-title")
        b.close()
    assert errors == []



def test_3d_replay_page_embeds_frames_with_elevation_and_animals(tmp_path):
    from civsim.sim.replay import VIEWER_3D, build_replay, write_html
    from civsim.sim.runner import build_minds, run
    from civsim.sim.log import TurnLogger
    from civsim.world import gen
    from civsim.world.world import World
    w = World(gen.generate(seed=7))
    minds = build_minds(w, "rule")
    with TurnLogger(tmp_path / "r.jsonl") as log:
        log.header(w, {})
        run(w, minds, 5, log)
    replay = build_replay(tmp_path / "r.jsonl")
    assert replay["meta"]["elevation"] and replay["frames"][0]["animals"][0][3].startswith("a")
    out = write_html(replay, tmp_path / "w.html", VIEWER_3D)
    assert '"elevation"' in out.read_text() and "OrbitControls" in out.read_text()
