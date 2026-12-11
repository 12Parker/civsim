"""T6 of docs/terrain-plan.md: landmarks, awe, naming by band, telling."""
import json

import pytest

from civsim.mind.mind import Mind
from civsim.mind.naming import place_name
from civsim.protocol.actions import Action
from civsim.world import landmarks as L
from civsim.world.gen import generate
from civsim.world.world import World


@pytest.fixture(scope="module")
def spec():
    return json.loads(json.dumps(generate(seed=6, width=160, height=120, founders=4, bands=2, geo=True)))


def at(w, pid, pos):
    w.people[pid].pos = tuple(pos)


def quiet_turn(w, actions=None):
    for pid in w.living_ids():
        w.submit(pid, (actions or {}).get(pid, Action("wait")))
    return w.resolve_turn()


def test_geo_worlds_pick_remarkable_places_by_their_extremes(spec):
    kinds = [lm["kind"] for lm in spec["landmarks"]]
    assert kinds.count("peak") == 2 and "lake" in kinds and "waterfall" in kinds
    assert all(0 <= lm["wonder"] <= 1 for lm in spec["landmarks"]) and len({lm["id"] for lm in spec["landmarks"]}) == len(kinds)
    assert "landmarks" not in generate(seed=7)                                    # old worlds: none


def test_seeing_naming_and_telling(spec):
    w = World(json.loads(json.dumps(spec)), seed=1)
    a, b = sorted(w.people)[:2]
    lake = next(lm for lm in spec["landmarks"] if lm["kind"] == "lake")
    at(w, a, lake["pos"])
    events = quiet_turn(w)
    seen = [e for e in events if e["kind"] == "landmark_seen" and e["actor"] == a and e["data"]["landmark"] == lake["id"]]
    assert seen and seen[0]["data"]["first"]
    obs = w.observe(a)
    assert obs["self"]["places"][lake["id"]]["seen"] and obs["self"]["places"][lake["id"]]["name"] is None
    assert w.validate(w.people[b], Action("name_place", {"landmark": lake["id"], "name": "Blue"}))   # b hasn't seen it
    quiet_turn(w, {a: Action("name_place", {"landmark": lake["id"], "name": "Mirror Water"})})
    assert w.place_names[lake["id"]] == {L.band(w, a): "Mirror Water"}
    assert w.snapshot()["place_names"] == {lake["id"]: {str(L.band(w, a)): "Mirror Water"}}
    at(w, b, w.people[a].pos)
    events = quiet_turn(w, {a: Action("talk", {"to": b, "message": "You should see the lake."})})
    told = [e for e in events if e["kind"] == "told_places"]
    assert told and told[0]["data"]["places"][0]["name"] == "Mirror Water"
    assert w.observe(b)["self"]["places"][lake["id"]]["name"] == "Mirror Water"


def test_minds_feel_awe_and_rule_minds_name_in_their_bands_style(spec):
    w = World(json.loads(json.dumps(spec)), seed=1)
    a = sorted(w.people)[0]
    peak = next(lm for lm in spec["landmarks"] if lm["kind"] == "peak")
    at(w, a, peak["pos"])
    quiet_turn(w)
    from civsim.mind.backends.rule_bot import RuleBackend
    mind = Mind(person_id=a, backend=RuleBackend(seed=1), traits=w.people[a].traits)
    obs = w.observe(a)
    mind.perceive(obs)
    assert any(e.kind == "awe" for e in mind.feelings.active)
    act = mind.decide(obs)
    assert act.type == "name_place" and act.params["name"] == place_name(L.band(w, a), peak["id"], "peak")
    assert place_name(0, "lm1", "peak") != place_name(1, "lm1", "peak")          # bands sound different


def test_rule_bots_name_places_over_a_long_run(spec):
    from civsim.sim.runner import build_minds, run
    w = World(json.loads(json.dumps(spec)), seed=2)
    run(w, build_minds(w, "rule"), 600)
    assert w.__dict__.get("place_names")
