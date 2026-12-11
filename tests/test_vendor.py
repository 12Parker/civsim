"""H0: three.js is vendored and pinned; the 3D viewer uses the WebGPU renderer with a WebGL2 fallback."""
import base64
import gzip
import json
import re
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from civsim.sim import vendor
from civsim.sim.live import LiveSim
from civsim.sim.replay import VIEWER_3D, write_html
from civsim.sim.runner import LLMOptions, build_minds
from civsim.sim.server import make_handler
from civsim.world.world import World

ROOT = Path(__file__).resolve().parents[1]
PAGE = VIEWER_3D.read_text()
IMPORT = re.compile(r"""\b(?:from|import)\s*(['"])([^'"]+)\1""")


def test_the_vendored_files_are_the_pinned_release():
    core = (vendor.DIR / "build" / "three.core.js").read_text()
    assert f"const REVISION = '{vendor.VERSION.split('.')[1]}'" in core
    assert (vendor.DIR / "LICENSE").read_text().startswith("The MIT License")
    for path in vendor.FILES:
        assert (vendor.DIR / path).exists(), path


def test_embedded_files_import_only_names_the_map_knows():
    files = vendor.embedded()
    assert set(files) == set(vendor.FILES.values())
    for name, b64 in files.items():
        text = gzip.decompress(base64.b64decode(b64)).decode()
        for _, spec in IMPORT.findall(text[:200_000]):              # the imports are at the top of each file
            if spec.startswith(("http", "srgb")):                     # doc comments in GLTFLoader
                continue
            assert not spec.startswith("."), (name, spec)
            assert spec in files or spec in vendor.ALIASES, (name, spec)


def test_a_replay_page_is_self_contained(tmp_path):
    page = write_html({"meta": {}, "frames": []}, tmp_path / "x.html", VIEWER_3D).read_text()
    assert "cdn.jsdelivr" not in page and "unpkg" not in page and vendor.PLACEHOLDER not in page
    blob = re.search(r"const THREE_FILES = (\{.*?\});\n", page).group(1)
    assert set(json.loads(blob)) == set(vendor.FILES.values())


def test_the_live_server_serves_the_vendored_files(tmp_path):
    w = World.from_file(ROOT / "civsim" / "world" / "base.json", seed=1)
    sim = LiveSim(w, build_minds(w, "rule"), "rule", LLMOptions(), tmp_path, tick_seconds=0, checkpoint_every=0)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(sim, None))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{httpd.server_port}"
    try:
        r = urllib.request.urlopen(url + "/vendor/three/build/three.webgpu.js", timeout=5)
        assert r.headers["Content-Type"] == "text/javascript" and b"WebGPURenderer" in r.read()
        for bad in ("/vendor/three/build/three.module.js", "/vendor/three/../../civsim/sim/vendor.py"):
            with pytest.raises(urllib.error.HTTPError) as e:
                urllib.request.urlopen(url + bad, timeout=5)
            assert e.value.code == 404
    finally:
        httpd.shutdown()
        sim.stop(save=False)


def test_the_viewer_uses_webgpu_with_a_fallback_presets_and_a_counter():
    assert "new THREE.WebGPURenderer(" in PAGE and "forceWebGL" in PAGE and "THREE.WebGLRenderer" not in PAGE
    assert "renderer.setAnimationLoop(SHOTS ? null : loop)" in PAGE                 # the renderer's frame drives skinning
    for q in ("low:", "medium:", "high:"):
        assert q in PAGE
    assert 'id="perf"' in PAGE and 'id="quality"' in PAGE


def test_the_viewer_releases_what_it_drops():
    # the WebGPU renderer holds every object it has drawn until the object is disposed
    assert "function release(" in PAGE and "function takeInstanced(" in PAGE
    for leak in ("buildingLayer.clear()", "partLayer.clear()", "animalLayer.remove(", "peopleLayer : animalLayer).remove("):
        assert leak not in PAGE, leak


def test_walk_view_has_a_hero_bubble():
    """H1: in walk and ride-along views, detailed ground, sky light, cascaded shadows, AO and mist near the camera."""
    for name in ("function heroWanted(", "function buildHeroTile(", "function heroMaterial(", "function enterHero(",
                 "function leaveHero(", "function drawFrame(", "new SkyMesh()", "new CSMShadowNode(", "ao(",
                 "new THREE.RenderPipeline(", "scene.fogNode = HERO.fog", "PMREMGenerator"):
        assert name in PAGE, name
    assert 'CAM.view === "walk" || CAM.view === "ride"' in PAGE              # map views keep the old look
    assert 'HERO_PARAM === "0"' in PAGE and 'HERO_PARAM === "1"' in PAGE      # ?hero= forces it either way
    assert "HERO.sky.visible = !overcast" in PAGE                             # rain keeps the grey sky
    for q in ("hero: 28", "hero: 36", "hero: 60"):                            # bubble radius by quality (perf: smaller)
        assert q in PAGE, q


def test_the_bubble_addons_are_vendored_and_mapped():
    for path in ("examples/jsm/objects/SkyMesh.js", "examples/jsm/csm/CSMShadowNode.js",
                 "examples/jsm/csm/CSMFrustum.js", "examples/jsm/tsl/display/GTAONode.js"):
        assert path in vendor.FILES and (vendor.DIR / path).exists(), path
    assert '"three/webgpu": "/vendor/three/build/three.webgpu.js"' in PAGE    # served: the same file as "three"
    assert 'imports["three/webgpu"] = imports["three"]' in PAGE               # embedded: the same blob


def test_live_only_libraries_are_served_but_never_embedded():
    """Q1/Q4/Q7: the three.js Inspector, Rapier and Tweakpane load on demand from the live server only."""
    served = vendor.served()
    for path in ("/vendor/rapier/rapier.mjs", "/vendor/tweakpane/tweakpane.min.js",
                 "/vendor/three/examples/jsm/inspector/Inspector.js"):
        assert path in served and len(served[path]) > 1000
    embedded = vendor.embedded()
    assert not any("inspector" in k or "rapier" in k or "tweakpane" in k for k in embedded)
    assert (vendor.VENDOR / "rapier" / "LICENSE").exists() and (vendor.VENDOR / "tweakpane" / "LICENSE").exists()
    insp = vendor.DIR / "examples/jsm/inspector"
    for f in insp.rglob("*.js"):                      # its imports resolve to vendored files or import-map names
        for m in re.finditer(r"""from\s*['"]([^'"]+)['"]""", f.read_text()):
            spec = m.group(1)
            if spec.startswith("."):
                assert (f.parent / spec).resolve().exists(), (f, spec)
            elif spec.startswith("three/addons/inspector/"):
                assert (vendor.DIR / "examples/jsm" / spec[len("three/addons/"):]).exists(), (f, spec)
            else:
                assert spec in ("three", "three/webgpu", "three/tsl"), (f, spec)


def test_the_tuning_panel_is_wired():
    page = (Path(vendor.__file__).resolve().parents[2] / "viewer" / "world3d.html").read_text()
    assert "trackTimestamp: (INSPECT || LIVE)" in page and "resolveTimestampsAsync" in page
    assert '"/vendor/tweakpane/tweakpane.min.js"' in page and "three/addons/inspector/Inspector.js" in page
    assert "function measureParts" in page and "TUNE.exposure" in page and "Backquote" in page


def test_walk_view_collides_through_rapier():
    page = (Path(vendor.__file__).resolve().parents[2] / "viewer" / "world3d.html").read_text()
    assert 'import("/vendor/rapier/rapier.mjs")' in page and "createCharacterController" in page
    assert "walkCollide(before)" in page and "group.userData.solid = solid" in page
    assert "if (k !== 4) box(" in page                   # the castle's gate side stays open, as drawn
