"""Screenshot tests' plumbing: the stdlib PNG reader and writer, comparing pictures, the server's store."""
import base64
import json
import struct
import threading
import urllib.request
import zlib
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from civsim.sim import shots

ROOT = Path(__file__).resolve().parents[1]


def _png(w, h, ch, pixels, filters):
    """A PNG written with the given filter type on each row (to test every unfiltering path)."""
    stride, out, prev = w * ch, b"", bytes(w * ch)
    for y in range(h):
        line, f = pixels[y * stride:(y + 1) * stride], filters[y % len(filters)]
        enc = bytearray(stride)
        for i in range(stride):
            a = line[i - ch] if i >= ch else 0
            b, c = prev[i], (prev[i - ch] if i >= ch else 0)
            if f == 0:
                pred = 0
            elif f == 1:
                pred = a
            elif f == 2:
                pred = b
            elif f == 3:
                pred = (a + b) // 2
            else:
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                pred = a if pa <= pb and pa <= pc else b if pb <= pc else c
            enc[i] = (line[i] - pred) & 255
        out += bytes([f]) + enc
        prev = line

    def chunk(k, body):
        return struct.pack(">I", len(body)) + k + body + struct.pack(">I", zlib.crc32(k + body) & 0xFFFFFFFF)
    ctype = {1: 0, 3: 2, 4: 6}[ch]
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, ctype, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(out)) + chunk(b"IEND", b""))


@pytest.mark.parametrize("ch", [3, 4])
def test_png_reader_undoes_every_filter(ch):
    w, h = 7, 10
    pixels = bytes((x * 37 + y * 11 + k * 5) % 256 for y in range(h) for x in range(w) for k in range(ch))
    data = _png(w, h, ch, pixels, [0, 1, 2, 3, 4])
    assert shots.png_read(data) == (w, h, ch, bytearray(pixels))


def test_written_pngs_read_back_and_compare():
    w, h = 20, 10
    a = bytes([100, 150, 200] * (w * h))
    b = bytearray(a)
    b[0:3 * 5] = bytes([250, 0, 0] * 5)                              # 5 pixels moved a lot
    b[3 * 50] = 110                                                 # 1 pixel moved a little
    pa, pb = shots.png_write(w, h, a), shots.png_write(w, h, bytes(b))
    assert shots.png_read(pa)[3] == bytearray(a)
    same = shots.compare(pa, pa)
    assert same["changed"] == 0 and same["mean"] == 0
    c = shots.compare(pa, pb)
    assert c["changed"] == 5 / (w * h) and shots.png_read(c["diff"])[3][0:3] == bytearray(b"\xff\x20\x20")
    assert shots.compare(pa, shots.png_write(1, 1, b"\0\0\0"))["changed"] == 1.0


def test_check_writes_diffs_and_flags_moved_shots(tmp_path):
    base, run = tmp_path / "baseline", tmp_path / "run"
    base.mkdir(), run.mkdir()
    img = shots.png_write(4, 4, bytes([9] * 48))
    (base / "a.png").write_bytes(img)
    (base / "b.png").write_bytes(img)
    (run / "a.png").write_bytes(img)
    (run / "b.png").write_bytes(shots.png_write(4, 4, bytes([200] * 48)))
    (run / "c.png").write_bytes(img)
    rows, bad = shots.check(run, base)
    assert bad == 1 and {r["name"]: r["status"] for r in rows} == {"a": "same", "b": "CHANGED", "c": "new"}
    assert (run / "b.diff.png").exists()
    assert "changed in red" in shots.report_html(run, rows, base).read_text()


def test_the_server_keeps_shots_by_run(tmp_path):
    from civsim.sim.live import LiveSim
    from civsim.sim.runner import LLMOptions, build_minds
    from civsim.sim.server import make_handler
    from civsim.world.world import World
    w = World.from_file(ROOT / "civsim" / "world" / "base.json", seed=1)
    sim = LiveSim(w, build_minds(w, "rule"), "rule", LLMOptions(), tmp_path, tick_seconds=0, checkpoint_every=0)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(sim, None))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{httpd.server_port}"
    png = shots.png_write(2, 2, bytes(12))
    post = lambda body: urllib.request.urlopen(urllib.request.Request(   # noqa: E731
        url + "/shot", data=json.dumps(body).encode(), headers={"Content-Type": "application/json"}), timeout=5)
    try:
        post({"run": "r1", "name": "town", "png": "data:image/png;base64," + base64.b64encode(png).decode()})
        assert json.load(urllib.request.urlopen(url + "/shots?run=r1", timeout=5)) == {"names": ["town"], "done": False, "renderer": None}
        post({"run": "r1", "done": True, "renderer": "WebGPU"})
        assert json.load(urllib.request.urlopen(url + "/shots?run=r1", timeout=5))["done"]
        assert urllib.request.urlopen(url + "/shot?run=r1&name=town", timeout=5).read() == png
        with pytest.raises(urllib.error.HTTPError):
            post({"run": "r1", "name": "x", "png": "not a picture"})
    finally:
        httpd.shutdown()
        sim.stop(save=False)


def test_the_viewer_stages_shots_on_a_frozen_clock():
    from civsim.sim.replay import VIEWER_3D
    page = VIEWER_3D.read_text()
    assert "async function runShots" in page and "performance.now = () => SHOT_CLOCK.t" in page
    assert all(f'name: "{n}"' in page for n in shots.NAMES) and 'fetch("/shot"' in page


def test_shots_refuse_the_live_run():
    with pytest.raises(SystemExit):
        shots.main(["--url", "http://127.0.0.1:8766"])
