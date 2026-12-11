"""Persistent, clock-driven worlds: checkpoints, background thinking, the live loop and its server."""
import gzip
import json
import threading
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from civsim.mind.backends.planner_bot import PlannerBackend
from civsim.mind.mind import Mind
from civsim.protocol.actions import Action
from civsim.sim import checkpoint as C
from civsim.sim.live import LOG_NAME, LiveSim
from civsim.sim.runner import LLMOptions, build_minds, run
from civsim.sim.server import make_handler
from civsim.world.world import World

ROOT = Path(__file__).resolve().parents[1]
from tests.conftest import EVO, HEX  # noqa: E402


# ---------------------------------------------------------------- checkpoints

@pytest.mark.parametrize("world_file,turns", [(HEX, 120), (EVO, 300)])
def test_resumed_run_matches_an_uninterrupted_one(tmp_path, world_file, turns):
    a = World.from_file(world_file, seed=5)
    run(a, build_minds(a, "rule"), turns)
    b = World.from_file(world_file, seed=5)
    mb = build_minds(b, "rule")
    run(b, mb, turns // 2)
    path = C.save(C.checkpoint_path(tmp_path, b.turn), b, mb, "rule", LLMOptions())
    b2, mb2, backend, _, _ = C.load(path)
    run(b2, mb2, turns - turns // 2)
    assert backend == "rule" and b2.state_hash() == a.state_hash()


def test_checkpoints_store_client_references_not_clients(tmp_path):
    w = World.from_file(HEX, seed=1)
    minds = build_minds(w, {"ada": "planner", "bram": "decisions"}, LLMOptions(fake=True))
    run(w, minds, 5)
    path = C.save(tmp_path / "x.ckpt", w, minds, {"ada": "planner", "bram": "decisions"}, LLMOptions(fake=True))
    raw = gzip.open(path).read()
    assert b"FakePlanClient" not in raw and b"FakeDecisionsClient" not in raw
    _, m2, *_ = C.load(path)
    assert type(m2["ada"].backend.client).__name__ == "FakePlanClient"
    assert type(m2["bram"].backend.client).__name__ == "FakeDecisionsClient"


def test_prune_keeps_recent_and_a_long_term_trail(tmp_path):
    for turn in (0, 5_000, 10_000, 20_000, 20_100, 20_200, 20_300):
        C.checkpoint_path(tmp_path, turn).write_bytes(b"")
    C.prune(tmp_path, keep=2)
    left = sorted(int(p.stem[5:]) for p in tmp_path.glob("*.ckpt"))
    assert left == [0, 10_000, 20_000, 20_200, 20_300]
    assert C.latest(tmp_path).name == "turn-000020300.ckpt"


# ---------------------------------------------------------------- thinking in the background

class SlowClient:
    def __init__(self):
        from civsim.mind.llm.client import Usage
        self.usage = Usage(price_per_m=0.0)
        self.gate = threading.Event()
        self.calls = 0

    def complete_json(self, system, user, schema=None, max_tokens=400):
        self.calls += 1
        self.gate.wait(10)
        return {"thought": "ok", "plan": "rest a while", "steps": [{"do": "rest", "until": 10}], "feeling": 3}


def test_people_keep_acting_while_the_model_thinks():
    w = World.from_file(HEX, seed=1)
    client = SlowClient()
    be = PlannerBackend(seed=1, client=client)
    pool = ThreadPoolExecutor(max_workers=1)
    be.go_async(pool)
    mind = Mind(person_id="ada", backend=be, traits=w.people["ada"].traits)
    w.people["ada"].energy = 5

    def turn():
        a = mind.decide(w.observe("ada"))
        for pid in w.living_ids():
            w.submit(pid, a if pid == "ada" else Action("wait"))
        w.resolve_turn()
        return a

    for _ in range(3):
        turn()                                   # the model is stuck: habit keeps her going
    assert client.calls == 1 and be.stats["habit_turns"] == 3 and be.plan is None
    client.gate.set()
    pool.shutdown(wait=True)
    a = turn()
    assert be.plan is not None and be.plan.text == "rest a while" and a.type == "rest"


def test_urgent_hunger_overrides_the_old_plan_while_thinking():
    w = World.from_file(HEX, seed=1)
    client = SlowClient()
    be = PlannerBackend(seed=1, client=client)
    pool = ThreadPoolExecutor(max_workers=1)
    be.go_async(pool)
    mind = Mind(person_id="ada", backend=be, traits=w.people["ada"].traits)
    from civsim.mind.backends.planner_bot import Plan
    be.plan = Plan(text="wander", thought="", steps=[{"do": "explore", "turns": 20}], made_turn=0, reason="")
    ada = w.people["ada"]
    ada.satiety, ada.inventory = 3, {"berries": 2}
    a = mind.decide(w.observe("ada"))
    assert a.type == "eat" and "habit" in a.reason       # not the old plan's exploring
    assert client.calls == 1                              # and a new plan has been asked for
    client.gate.set()
    pool.shutdown(wait=True)


def test_in_flight_requests_are_reasked_after_a_checkpoint(tmp_path):
    w = World.from_file(HEX, seed=1)
    minds = build_minds(w, "planner", LLMOptions(fake=True))
    be = minds["ada"].backend
    client = SlowClient()
    pool = ThreadPoolExecutor(max_workers=1)
    be.client = client
    be.go_async(pool)
    minds["ada"].decide(w.observe("ada"))
    assert be._future is not None
    be.client = minds["bram"].backend.client          # so the checkpoint can reference it
    path = C.save(tmp_path / "y.ckpt", w, minds, "planner", LLMOptions(fake=True))
    client.gate.set()
    pool.shutdown(wait=True)
    _, m2, *_ = C.load(path)
    b2 = m2["ada"].backend
    assert b2._future is None and b2.pool is None and b2.pending_reason


# ---------------------------------------------------------------- the live loop

def test_live_sim_streams_frames_and_saves(tmp_path):
    w = World.from_file(HEX, seed=2)
    sim = LiveSim(w, build_minds(w, "rule"), "rule", LLMOptions(), tmp_path, tick_seconds=0,
                  checkpoint_every=10, buffer=8)
    q = sim.subscribe()
    for _ in range(25):
        sim.step_once()
    msgs = [json.loads(q.get_nowait()) for _ in range(q.qsize())]
    assert len(msgs) == 25 and msgs[-1]["turns"] == 25 and msgs[-1]["frame"]["turn"] == 24
    init = sim.init_payload()
    assert len(init["frames"]) == 8 and init["meta"]["live"] and init["status"]["turn"] == 25
    assert C.latest(tmp_path).name == "turn-000000020.ckpt"
    status = sim.control({"paused": True, "tick_seconds": 0.5})
    assert status["paused"] and status["tick_seconds"] == 0.5
    sim.stop()


def test_resume_drops_log_lines_written_after_the_checkpoint(tmp_path):
    w = World.from_file(HEX, seed=3)
    sim = LiveSim(w, build_minds(w, "rule"), "rule", LLMOptions(), tmp_path, tick_seconds=0, checkpoint_every=10)
    for _ in range(27):                                # crash after turn 27: last checkpoint is turn 20
        sim.step_once()
    sim.log.close()
    world, minds, backend, llm, extra = C.load(C.latest(tmp_path))
    sim2 = LiveSim(world, minds, backend, llm, tmp_path, tick_seconds=0, checkpoint_every=10,
                   resumed_offset=extra["log_offset"])
    for _ in range(10):
        sim2.step_once()
    sim2.stop()
    turns = [json.loads(l)["turn"] for l in (tmp_path / LOG_NAME).read_text().splitlines() if '"type":"turn"' in l]
    assert turns == list(range(30))         # 0-19 before the checkpoint, 20-29 after resuming


def test_live_clock_runs_and_pauses(tmp_path):
    w = World.from_file(HEX, seed=4)
    sim = LiveSim(w, build_minds(w, "rule"), "rule", LLMOptions(), tmp_path, tick_seconds=0.01, checkpoint_every=0)
    done = threading.Event()
    q = sim.subscribe()
    sim.start()
    for _ in range(5):
        q.get(timeout=5)
    sim.control({"paused": True})
    done.wait(0.1)
    t = w.turn
    done.wait(0.2)
    assert w.turn == t
    sim.stop()


# ---------------------------------------------------------------- the server

@pytest.fixture
def served(tmp_path):
    started = []

    def start(token=None):
        w = World.from_file(HEX, seed=1)
        sim = LiveSim(w, build_minds(w, "rule"), "rule", LLMOptions(), tmp_path, tick_seconds=0, checkpoint_every=0)
        for _ in range(3):
            sim.step_once()
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(sim, token))
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        started.append((httpd, sim))
        return f"http://127.0.0.1:{httpd.server_port}", sim
    yield start
    for httpd, sim in started:
        httpd.shutdown()
        sim.stop(save=False)


def _post(url, body, token=None):
    req = urllib.request.Request(url + "/control", json.dumps(body).encode(),
                                 {"Content-Type": "application/json", **({"X-Token": token} if token else {})})
    return json.loads(urllib.request.urlopen(req, timeout=5).read())


def test_server_serves_viewer_init_status_and_control(served):
    url, sim = served()
    page = urllib.request.urlopen(url + "/", timeout=5).read().decode()
    assert 'const EMBEDDED = "LIVE"' in page
    page3d = urllib.request.urlopen(url + "/3d", timeout=5).read().decode()
    assert 'const EMBEDDED = "LIVE"' in page3d and 'const THREE_FILES = "SERVE"' in page3d     # H0: vendored
    assert "tree_single_A" in page3d and "/*__ASSETS__*/" not in page3d       # M16 model bundle
    assert 'const CHARACTERS = "FETCH"' in page3d                              # M21 people, fetched
    kit = json.loads(urllib.request.urlopen(url + "/assets/characters/kit.json", timeout=5).read())
    glb = urllib.request.urlopen(url + "/assets/characters/" + kit["files"][0], timeout=5).read()
    assert glb[:4] == b"glTF"
    for bad in ("/assets/characters/../kit.json", "/assets/characters/nope.glb", "/assets/nature.json"):
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(url + bad, timeout=5)
        assert e.value.code == 404
    init = json.loads(urllib.request.urlopen(url + "/init", timeout=5).read())
    assert len(init["frames"]) == 3 and init["meta"]["turns"] == 3
    assert json.loads(urllib.request.urlopen(url + "/status", timeout=5).read())["turn"] == 3
    assert _post(url, {"paused": True})["paused"] is True
    with pytest.raises(urllib.error.HTTPError) as e:
        _post(url, ["not", "an", "object"])
    assert e.value.code == 400


def test_server_control_needs_the_token_when_set(served):
    url, sim = served(token="s3cret")
    with pytest.raises(urllib.error.HTTPError) as e:
        _post(url, {"paused": True})
    assert e.value.code == 403
    assert _post(url, {"paused": True}, token="s3cret")["paused"] is True


# ---------------------------------------------------------------- history and services

def test_history_coarsens_but_keeps_totals():
    from civsim.sim import live
    h = live.History()
    w = World.from_file(HEX, seed=1)
    minds = build_minds(w, "rule")
    old = live.HISTORY_POINTS
    live.HISTORY_POINTS = 50
    try:
        for i in range(400):
            w.turn = i + 1
            h.add(w, [{"kind": "born"}] if i % 10 == 0 else [], minds)
    finally:
        live.HISTORY_POINTS = old
    assert len(h.points) <= 51 and h.every >= 8
    assert sum(p["born"] for p in h.points) + (h._acc["born"] if h._acc else 0) == 40
    assert h.points[-1]["turn"] <= 400


def test_history_survives_a_resume(tmp_path):
    w = World.from_file(HEX, seed=3)
    sim = LiveSim(w, build_minds(w, "rule"), "rule", LLMOptions(), tmp_path, tick_seconds=0, checkpoint_every=10)
    for _ in range(20):
        sim.step_once()
    sim.log.close()
    world, minds, backend, llm, extra = C.load(C.latest(tmp_path))
    assert extra["history"].points[-1]["turn"] == 20
    sim2 = LiveSim(world, minds, backend, llm, tmp_path, tick_seconds=0, resumed_offset=extra["log_offset"],
                   history=extra["history"])
    sim2.step_once()
    assert sim2.init_payload()["history"]["points"][-1]["turn"] == 21
    sim2.stop(save=False)


def test_service_files_run_the_server_with_auto(tmp_path):
    from civsim.sim import service
    plist = service.launchd_plist(tmp_path / "My Run", ["--backend", "planner", "--tick", "5"])
    assert "<string>--auto</string>" in plist and "<string>planner</string>" in plist and "KeepAlive" in plist
    assert "com.civsim.my-run" in plist
    unit = service.systemd_unit(tmp_path / "x", ["--tick", "5"])
    assert "--auto --tick 5" in unit and "Restart=always" in unit


def test_viewers_hear_of_newcomers_who_were_not_born(tmp_path):
    # a person who appears without a "born" event (a traveller, a god-mode arrival) is still sent to viewers
    import inspect
    from civsim.sim import live
    src = inspect.getsource(live.LiveSim)
    assert "len(self.frames.people) != getattr(self, \"sent_people\", -1)" in src


def test_big_logs_rotate_at_checkpoints_and_resume_still_lines_up(tmp_path):
    # L3: a months-long run can't keep one ever-growing run.jsonl
    import time as _t
    w = World.from_file(HEX, seed=3)
    sim = LiveSim(w, build_minds(w, "rule"), "rule", LLMOptions(), tmp_path, tick_seconds=0, checkpoint_every=10)
    sim.rotate_bytes = 1                               # rotate at every checkpoint
    for _ in range(27):                                # crash after turn 27: last checkpoint is turn 20
        sim.step_once()
    sim.log.close()
    world, minds, backend, llm, extra = C.load(C.latest(tmp_path))
    sim2 = LiveSim(world, minds, backend, llm, tmp_path, tick_seconds=0, checkpoint_every=10,
                   resumed_offset=extra["log_offset"])
    sim2.rotate_bytes = 10 ** 12
    for _ in range(10):
        sim2.step_once()
    sim2.stop()
    for _ in range(50):                                # the gzip runs in the background
        if not list(tmp_path.glob("run-*.jsonl")) and len(list(tmp_path.glob("run-*.jsonl.gz"))) >= 2:
            break
        _t.sleep(0.1)
    pieces = sorted(tmp_path.glob("run-*.jsonl.gz")) + [tmp_path / LOG_NAME]
    turns = []
    for p in pieces:
        text = gzip.open(p, "rt").read() if p.suffix == ".gz" else p.read_text()
        lines = [json.loads(l) for l in text.splitlines()]
        assert lines[0]["type"] == "header"            # every piece replays on its own
        turns += [l["turn"] for l in lines if l["type"] == "turn"]
    assert turns == list(range(30))


def test_health_reports_and_warns(tmp_path):
    # L3: /health is 200 when all is well, 503 with a reason when not
    w = World.from_file(HEX, seed=3)
    sim = LiveSim(w, build_minds(w, "rule"), "rule", LLMOptions(), tmp_path, tick_seconds=0, checkpoint_every=10)
    for _ in range(12):
        sim.step_once()
    h = sim.health()
    assert h["ok"] and h["turn"] == 12 and h["alive"] > 0 and h["turns_since_checkpoint"] == 2 and h["disk_free_gb"] > 0
    sim.peak_alive = 1000                               # as if most had died
    h = sim.health()
    assert not h["ok"] and any("population fell" in w for w in h["warnings"])
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(sim, None))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        urllib.request.urlopen(f"http://127.0.0.1:{httpd.server_address[1]}/health")
        raise AssertionError("expected 503")
    except urllib.error.HTTPError as e:
        assert e.code == 503 and "population fell" in json.loads(e.read())["warnings"][0]
    finally:
        httpd.shutdown(); sim.stop()
