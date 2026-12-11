"""N1: the Gazette, a daily paper of the run (/gazette, /paper)."""
import json
import pickle
import threading
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from civsim.sim.gazette import Gazette
from civsim.sim.live import LiveSim
from civsim.sim.runner import LLMOptions, build_minds
from civsim.sim.server import make_handler
from civsim.world.world import World

ROOT = Path(__file__).resolve().parents[1]


def base():
    return World.from_file(ROOT / "civsim" / "world" / "base.json", seed=1)


def end_of_day(w):
    w.turn = (w.turn // w.day_length + 1) * w.day_length - 1


def test_an_edition_has_sections_a_lead_and_counts_small_buildings():
    w = base()
    g = Gazette()
    a, b = sorted(w.living_ids())[:2]
    w.turn = 0
    assert g.add(w, [{"kind": "born", "actor": a, "data": {"name": "Pip", "parents": [a, b], "pos": [1, 1]}},
                     {"kind": "built", "actor": a, "data": {"type": "hut", "pos": [2, 2]}},
                     {"kind": "built", "actor": b, "data": {"type": "hut", "pos": [2, 3]}}]) is None
    end_of_day(w)
    ed = g.add(w, [{"kind": "monument_finished", "actor": a, "data": {"blueprint": "stone_circle", "pos": [3, 4],
                                                                       "dedication": "the first ones"}},
                   {"kind": "landmark_seen", "actor": b, "data": {"landmark": "L1", "kind": "waterfall", "about": "tall"}},
                   {"kind": "landmark_seen", "actor": a, "data": {"landmark": "L1", "kind": "waterfall"}}])
    assert ed is not None and ed["day"] == 1 and ed["born"] == 1
    assert ed["lead"]["text"].startswith("A stone circle was finished") and ed["lead"]["pos"] == [3, 4]
    births = ed["sections"]["Births and deaths"]
    assert "Pip was born to" in births[0]["text"]
    assert any(i["text"] == "Also built: 2 huts." for i in ed["sections"]["Building"])
    assert len(ed["sections"]["Exploration"]) == 1             # a landmark is news the first time only
    assert list(ed["sections"]) == [s for s in ("Births and deaths", "Building", "Exploration") if s in ed["sections"]]
    assert g.edition()["day"] == 1 and g.edition(1) is ed and g.edition(9) is None
    assert g.index()[0]["headline"].startswith("A stone circle")
    pickle.loads(pickle.dumps(g))                              # it rides in checkpoints


def test_a_quiet_day_has_no_lead_and_old_days_roll_off(tmp_path):
    w = base()
    g = Gazette(tmp_path / "gazette.jsonl")
    g.DAYS = 3
    for day in range(5):
        w.turn = day * w.day_length + w.day_length - 1
        ed = g.add(w, [])
        assert ed["lead"] is None and ed["sections"] == {}
    assert [e["day"] for e in g.editions] == [3, 4, 5]
    assert len((tmp_path / "gazette.jsonl").read_text().splitlines()) == 5


def test_a_model_writes_the_lead_story():
    w = base()
    g = Gazette()
    pid = sorted(w.living_ids())[0]
    end_of_day(w)
    ed = g.add(w, [{"kind": "landfall", "actor": pid, "data": {"pos": [1, 2], "band": 0, "turns_at_sea": 40}}])

    class Client:
        def complete_json(self, system, prompt, schema, max_tokens=0):
            assert "landfall" in prompt and "invent nothing" in system
            return {"headline": "Land Ho!", "text": "After forty turns at sea, a sailor came ashore."}
    g.write_up(ed, Client())
    assert ed["story"]["headline"] == "Land Ho!" and g.index()[-1]["headline"] == "Land Ho!"


def test_a_paper_is_rebuilt_from_a_run_log(tmp_path):
    w = base()
    pid = sorted(w.living_ids())[0]
    log = tmp_path / "run.jsonl"
    L = w.day_length
    recs = [{"turn": t, "events": []} for t in range(3 * L)]
    recs[L + 2]["events"] = [{"kind": "summit", "actor": pid, "data": {"landmark": "p", "metres": 900, "pos": [0, 0]}}]
    log.write_text("\n".join(json.dumps(r) for r in recs) + "\n")
    w.turn = 500
    g = Gazette.from_log(w, log)
    assert [e["day"] for e in g.editions] == [1, 2, 3] and w.turn == 500
    assert "900 m up" in g.edition(2)["lead"]["text"]


def test_gazette_and_paper_over_http(tmp_path):
    w = base()
    sim = LiveSim(w, build_minds(w, "rule"), "rule", LLMOptions(), tmp_path, tick_seconds=0, checkpoint_every=0)
    for _ in range(w.day_length + 1):
        sim.step_once()
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(sim, None))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{httpd.server_port}"
    try:
        r = json.load(urllib.request.urlopen(url + "/gazette", timeout=5))
        assert r["edition"]["day"] == 1 and r["index"][0]["day"] == 1
        assert json.load(urllib.request.urlopen(url + "/gazette?day=99", timeout=5))["edition"] is None
        page = urllib.request.urlopen(url + "/paper", timeout=5).read().decode()
        assert "Gazette" in page and 'fetch("/gazette"' in page and "BroadcastChannel" in page
        assert 'href="/3d" id="back"' in page and "Escape" in page            # a way back to the world
    finally:
        httpd.shutdown()
        sim.stop(save=False)
    assert (tmp_path / "gazette.jsonl").exists()


def test_the_3d_viewer_links_to_the_paper():
    from civsim.sim.replay import VIEWER_3D
    page = VIEWER_3D.read_text()
    assert 'id="paperBtn"' in page and 'BroadcastChannel("civsim-paper")' in page and 'q.get("at")' in page
