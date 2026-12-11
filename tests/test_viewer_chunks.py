"""W6: the viewer draws big maps in chunks; the server serves chunks and says which are asleep."""
import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from civsim.sim.live import LiveSim
from civsim.sim.runner import LLMOptions, build_minds
from civsim.sim.server import make_handler
from civsim.world import dormancy
from civsim.world.gen import generate
from civsim.world.world import World

ROOT = Path(__file__).resolve().parents[1]
PAGE = (ROOT / "viewer" / "world3d.html").read_text()
SPEC = generate(seed=8, width=128, height=96, founders=4, bands=1, chunked=True, dormant=True)


@pytest.fixture
def served(tmp_path):
    w = World(json.loads(json.dumps(SPEC)), 1)
    sim = LiveSim(w, build_minds(w, "rule"), "rule", LLMOptions(), tmp_path, tick_seconds=0, checkpoint_every=0)
    for _ in range(25):
        sim.step_once()
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(sim, None))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_port}", sim
    httpd.shutdown()
    sim.stop(save=False)


def get(url):
    return json.loads(urllib.request.urlopen(url, timeout=5).read())


def test_chunks_say_which_sleep_and_which_hold_tiles(served):
    url, sim = served
    c = get(url + "/chunks")
    assert (c["size"], c["cols"], c["rows"], c["dormant"]) == (32, 4, 3, True)
    asleep = {tuple(a) for a in c["asleep"]}
    assert asleep == set(dormancy.asleep(sim.world)) and asleep
    assert not asleep & {tuple(b) for b in c["built"]}               # sleeping chunks hold no tiles (W5)


def test_a_chunk_is_read_without_waking_or_building_it(served):
    url, sim = served
    w = sim.world
    cx, cy = dormancy.asleep(w)[0]
    built = set(w.tiles.chunks)
    pos = next(p for p in w.tiles.positions((cx, cy)) if w.terrain_at(p).resources.get("wood", 0) > 1)
    w.tiles[pos].resources["wood"] = 1                               # a change, packed when it sleeps again
    w.tiles.sleep([(cx, cy)])
    built = set(w.tiles.chunks)
    ch = get(url + f"/chunk?cx={cx}&cy={cy}")
    assert ch["asleep"] and (ch["x0"], ch["y0"]) == (cx * 32, cy * 32)
    assert len(ch["map"]) == 32 and len(ch["map"][0]) == 32 and len(ch["tiles"]) == 32 * 32
    assert ch["map"][0] == w.spec["map"][cy * 32][cx * 32:cx * 32 + 32]
    assert ch["tiles"][f"{pos[0]},{pos[1]}"]["r"]["wood"] == 1
    assert set(w.tiles.chunks) == built                              # nothing was built to answer


def test_bad_chunk_requests(served):
    url, _ = served
    for q, code in (("/chunk?cx=9&cy=0", 404), ("/chunk?cx=-1&cy=0", 404), ("/chunk?cx=a&cy=0", 400), ("/chunk", 400)):
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(url + q, timeout=5)
        assert e.value.code == code, q


def test_the_viewer_draws_in_chunks_and_disposes_them():
    for name in ("function initChunks(", "function coarseLand(", "function fineLand(", "function updateChunks(",
                 "function refreshChunkDecor(", "function disposeGroup(", "BUILDS_PER_FRAME"):
        assert name in PAGE, name
    assert "decor.clear()" not in PAGE                               # the old redraw leaked instance buffers
    assert "landNormal(" in PAGE                                     # normals that agree across chunk edges


def test_the_viewer_has_a_minimap_that_goes_places():
    assert 'id="minimap"' in PAGE and "function drawMinimap(" in PAGE and "function goTo(" in PAGE
    assert 'fetch("/chunks")' in PAGE                                # live worlds dim sleeping chunks
    assert "try { return localStorage.getItem" in PAGE               # storage may be unavailable
