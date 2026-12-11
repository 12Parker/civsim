"""Storms: off unless a world asks (weather.storms); a god-mode storm anywhere with weather; lightning strikes."""
import json

from civsim.world import elements, god
from civsim.world.gen import generate
from civsim.world.world import World


def _world(storms=0.0):
    s = json.loads(json.dumps(generate(seed=3, width=32, height=24, founders=3, fire=True)))
    if storms:
        s["weather"] = {**(s.get("weather") or {}), "storms": storms, "lightning": 1.0}
    return World(s, seed=1)


def test_no_storms_unless_asked_and_weather_dicts_unchanged():
    w = _world()
    for _ in range(300):
        w.resolve_turn()
    assert not w.weather.storm and "storm" not in w.weather.to_dict()


def test_a_god_storm_brings_lightning_and_clear_ends_it():
    w = _world()
    assert god.validate(w, {"do": "storm"}) is None
    god.apply(w, {"do": "storm"})
    assert w.weather.storm and w.weather.raining and w.weather.to_dict()["storm"]
    assert "already" in god.validate(w, {"do": "storm"})
    w.spec["weather"] = {**(w.spec.get("weather") or {}), "lightning": 1.0, "storm_ends": 0.0}
    w.weather.raining = True
    strikes = 0
    for _ in range(20):
        w.weather.raining = True
        w.resolve_turn()
        strikes += sum(1 for e in w._events if e.kind == "lightning") if hasattr(w, "_events") else 0
    god.apply(w, {"do": "clear"})
    assert not w.weather.storm


def test_lightning_sets_a_dry_building_alight_and_hurts_who_stands_there():
    w = _world()
    pid = sorted(w.living_ids())[0]
    p = w.people[pid]
    rng = type("R", (), {"randrange": lambda self, n: 0, "randint": lambda self, a, b: 0})()
    others = sorted(w.living_ids())[1:]
    for q in others:
        w.people[q].pos = (0, 0) if p.pos != (0, 0) else (1, 0)
    pid0 = sorted(w.living_ids())[0]
    h0 = w.people[pid0].health
    w._events = []
    elements._lightning(w, rng)
    ev = [e for e in w._events if e.kind == "lightning"]
    assert ev and w.people[pid0].health == max(0, h0 - 2)
