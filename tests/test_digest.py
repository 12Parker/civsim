"""The morning digest (/digest) and the viewer's news ticker (/news): the chronicle's lines as they happen."""
import json
import threading
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from civsim.sim.chronicle import Chronicle
from civsim.sim.live import LiveSim
from civsim.sim.runner import LLMOptions, build_minds
from civsim.sim.server import digest_text, make_handler
from civsim.world.world import World

ROOT = Path(__file__).resolve().parents[1]


def test_news_keeps_each_line_with_where_and_when():
    w = World.from_file(ROOT / "civsim" / "world" / "base.json", seed=1)
    ch = Chronicle()
    pid = sorted(w.living_ids())[0]
    ch.add(w, [{"kind": "wrote", "actor": pid, "data": {"title": "A Song"}}])
    ch.add(w, [{"kind": "monument_finished", "actor": pid, "data": {"blueprint": "statue", "pos": [3, 4]}}])
    news = ch.news_after(0)
    assert [n["i"] for n in news] == [1, 2]
    assert "first book" in news[0]["text"] and news[0]["pos"] == list(w.people[pid].pos) and news[0]["who"] == pid
    assert news[1]["pos"] == [3, 4] and news[1]["kind"] == "monument_finished"
    assert ch.news_after(1) == news[1:]


def test_digest_over_http(tmp_path):
    w = World.from_file(ROOT / "civsim" / "world" / "base.json", seed=1)
    sim = LiveSim(w, build_minds(w, "rule"), "rule", LLMOptions(), tmp_path, tick_seconds=0, checkpoint_every=0)
    for _ in range(3):
        sim.step_once()
    pid = sorted(w.living_ids())[0]
    sim.chronicle.add(w, [{"kind": "wrote", "actor": pid, "data": {"title": "Night Notes"}}])
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(sim, None))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{httpd.server_port}"
    try:
        d = json.load(urllib.request.urlopen(url + "/digest?hours=1", timeout=5))
        assert d["turns"] >= 2 and d["alive"]["now"] == len(w.living_ids())
        assert any("Night Notes" in ln for ln in d["lines"]) and d["happened"].get("wrote") == 1
        text = urllib.request.urlopen(url + "/digest?hours=1&format=text", timeout=5).read().decode()
        assert "People:" in text and "Night Notes" in text
        news = json.load(urllib.request.urlopen(url + "/news?after=0", timeout=5))["news"]
        assert news and news[-1]["text"].startswith("The first book")
        assert json.load(urllib.request.urlopen(url + f"/news?after={news[-1]['i']}", timeout=5))["news"] == []
    finally:
        httpd.shutdown()
        sim.stop(save=False)
    assert "What happened" in digest_text({**d, "lines": ["x"]})


def test_the_viewer_has_a_ticker_and_a_director():
    from civsim.sim.replay import VIEWER_3D
    page = VIEWER_3D.read_text()
    assert 'id="ticker"' in page and "fetch(`/news?after=${NEWS.after}`)" in page and "function newsFromFrame" in page
    assert 'id="directorBtn"' in page and "function directorPick" in page and "controls.autoRotate = on" in page
