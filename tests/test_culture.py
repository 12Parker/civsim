"""M23: culture you can see, derived from the run on the replay side (display only)."""
import json
from collections import Counter

from civsim.sim import characters as C
from civsim.sim.culture import ADOPT_ON_TALK, FORAGER, HUNTER, STYLES, Culture
from civsim.sim.log import TurnLogger
from civsim.sim.replay import build_replay
from civsim.sim.runner import build_minds, run
from civsim.world.world import World
from tests.conftest import generated

FOUNDERS = [f"p{i}" for i in range(12)]


def test_founders_form_a_band_a_household_and_one_odd_one_out():
    for seed in range(6):
        counts = sorted(Counter(Culture(seed, FOUNDERS).style.values()).values())
        assert counts == [1, 4, 7], seed
    assert Culture(3, FOUNDERS).style == Culture(3, FOUNDERS).style
    assert set(Culture(1, ["solo"]).style.values()) <= set(range(STYLES))


def test_newborns_wear_the_style_of_the_parent_who_bore_them():
    c = Culture(1, FOUNDERS)
    mother = next(p for p in FOUNDERS if c.style[p] != c.style["p0"])
    c.update(5, [{"kind": "born", "actor": mother, "data": {"child": "c1", "parents": ["p0", mother]}}])
    assert c.style["c1"] == c.style[mother]


def test_styles_spread_through_talk_at_the_expected_rate():
    adopted = 0
    for t in range(2000):
        c = Culture(1, FOUNDERS)
        a = next(p for p in FOUNDERS if c.style[p] != c.style["p0"])
        before = c.style["p0"]
        c.update(t, [{"kind": "talked", "actor": a, "data": {"to": "p0"}}])
        adopted += c.style["p0"] != before
    assert abs(adopted / 2000 - ADOPT_ON_TALK) < 0.02


def test_gifts_carry_style_more_strongly_than_talk():
    hits = 0
    for t in range(1000):
        c = Culture(2, FOUNDERS)
        a = next(p for p in FOUNDERS if c.style[p] != c.style["p0"])
        c.update(t, [{"kind": "gave", "actor": a, "data": {"to": "p0"}}])
        hits += c.style["p0"] == c.style[a]
    assert hits / 1000 > ADOPT_ON_TALK * 1.5


def test_gear_and_wear_follow_inventory_and_history():
    c = Culture(1, FOUNDERS)
    assert c.of("p0", {}) == {"s": c.style["p0"]}
    assert c.of("p0", {"stone_axe": 1, "copper_axe": 1})["r"] == "axe_copper"
    assert c.of("p0", {"spear": 1, "flint_knife": 1})["r"] == "spear"
    bow = c.of("p0", {"bow": 1})
    assert bow["l"] == "bow" and "quiver" in bow["w"]
    c.update(1, [{"kind": "hunted", "actor": "p1", "data": {}}])
    assert c.of("p1", {})["w"] == ["cape"]
    c.update(2, [{"kind": "hunted", "actor": "p1", "data": {}}] * (HUNTER - 1))
    assert c.of("p1", {})["w"] == ["cape", "bear_hat"]
    assert "backpack" in c.of("p2", {"basket": 1})["w"]
    c.update(3, [{"kind": "gathered", "actor": "p3", "data": {}}] * FORAGER)
    assert "backpack" in c.of("p3", {})["w"]
    c.update(4, [{"kind": "spell_cast", "actor": "p4", "data": {}}])
    assert c.of("p4", {})["l"] == "wand" and c.of("p4", {"bow": 1})["l"] == "bow"


def test_every_prop_and_accessory_culture_can_ask_for_is_in_the_kit():
    kit = json.loads(C.KIT.read_text())
    c = Culture(1, FOUNDERS)
    c.update(1, [{"kind": "hunted", "actor": "p0", "data": {}}] * HUNTER + [{"kind": "spell_cast", "actor": "p1", "data": {}}])
    asked = set()
    for inv in ({"copper_axe": 1}, {"stone_axe": 1}, {"spear": 1}, {"flint_knife": 1}, {"fishing_rod": 1},
                {"bow": 1, "basket": 1}):
        for pid in ("p0", "p1"):
            o = c.of(pid, inv)
            asked |= {o.get("r"), o.get("l")} | set(o.get("w", []))
    asked.discard(None)
    assert asked <= set(kit["props"]) | set(kit["accessories"])
    for name, o in kit["outfits"].items():
        assert len(o["styles"]) == STYLES - 1
        for png in o["styles"]:
            assert (C.KIT_DIR / png).read_bytes().startswith(b"\x89PNG")


def test_replay_frames_carry_culture_reproducibly(tmp_path):
    spec = json.loads(generated("kindling", fire=True).read_text())

    def frames():
        w = World(json.loads(json.dumps(spec)), seed=2)
        minds = build_minds(w, "rule")
        log = tmp_path / "k.jsonl"
        with TurnLogger(log, light_every=10) as lg:
            lg.header(w, {pid: "rule" for pid in minds})
            run(w, minds, 300, lg)
            lg.footer(w)
        return build_replay(log)["frames"]
    a, b = frames(), frames()
    assert [f["people"] for f in a] == [f["people"] for f in b]
    last = a[-1]["people"]
    assert all("s" in p["culture"] for p in last.values())
    assert any(p["culture"].get("w") or p["culture"].get("r") for p in last.values())
