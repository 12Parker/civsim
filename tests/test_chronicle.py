"""L8 of docs/longrun-plan.md: a chronicle of the world, a week at a time."""
import json
import threading
import urllib.request
from http.server import ThreadingHTTPServer

from civsim.sim.chronicle import WEEK_DAYS, Chronicle
from civsim.sim.live import LiveSim
from civsim.sim.runner import LLMOptions, build_minds
from civsim.sim.server import make_handler
from civsim.world.world import World
from tests.conftest import HEX


def test_firsts_and_events_become_lines_and_a_week_makes_an_entry(tmp_path):
    w = World.from_file(HEX, seed=3)
    pid = sorted(w.people)[0]
    c = Chronicle(tmp_path / "c.jsonl")
    evs = [{"kind": "wrote", "actor": pid, "data": {"title": "On fire"}},
           {"kind": "wrote", "actor": pid, "data": {"title": "Again"}},          # only the first book is news
           {"kind": "settlement_founded", "actor": pid, "data": {"name": "Ash"}}]
    w.turn = 5
    assert c.add(w, evs) is None
    w.turn = w.day_length * WEEK_DAYS - 1
    entry = c.add(w, [])
    assert entry["week"] == 1 and len(entry["lines"]) == 2 and '"On fire"' in entry["lines"][0]
    assert json.loads((tmp_path / "c.jsonl").read_text().splitlines()[0])["week"] == 1

    class Model:
        def complete_json(self, system, user, schema=None, max_tokens=0):
            assert "Ash" in user
            return {"text": "In the first week a book was written and Ash was founded."}
    c.write_up(entry, Model())
    assert entry["text"].startswith("In the first week")


def test_the_live_server_keeps_a_chronicle(tmp_path):
    w = World.from_file(HEX, seed=3)
    sim = LiveSim(w, build_minds(w, "rule"), "rule", LLMOptions(), tmp_path, tick_seconds=0, checkpoint_every=0)
    for _ in range(w.day_length * WEEK_DAYS):
        sim.step_once()
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(sim, None))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        got = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{httpd.server_address[1]}/chronicle").read())
        assert got["entries"] and got["entries"][0]["week"] == 1
    finally:
        httpd.shutdown(); sim.stop()


def test_great_works_falling_to_ruin_are_news(tmp_path):
    w = World.from_file(HEX, seed=3)
    c = Chronicle()
    big = next(n for n, r in w.recipes.items() if r.kind == "building" and sum(r.cost.values()) > 15) \
        if any(r.kind == "building" and sum(r.cost.values()) > 15 for r in w.recipes.values()) else None
    small = next(n for n, r in w.recipes.items() if r.kind == "building" and sum(r.cost.values()) <= 15)
    assert c.describe(w, {"kind": "fell_to_ruin", "actor": None, "data": {"type": small}}) is None
    if big:
        assert "fell to ruin" in c.describe(w, {"kind": "fell_to_ruin", "actor": None, "data": {"type": big}})


def test_four_weeks_make_an_era():
    from civsim.sim.chronicle import ERA_WEEKS
    w = World.from_file(HEX, seed=3)
    pid = sorted(w.people)[0]
    c = Chronicle()
    for k in range(ERA_WEEKS):
        evs = [{"kind": "settlement_founded", "actor": pid, "data": {"name": f"Town{k}"}}]
        w.turn = w.day_length * WEEK_DAYS * k + 3
        c.add(w, evs)
        w.turn = w.day_length * WEEK_DAYS * (k + 1) - 1
        c.add(w, [])
    assert len(c.entries) == ERA_WEEKS and len(c.eras) == 1
    era = c.eras[0]
    assert era["weeks"] == [1, ERA_WEEKS] and sum("Town" in ln for ln in era["lines"]) == ERA_WEEKS
