"""H1 textures: CC0 Poly Haven ground textures and sky light, served live and embedded in replays on request."""
import json
import re
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from civsim.sim import textures
from civsim.sim.live import LiveSim
from civsim.sim.replay import VIEWER_3D, write_html
from civsim.sim.runner import LLMOptions, build_minds
from civsim.sim.server import make_handler
from civsim.world.world import World

ROOT = Path(__file__).resolve().parents[1]
PAGE = VIEWER_3D.read_text()


def test_the_files_and_their_sources_are_there():
    assert textures.available()
    sources = (textures.DIR / "SOURCES.md").read_text()
    assert "CC0" in sources
    for layer in textures.LAYERS:
        assert f"https://polyhaven.com/a/{layer}" in sources, layer
    assert (textures.DIR / "sky_partly_cloudy_1k.hdr").read_bytes()[:10] == b"#?RADIANCE"
    for f in textures.FILES:
        if f.endswith(".jpg"):
            assert (textures.DIR / f).read_bytes()[:3] == b"\xff\xd8\xff", f        # JPEG
    total = sum((textures.DIR / f).stat().st_size for f in textures.FILES)
    assert total < 6_000_000                                                       # kept small for replays


def test_replays_embed_them_only_when_asked(tmp_path):
    plain = write_html({"meta": {}, "frames": []}, tmp_path / "a.html", VIEWER_3D).read_text()
    assert "const TEXTURES = null;" in plain
    full = write_html({"meta": {}, "frames": []}, tmp_path / "b.html", VIEWER_3D, textures=True).read_text()
    blob = json.loads(re.search(r"const TEXTURES = (\{.*?\});", full).group(1))
    assert set(blob) == set(textures.FILES)
    assert blob["leafy_grass_diff.jpg"].startswith("data:image/jpeg;base64,")
    assert len(full) - len(plain) > 5_000_000


def test_the_live_server_serves_them(tmp_path):
    w = World.from_file(ROOT / "civsim" / "world" / "base.json", seed=1)
    sim = LiveSim(w, build_minds(w, "rule"), "rule", LLMOptions(), tmp_path, tick_seconds=0, checkpoint_every=0)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(sim, None))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{httpd.server_port}"
    try:
        assert 'const TEXTURES = "FETCH"' in urllib.request.urlopen(url + "/3d", timeout=5).read().decode()
        r = urllib.request.urlopen(url + "/assets/textures/snow_02_nor.jpg", timeout=5)
        assert r.headers["Content-Type"] == "image/jpeg" and r.read()[:3] == b"\xff\xd8\xff"
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(url + "/assets/textures/SOURCES.md", timeout=5)
        assert e.value.code == 404
    finally:
        httpd.shutdown()
        sim.stop(save=False)


def test_the_walk_view_uses_them_and_falls_back():
    assert "function heroTexturedMaterial(" in PAGE and "function loadHeroTextures(" in PAGE
    assert "new THREE.DataArrayTexture(" in PAGE            # two texture arrays: WebGPU allows 16 textures a shader
    assert "new HDRLoader()" in PAGE and "environmentRotation" in PAGE     # photographed sky, turned to our sun
    assert "keeping the procedural ground" in PAGE          # no textures: procedural ground, as before
    assert all(f'"{l}"' in PAGE for l in textures.LAYERS)   # the page and the module agree on the layers
