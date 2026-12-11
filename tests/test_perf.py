"""Performance reports: viewers post them, the server keeps them with its own numbers (GET /perf), and a
"measure each part" run can be asked for remotely."""
import json
import threading
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from civsim.sim.live import LiveSim
from civsim.sim.perf import Perf, text
from civsim.sim.runner import LLMOptions, build_minds
from civsim.sim.server import make_handler
from civsim.world.world import World

ROOT = Path(__file__).resolve().parents[1]


def report(**kw):
    return {"client": "abc", "kind": "report", "visible": True, "fps": 40, "frame_ms": 25, "frame_p95": 40, "cpu_ms": 6,
            "gpu_ms": 20, "gpu_p95": 30, "long_frames": 2, "parts": {"actors": 1.5, "chunks": 0.4}, "quality": "medium",
            "pixel_ratio": 1.5, "view": "orbit", "renderer": "WebGPU", "screen": "1440x900@2", "drawn": {"meshes": 300},
            "junk": "dropped", **kw}


def test_reports_are_kept_and_summarised(tmp_path):
    p = Perf(tmp_path / "perf.jsonl")
    for fps in (30, 40, 50):
        assert p.add(report(fps=fps)) == {}
    p.add(report(client="xyz", visible=False))                       # a background tab doesn't count
    p.note_step(0.012)
    p.note_frame(20_000)
    s = p.summary(30)
    assert len(s["viewers"]) == 1
    v = s["viewers"][0]
    assert v["fps_median"] == 40 and v["fps_p5"] == 30 and v["gpu_ms_median"] == 20 and v["long_frames"] == 6
    assert v["cpu_parts_ms"] == {"actors": 1.5, "chunks": 0.4} and v["quality"] == "medium"
    assert s["server"]["turn_ms_median"] == 12.0 and s["server"]["frame_kb_median"] > 19
    assert "junk" not in p.reports[0]
    assert len((tmp_path / "perf.jsonl").read_text().splitlines()) == 4
    t = text(s)
    assert "fps 40" in t and "GPU 20" in t and "CPU by part: actors 1.5" in t


def test_a_measurement_is_asked_for_once_and_its_result_kept():
    p = Perf()
    p.ask_measure()
    assert p.summary()["measure_pending"]
    assert p.add(report()) == {"measure": True}
    assert p.add(report()) == {}                                      # one viewer takes it
    p.add({"client": "abc", "kind": "measure", "measure": {"all": 30.1, "shadows": 8.2}, "quality": "medium"})
    s = p.summary()
    assert s["last_measure"]["measure"]["shadows"] == 8.2 and not s["measure_pending"]
    assert "shadows 8.2" in text(s)


def test_perf_over_http(tmp_path):
    w = World.from_file(ROOT / "civsim" / "world" / "base.json", seed=1)
    sim = LiveSim(w, build_minds(w, "rule"), "rule", LLMOptions(), tmp_path, tick_seconds=0, checkpoint_every=0)
    sim.step_once()
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(sim, None))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{httpd.server_port}"
    post = lambda path, body: json.load(urllib.request.urlopen(urllib.request.Request(   # noqa: E731
        url + path, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"}), timeout=5))
    try:
        post("/control", {"measure": True})
        assert post("/perf", report()) == {"measure": True}
        s = json.load(urllib.request.urlopen(url + "/perf?minutes=5", timeout=5))
        assert s["viewers"][0]["client"] == "abc" and s["server"]["turn"] == w.turn and "peak_memory_mb" in s["server"]
        assert "turn_ms_median" in s["server"]                        # the sim timed its own turn
        t = urllib.request.urlopen(url + "/perf?format=text", timeout=5).read().decode()
        assert t.startswith("Performance over the last 30 minutes")
    finally:
        httpd.shutdown()
        sim.stop(save=False)


def test_the_viewer_reports():
    from civsim.sim.replay import VIEWER_3D
    page = VIEWER_3D.read_text()
    assert "function telemetryTick" in page and 'fetch("/perf"' in page and "trackTimestamp: (INSPECT || LIVE)" in page
    assert "r?.measure && visible" in page and "GPU.measuring" in page


def test_bench_reports_are_kept_by_run_and_compared():
    from civsim.sim import bench
    p = Perf()
    leg = {"fps": 30, "frame_ms": 20, "frame_p95": 60, "frame_p99": 90, "cpu_ms": 12, "gpu_ms": 5, "gpu_p95": 9,
           "long_frames": 4, "hitches": {"n": 4, "causes": {"draw loop": 4}}}
    p.add({"client": "b", "kind": "bench", "bench": "r1", "legs": {"overview": leg}})
    assert p.bench("r1")["legs"]["overview"]["fps"] == 30 and p.bench("nope") is None
    assert p.summary()["viewers"] == []                              # a bench isn't a viewer report
    a = {"label": "a", "commit": "x", "quality": "medium", "flags": "", "legs": {"overview": leg}}
    b = {**a, "label": "b", "legs": {"overview": {**leg, "fps": 40, "frame_p95": 30}}}
    assert "overview" in bench.table(a) and "draw loop 4" in bench.table(a)
    assert "30->40" in bench.compare(a, b) and "60->30" in bench.compare(a, b)


def test_bench_refuses_the_live_run():
    import pytest
    from civsim.sim import bench
    with pytest.raises(SystemExit):
        bench.main(["run", "--url", "http://127.0.0.1:8766"])


def test_the_viewer_has_a_benchmark_tour_and_hitch_causes():
    from civsim.sim.replay import VIEWER_3D
    page = VIEWER_3D.read_text()
    assert "async function runBench" in page and '"walk_forest"' in page and "kind: \"bench\"" in page
    assert "function noteHitch" in page and "timeMethod(renderer._nodes" in page and "function warmCompile" in page


def test_series_for_the_charts_page(tmp_path):
    p = Perf()
    for fps in (30, 40):
        p.add(report(fps=fps))
    p.add(report(client="bg", visible=False))
    for _ in range(900):
        p.note_step(0.01)
    s = p.series(60, points=100)
    assert [r["fps"] for r in s["viewers"]["abc"]] == [30, 40] and "bg" not in s["viewers"]
    assert len(s["turns"]) == 100 and s["turns"][0][1] == 10.0


def test_the_charts_page_is_served(tmp_path):
    w = World.from_file(ROOT / "civsim" / "world" / "base.json", seed=1)
    sim = LiveSim(w, build_minds(w, "rule"), "rule", LLMOptions(), tmp_path, tick_seconds=0, checkpoint_every=0)
    sim.step_once()
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(sim, None))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{httpd.server_port}"
    try:
        page = urllib.request.urlopen(url + "/perf/charts", timeout=5).read().decode()
        assert "/perf?series=1" in page and "prefers-color-scheme: dark" in page and "Table view" in page
        s = json.load(urllib.request.urlopen(url + "/perf?series=1&minutes=5", timeout=5))
        assert len(s["turns"]) == 1 and s["viewers"] == {}
    finally:
        httpd.shutdown()
        sim.stop(save=False)
