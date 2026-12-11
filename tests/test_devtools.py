"""Dev tools: invariant checks, the pickle round trip, finding where two runs part, profiling."""
import json
from pathlib import Path

import pytest

from civsim.sim import diverge
from civsim.sim.log import TurnLogger
from civsim.sim.runner import build_minds, check_round_trip, main, run
from civsim.world.invariants import InvariantError, assert_ok, check
from civsim.world.world import World
from tests.conftest import generated

ROOT = Path(__file__).resolve().parents[1]


def base(seed=3):
    return World.from_file(ROOT / "civsim" / "world" / "base.json", seed=seed)


def test_a_checked_run_is_clean_and_plays_the_same():
    a, b = base(), base()
    run(a, build_minds(a, "rule"), 120, check=1, check_save=40)
    run(b, build_minds(b, "rule"), 120)
    assert check(a) == [] and a.state_hash() == b.state_hash()     # checking never changes play


def test_a_rich_world_keeps_its_invariants():
    w = World.from_file(generated("inv", fire=True, build=True, magic=True, society=True, ages=True, geo=True,
                        width=48, height=36, founders=4), seed=2)
    run(w, build_minds(w, "rule"), 150, check=1)


def test_broken_state_is_named_with_its_turn():
    w = base()
    pid = sorted(w.people)[0]
    w.people[pid].inventory["wood"] = -2
    w.people[pid].satiety = 99
    bad = check(w)
    assert any("-2 wood" in b for b in bad) and any("satiety 99" in b for b in bad)
    with pytest.raises(InvariantError, match="turn 0"):
        assert_ok(w)


def test_the_runner_stops_at_the_first_broken_turn(monkeypatch):
    from civsim.world import world as world_mod
    orig = world_mod.World.resolve_turn

    def corrupt(self):
        ev = orig(self)
        if self.turn == 7:
            next(iter(self.people.values())).energy = -1
        return ev
    monkeypatch.setattr(world_mod.World, "resolve_turn", corrupt)
    with pytest.raises(InvariantError, match="turn 7: .*energy -1"):
        main(["--world", str(ROOT / "civsim" / "world" / "base.json"), "--turns", "20", "--check"])


def test_round_trip_catches_state_lost_in_a_save(monkeypatch):
    w = base()
    m = build_minds(w, "rule")
    run(w, m, 5)
    h = w.state_hash()
    w2, m2 = check_round_trip(w, m)
    assert w2 is not w and w2.state_hash() == h and set(m2) == set(m) and w.state_hash() == h
    orig = World.__getstate__
    monkeypatch.setattr(World, "__getstate__", lambda self: {**orig(self), "turn": 0})
    with pytest.raises(InvariantError, match="hashes differently"):
        check_round_trip(w, m)


def test_round_trip_catches_lost_state_the_hash_doesnt_see(monkeypatch):
    """Body rules aren't in the snapshot: losing them in a save only shows when the reloaded world plays on."""
    import dataclasses
    orig = World.__getstate__
    monkeypatch.setattr(World, "__getstate__",
                        lambda self: {**orig(self), "body": dataclasses.replace(self.body, hunger=False)})
    w = base()
    with pytest.raises(InvariantError, match="plays differently"):
        run(w, build_minds(w, "rule"), 40, check_save=10)


def _log(path, w, turns, **kw):
    with TurnLogger(path, **kw) as lg:
        lg.header(w, {})
        run(w, build_minds(w, "rule"), turns, lg)
        lg.footer(w)


def test_diverge_finds_the_turn_and_what_changed(tmp_path):
    _log(tmp_path / "a.jsonl", base(), 30)
    _log(tmp_path / "b.jsonl", base(), 30)
    t, text = diverge.report(tmp_path / "a.jsonl", tmp_path / "b.jsonl")
    assert t is None and "agree on all 30" in text

    b = base()
    m = build_minds(b, "rule")
    with TurnLogger(tmp_path / "c.jsonl", light_every=1, hashes=True) as lg:
        lg.header(b, {})
        run(b, m, 12, lg)
        pid = sorted(b.people)[0]
        b.people[pid].inventory["stone"] = b.people[pid].inventory.get("stone", 0) + 5   # a rule gone wrong
        run(b, m, 18, lg)
    t, text = diverge.report(tmp_path / "a.jsonl", tmp_path / "c.jsonl")
    assert t == 12 and "last agreed at turn 11" in text and f"/people/{pid}/inventory/stone" in text


def test_light_logs_hash_every_line_only_when_asked(tmp_path):
    _log(tmp_path / "a.jsonl.gz", base(), 6, light_every=5)
    _log(tmp_path / "b.jsonl", base(), 6, light_every=5, hashes=True)
    a = [r for r in map(json.loads, __import__("gzip").open(tmp_path / "a.jsonl.gz", "rt")) if r["type"] == "turn"]
    b = [json.loads(x) for x in (tmp_path / "b.jsonl").read_text().splitlines()][1:-1]
    assert sum("hash" in r for r in a) == 2 and all("hash" in r for r in b)


def test_diff_matches_lists_by_id():
    a = {"people": [{"id": "x", "hp": 1}, {"id": "y", "hp": 2}]}
    b = {"people": [{"id": "y", "hp": 3}, {"id": "x", "hp": 1}]}
    assert diverge.diff(a, b) == ["/people/y/hp: 2 -> 3"]


def test_hashseed_selfcheck_agrees():
    t, text = diverge.selfcheck(str(ROOT / "civsim" / "world" / "base.json"), 60, 3, None)
    assert t is None, text


def test_profile_flag_writes_stats(tmp_path, capsys):
    out = tmp_path / "p.pstats"
    main(["--world", str(ROOT / "civsim" / "world" / "base.json"), "--turns", "10", "--profile", str(out)])
    assert out.exists() and "resolve_turn" in capsys.readouterr().out


def test_golden_numbers_compare_with_tolerance():
    from civsim.sim import golden
    base = {"w": {"alive": 10, "buildings": 40, "seconds": 1}}
    assert golden.compare(base, {"w": {"alive": 11, "buildings": 45, "seconds": 9}}) == []   # small moves are fine
    assert golden.compare(base, {"w": {"alive": 3, "buildings": 40, "seconds": 1}}) == ["w alive: 10 -> 3"]
    assert "not in the baseline" in golden.compare(base, {"v": {"alive": 1}})[0]
    assert set(golden.SUITE) <= set(json.loads((ROOT / "scripts" / "golden.json").read_text()))


def test_golden_measures_a_world():
    from civsim.sim import golden
    m = golden.measure("base", 1)
    assert m["started"] == 3 and m["turns"] == 400 and "ev:built" in m


SCENARIOS = sorted((ROOT / "scenarios").glob("*.json"))


@pytest.mark.parametrize("path", SCENARIOS, ids=[p.stem for p in SCENARIOS])
def test_scenario(path):
    from civsim.sim import scenario
    _, _, results = scenario.play(json.loads(path.read_text()), path.parent)
    assert results and all(ok for ok, _ in results), [t for ok, t in results if not ok]


def test_a_failing_scenario_says_what_missed(tmp_path, capsys):
    from civsim.sim import scenario
    p = tmp_path / "nope.json"
    p.write_text(json.dumps({"about": "nobody builds a market", "turns": 5,
                             "expect": [{"event": "built", "data": {"type": "market"}}, {"has": {"ada": {"axe": 1}}}]}))
    assert scenario.main([str(p)]) == 1
    out = capsys.readouterr().out
    assert "FAIL nope.json" in out and "built {'type': 'market'}: 0 (need 1)" in out and "ada axe 0<1" in out


def test_a_scenario_saves_a_checkpoint_to_watch(tmp_path):
    from civsim.sim import checkpoint, scenario
    assert scenario.main([str(ROOT / "scenarios" / "hut.json"), "--checkpoint", str(tmp_path / "scn")]) == 0
    w, minds = checkpoint.load(checkpoint.latest(tmp_path / "scn"))[:2]
    assert w.turn == 0 and list(w.people) == ["ada"] and w.people["ada"].inventory["wood"] == 6


def test_data_reloads_into_a_running_world(tmp_path):
    from civsim.world import hotdata
    spec = json.loads((ROOT / "civsim" / "world" / "base.json").read_text())
    path = tmp_path / "w.json"
    path.write_text(json.dumps(spec))
    w = World.from_file(path, seed=1)
    run(w, build_minds(w, "rule"), 10)
    assert hotdata.reload(w, path) == {}                                   # nothing changed: nothing to do
    spec["recipes"]["hut"]["cost"] = {"wood": 1}
    spec["body"]["hunger_every"] = 9
    path.write_text(json.dumps(spec))
    r = hotdata.reload(w, path)
    assert r == {"recipes": {"changed": ["hut"]}, "body": {"changed": ["hunger_every"]}}
    assert w.recipes["hut"].cost == {"wood": 1} and w.body.hunger_every == 9 and w.interventions == 1
    run(w, build_minds(w, "rule"), 10, check=1)                            # and it plays on
    bad = dict(spec, recipes={**spec["recipes"], "hut": {"kind": "building", "cost": "lots"}})
    with pytest.raises(Exception):
        hotdata.reload(w, bad)
    assert w.recipes["hut"].cost == {"wood": 1}                            # a broken file changes nothing
    with pytest.raises(ValueError, match="this run is"):
        hotdata.reload(w, dict(spec, name="elsewhere"))



def test_a_reload_cant_drop_what_the_world_still_uses(tmp_path):
    from civsim.world import hotdata
    spec = json.loads((ROOT / "civsim" / "world" / "base.json").read_text())
    w = World(json.loads(json.dumps(spec)), seed=1)
    run(w, build_minds(w, "rule"), 30)
    h = w.state_hash()
    no_berries = json.loads(json.dumps(spec))
    del no_berries["resources"]["berries"]
    with pytest.raises(ValueError, match="resources \\['berries'\\]"):
        hotdata.reload(w, no_berries)
    no_hut = json.loads(json.dumps(spec))
    del no_hut["recipes"]["hut"]
    for r in no_hut["recipes"].values():
        r["requires_known"] = [x for x in r.get("requires_known", []) if x != "hut"]
        if r.get("discover"):
            r["discover"]["requires_known"] = [x for x in r["discover"].get("requires_known", []) if x != "hut"]
    with pytest.raises(ValueError, match="recipes \\['hut'\\]"):
        hotdata.reload(w, no_hut)
    assert "berries" in w.resource_types and "hut" in w.recipes
    run(w, build_minds(w, "rule"), 5, check=1)                              # and it still plays
    assert w.state_hash() != h
    unused = json.loads(json.dumps(spec))
    unused["recipes"]["market"]["requires_known"] = []
    known = {r for p in w.people.values() for r in p.known_recipes} | {b.type for b in w.buildings.values()}
    spare = next(r for r in spec["recipes"] if r not in known and all(r not in x.get("requires_known", [])
                                                                       for x in spec["recipes"].values()))
    del unused["recipes"][spare]
    assert hotdata.reload(w, unused)["recipes"]["removed"] == [spare]       # dropping an unused one is fine


def test_the_live_server_reloads_data_on_request(tmp_path):
    from civsim.sim.live import LiveSim
    from civsim.sim.runner import LLMOptions
    spec = json.loads((ROOT / "civsim" / "world" / "base.json").read_text())
    path = tmp_path / "w.json"
    path.write_text(json.dumps(spec))
    w = World.from_file(path, seed=1)
    sim = LiveSim(w, build_minds(w, "rule"), "rule", LLMOptions(), tmp_path / "d", tick_seconds=0, checkpoint_every=0)
    try:
        with pytest.raises(ValueError, match="--world"):
            sim.control({"reload_data": True})
        sim.world_path = str(path)
        spec["recipes"]["stone_axe"]["cost"] = {"stone": 1}
        path.write_text(json.dumps(spec))
        assert sim.control({"reload_data": True})["play_result"] == {"reloaded": {"recipes": {"changed": ["stone_axe"]}}}
    finally:
        sim.stop(save=False)


def _live(tmp_path, turns=3):
    import threading
    from http.server import ThreadingHTTPServer

    from civsim.sim.live import LiveSim
    from civsim.sim.runner import LLMOptions
    from civsim.sim.server import make_handler
    w = base()
    sim = LiveSim(w, build_minds(w, "rule"), "rule", LLMOptions(), tmp_path, tick_seconds=0, checkpoint_every=0)
    for _ in range(turns):
        sim.step_once()
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(sim, None))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return sim, httpd, f"http://127.0.0.1:{httpd.server_port}"


def test_inspect_shows_a_person_in_full_without_changing_play(tmp_path):
    import urllib.request
    sim, httpd, url = _live(tmp_path)
    try:
        h = sim.world.state_hash()
        r = json.load(urllib.request.urlopen(url + "/inspect?person=ada", timeout=5))
        assert r["name"] == "Ada" and r["person"]["pos"] and r["action"]["type"] and "reason" in r["action"]
        assert r["observation"]["self"]["id"] == "ada" and r["mind"]["drives"] and r["backend"]["type"] == "RuleBackend"
        json.dumps(r)
        assert json.load(urllib.request.urlopen(url + "/inspect?name=bram", timeout=5))["id"] == "bram"
        assert sim.world.state_hash() == h                       # looking changes nothing
        with pytest.raises(urllib.error.HTTPError):
            urllib.request.urlopen(url + "/inspect?person=nobody", timeout=5)
    finally:
        httpd.shutdown()
        sim.stop(save=False)


def test_the_console_looks_and_sets_things_up(tmp_path):
    import io

    from civsim.sim.console import Client, Console
    sim, httpd, url = _live(tmp_path)
    out = io.StringIO()
    con = Console(Client(url), out)
    try:
        for line in ("status", "who a", "inspect Ada", "inspect cle backend", "pause", "step 2", "give Ada stone 3",
                     "give Ada unobtainium", "move Bram 1,1", "bless Bram", "inspect Zed"):
            con.onecmd(line)
        text = out.getvalue()
        assert "turn 3" in text and "Ada (ada)" in text and "did:" in text and '"type": "RuleBackend"' in text
        assert "no item called 'unobtainium'" in text and "no one called 'Zed'" in text
        assert sim.world.people["ada"].inventory.get("stone", 0) >= 3 and sim.world.turn == 5
        assert tuple(sim.world.people["bram"].pos) == (1, 1)
    finally:
        httpd.shutdown()
        sim.stop(save=False)


def test_the_3d_viewer_has_a_debug_tab():
    from civsim.sim.replay import VIEWER_3D
    page = VIEWER_3D.read_text()
    assert "function debugTab" in page and "/inspect?person=" in page and 'data-tab="debug"' in page
    assert 'do: "give"' in page and "function wireDebug" in page
