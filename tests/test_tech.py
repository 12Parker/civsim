"""Technology (docs/tech-plan.md): ideas as data and gating (T1), study (T2), what a people knows (T3), the new
things to make (T4)."""
import json

from civsim.protocol.actions import Action
from civsim.protocol.legal import legal_actions
from civsim.sim.runner import build_minds, run
from civsim.world import tech
from civsim.world.world import World
from tests.conftest import generated

KW = dict(geo=True, fire=True, build=True, magic=True, create=True, society=True, ages=True, arcana=True,
          peoples=True, width=48, height=36, founders=4, bands=2, hunger=False, tech=True)


def world(seed=1, **kw):
    return World.from_file(generated("tech", **{**KW, **kw}), seed=seed)


def plain(seed=1):
    return World.from_file(generated("notech", **{**KW, "tech": False}), seed=seed)


def someone(w):
    return w.people[sorted(w.living_ids())[0]]


def test_every_recipe_waits_on_an_idea_and_founders_know_the_stone_age():
    spec = json.loads(generated("tech", **KW).read_text())
    rec = spec["recipes"]
    ideas = {n for n, r in rec.items() if r["kind"] == "idea"}
    assert len(ideas) == len(tech.IDEAS) and spec["tech"]["eras"] == list(tech.ERAS)
    assert all(set(r.get("requires_known", [])) & ideas for n, r in rec.items() if r["kind"] != "idea")
    stone = {n for n, i in tech.IDEAS.items() if i["era"] == "stone" and not i.get("branch")}
    assert all(stone <= set(p["known_recipes"]) for p in spec["people"])
    assert {"academy", "observatory", "printing_press", "steel_axe", "coins", "glasshouse", "clock_tower"} <= set(rec)
    assert spec["parts"]["shapes"]["kiln"]["requires_known"] == ["pottery"]
    assert "tech" not in json.loads(generated("notech", **{**KW, "tech": False}).read_text())


def test_ideas_gate_making_building_founding_and_shaping():
    w = world()
    p = someone(w)
    p.pos = next(q for q in sorted(w.tile_order) if w.walkable(q) and w.terrain_at(q).buildable
                 and w.tiles[q].building_id is None and not any(o.pos == q for o in w.people.values()))
    p.known_recipes.add("storehouse")
    p.inventory.update(wood=20, stone=20, clay=10)
    assert "needs knowledge of ['masonry']" in w.validate(p, Action("build", {"type": "storehouse"}))
    keys = {o.key for o in legal_actions(w, p.id)}
    assert "build_storehouse" not in keys and not any(k.startswith("shape_kiln") for k in keys)
    assert "needs knowledge of pottery" in w.validate(p, Action("shape", {"shape": "kiln", "material": "clay"}))
    if "statue" in w.recipes:
        from civsim.world import monuments
        assert "masonry" in (monuments.validate_found(w, p, {"blueprint": "statue", "material": "stone"}) or "")
        assert monuments.catalog(w, p)["statue"]["needs_ideas"] == ["masonry"]
    p.known_recipes |= {"masonry", "pottery"}
    assert w.validate(p, Action("build", {"type": "storehouse"})) is None
    keys = {o.key for o in legal_actions(w, p.id)}
    assert "build_storehouse" in keys and any(k.startswith("shape_kiln") for k in keys)
    assert not any(k in keys for k in ("craft_masonry", "build_masonry"))          # ideas are never made


def test_study_earns_insight_until_the_idea_is_understood():
    w = world()
    p = someone(w)
    assert "already understand" in tech.validate_study(w, p, {"idea": "flintwork"})
    assert "builds on" in tech.validate_study(w, p, {"idea": "copper_working"})
    assert "unknown idea" in tech.validate_study(w, p, {"idea": "warp_drive"})
    assert tech.validate_study(w, p, {"idea": "pottery"}) is None
    r = w.recipes["pottery"]
    need = tech.cost(w, p.id, r)
    assert need == r.insight == tech.INSIGHT["hearth"]
    w.experience[p.id]["gathered:clay"] = 6                                       # the full eureka: half off
    assert tech.cost(w, p.id, r) == r.insight // 2
    turns = 0
    while "pottery" not in p.known_recipes:
        tech.apply_study(w, p, {"idea": "pottery"})
        turns += 1
    assert turns == -(-(r.insight // 2) // tech.STUDY_BASE) and "pottery" not in tech.insight(p)
    assert "study_pottery" not in {o.key for o in legal_actions(w, p.id)}


def test_places_settlements_and_teachers_speed_study():
    w = world()
    p, q = [w.people[x] for x in sorted(w.living_ids())[:2]]
    base = tech.study_rate(w, p, "pottery")
    from civsim.world.building import Building
    w.buildings["lib"] = Building("lib", "library", p.id, tuple(p.pos), w.turn)
    assert tech.place_bonus(w, p.pos) == (2.0, "library") and tech.study_rate(w, p, "pottery") == base * 2
    q.pos = p.pos
    q.known_recipes.add("pottery")
    assert tech.study_rate(w, p, "pottery") == base * 2 * tech.TEACHER_BONUS


def test_ideas_are_taught_only_to_those_ready_for_them():
    w = world()
    a, b = [w.people[x] for x in sorted(w.living_ids())[:2]]
    b.pos = a.pos
    a.known_recipes |= {"pottery", "writing"}
    b.known_recipes.discard("pottery")
    keys = {o.key for o in legal_actions(w, a.id)}
    assert f"teach_{b.id}_pottery" in keys and f"teach_{b.id}_writing" not in keys
    w.submit(a.id, Action("talk", {"to": b.id, "topic": "writing"}))
    w.resolve_turn()
    assert "writing" not in b.known_recipes                                       # needs pottery first
    w.submit(a.id, Action("talk", {"to": b.id, "topic": "pottery"}))
    w.resolve_turn()
    assert "pottery" in b.known_recipes


def test_a_people_knows_what_its_living_members_know_and_can_lose_it():
    w = world()
    for _ in range(w.day_length):
        w.resolve_turn()
    led = tech.ledger(w)
    assert set(led) == {"0", "1"} and all(r["era"] == "stone" for r in led.values())
    band0 = [pid for pid in w.living_ids() if tech._band(w, pid) == 0]
    hearth = [n for n, i in tech.IDEAS.items() if i["era"] == "hearth" and not i.get("branch")]
    w.people[band0[0]].known_recipes |= set(hearth[:4])
    events = []
    for _ in range(w.day_length):
        events += w.resolve_turn()
    kinds = [e["kind"] for e in events]
    assert "era_reached" in kinds and led["0"]["era"] == "hearth" and led["1"]["era"] == "stone"
    assert kinds.count("idea_spread") >= 4
    w.kill(band0[0], "test")
    events = []
    for _ in range(w.day_length):
        events += w.resolve_turn()
    lost = {e["data"]["idea"] for e in events if e["kind"] == "idea_lost"}
    assert set(hearth[:4]) <= lost and any(e["kind"] == "era_lost" for e in events)
    assert led["0"]["lost"] and w.snapshot()["tech"]["0"]["era"] == "stone"


def test_books_keep_an_idea_for_a_people():
    w = world()
    from civsim.world import writing
    from civsim.world.building import Building
    p = someone(w)
    w.buildings["lib"] = Building("lib", "library", p.id, tuple(p.pos), w.turn)
    writing.books(w)["bk1"] = {"id": "bk1", "teaches": "masonry", "readers": [], "title": "On stone"}
    writing.libraries(w)["lib"] = ["bk1"]
    d = tech.peoples(w)[tech._band(w, p.id)]
    assert "masonry" in d["ideas"] and "masonry" in d["books"] and "masonry" not in d["knowers"]


def test_currency_reaches_further_and_children_know_the_stone_age():
    w = world()
    a, b = [w.people[x] for x in sorted(w.living_ids())[:2]]
    r0 = w.trade_range(a, b)
    a.known_recipes.add("currency")
    assert w.trade_range(a, b) == max(r0, 2 + 2)
    assert tech.common_knowledge(w) == {n for n, i in tech.IDEAS.items() if i["era"] == "stone" and not i.get("branch")}


def test_minds_see_their_ideas_and_whats_next():
    w = world()
    p = someone(w)
    obs = w.observe(p.id)
    t = obs["tech"]
    assert t["people_era"] == "stone" and "flintwork" in t["ideas"]
    assert {"pottery", "masonry", "carpentry"} <= {n["idea"] for n in t["next"]}
    assert all(r != "flintwork" for r in obs["catalog"]["recipes"])                 # ideas aren't recipes to make
    pot = next(n for n in t["next"] if n["idea"] == "pottery")
    assert pot["left"] == tech.INSIGHT["hearth"] and "bricks" in pot["opens"]


def test_rule_bots_study_their_way_out_of_the_stone_age_reproducibly():
    a, b = world(seed=1), world(seed=1)        # (seed 3 stays in the stone age since builders finish half-built houses)
    run(a, build_minds(a, "rule"), 700, check=20)
    run(b, build_minds(b, "rule"), 700)
    assert a.state_hash() == b.state_hash()
    assert any(r["era"] != "stone" for r in tech.ledger(a).values())
    assert sum(len(tech.insight(p)) for p in a.people.values()) or any(
        n not in tech.common_knowledge(a) for p in a.people.values() for n in p.known_recipes if n in tech.ideas(a))


def test_worlds_without_tech_are_untouched():
    w = plain()
    run(w, build_minds(w, "rule"), 50)
    assert "tech" not in w.snapshot() and not tech.enabled(w) and "tech" not in w.observe(someone(w).id)
    assert "nothing to study" in (w.submit(someone(w).id, Action("study", {"idea": "pottery"})) or "")


def test_new_things_come_with_their_ideas_and_do_what_they_say():
    from civsim.world.building import Building
    from civsim.world import writing
    w = world()
    p = someone(w)
    assert "academy" in w.spec["tech"]["granted"] and "bow" not in w.spec["tech"]["granted"]
    p.known_recipes |= {"writing", "mathematics", "philosophy", "pottery", "masonry"}
    w.resolve_turn()
    assert {"academy", "pot"} <= p.known_recipes                                  # granted with their ideas
    base = tech.study_rate(w, p, "astronomy")
    w.buildings["ac"] = Building("ac", "academy", p.id, tuple(p.pos), w.turn)
    assert tech.place_bonus(w, p.pos) == (3.0, "academy") and tech.study_rate(w, p, "astronomy") == base * 3
    w.buildings["pp"] = Building("pp", "printing_press", p.id, tuple(p.pos), w.turn)
    assert writing.library_near(w, p.pos) is not None                             # a printing press keeps books
    q = w.people[sorted(w.living_ids())[1]]
    w.buildings["ct"] = Building("ct", "courthouse", p.id, tuple(p.pos), w.turn)
    assert w.trade_range(p, q) >= 8
    cap = p.capacity
    p.inventory["pot"] = 1
    w.resolve_turn()
    assert p.capacity == cap + 4                                                  # a pot carries more


def test_planner_minds_see_ideas_and_study():
    from civsim.mind.llm.plan_prompt import build_plan_prompt, plan_system
    from tests.test_planner import Scripted, decide, plan, setup
    w = world()
    pid = sorted(w.living_ids())[0]
    client = Scripted(*[plan({"do": "study", "idea": "pottery", "turns": 3}, text="learn to fire clay")] * 3)   # (replans too)
    be, mind = setup(w, pid, client)
    obs = w.observe(pid)
    assert '"do": "study"' in plan_system(obs) and "Ideas: your people are in the stone age" in build_plan_prompt(obs, mind)
    acts = [decide(w, pid, mind) for _ in range(3)]
    assert [a.type for a in acts] == ["study"] * 3 and acts[0].params == {"idea": "pottery"}
    assert tech.insight(w.people[pid]).get("pottery", 0) > 0 or "pottery" in w.people[pid].known_recipes
    st = {}
    assert be._do_study({"idea": "writing"}, w.observe(pid), mind, st)[0] == "fail"          # not ready for it


def test_eras_make_the_news_and_the_paper():
    from civsim.sim.gazette import Gazette
    from civsim.world import news
    w = world()
    g = Gazette()
    w.turn = w.day_length - 1
    ev = [{"kind": "era_reached", "actor": None, "data": {"band": 0, "era": "bronze", "name": "the Bronze Age"}},
          {"kind": "discovered", "actor": sorted(w.living_ids())[0], "data": {"recipe": "writing", "idea": True, "era": "bronze"}},
          {"kind": "idea_lost", "actor": None, "data": {"band": 1, "idea": "sailing", "era": "bronze"}},
          {"kind": "discovered", "actor": sorted(w.living_ids())[0], "data": {"recipe": "academy", "from_idea": "philosophy"}}]
    ed = g.add(w, ev)
    texts = [i["text"] for i in ed["sections"]["Ideas"]]
    assert ed["lead"]["text"].endswith("enter the Bronze Age.") and any("first to understand writing" in t for t in texts)
    assert any("have lost sailing" in t for t in texts) and "Building" not in ed["sections"]
    assert {"era_reached", "idea_lost"} <= news.NEWSWORTHY


def test_the_tech_page_and_frames():
    import threading
    import urllib.request
    from http.server import ThreadingHTTPServer
    from civsim.sim.live import LiveSim
    from civsim.sim.replay import VIEWER_3D
    from civsim.sim.runner import LLMOptions
    from civsim.sim.server import make_handler
    w = world()
    sim = LiveSim(w, build_minds(w, "rule"), "rule", LLMOptions(), __import__("tempfile").mkdtemp(), tick_seconds=0,
                  checkpoint_every=0)
    for _ in range(w.day_length + 1):
        sim.step_once()
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(sim, None))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{httpd.server_port}"
    try:
        d = json.load(urllib.request.urlopen(url + "/tech", timeout=5))
        assert d["enabled"] and set(d["tree"]) == set(tech.IDEAS) and d["peoples"]["0"]["era"] in tech.ERAS
        assert "academy" in d["tree"]["philosophy"]["opens"] and d["peoples"]["0"]["knowers"]["flintwork"] >= 1
        page = urllib.request.urlopen(url + "/tech?format=page", timeout=5).read().decode()
        assert 'fetch("/tech")' in page and "kept only in a library book" in page
        assert sim.frames.frames[-1].get("tech") or any("tech" in f for f in sim.frames.frames)
    finally:
        httpd.shutdown()
        sim.stop(save=False)
    page3d = VIEWER_3D.read_text()
    assert "const ERA_LOOK" in page3d and 'id="techBtn"' in page3d and '"party", "tech"]' in page3d


def test_children_take_on_their_parents_ideas_groundwork_first():
    w = world()
    a, b, c = [w.people[x] for x in sorted(w.living_ids())[:3]]
    a.known_recipes |= {"pottery", "masonry", "copper_working", "bronze_working", "writing"}
    for idea in ("pottery", "masonry", "copper_working", "bronze_working", "writing"):
        c.known_recipes.discard(idea)
    got = tech.upbring(w, c, [a, b])
    assert got[:2] == ["masonry", "pottery"] and "bronze_working" in got and got.index("copper_working") < got.index("bronze_working")
    d = w.people[sorted(w.living_ids())[3]]
    a.known_recipes |= {n for n in tech.IDEAS if tech.IDEAS[n]["era"] in ("hearth", "bronze")}
    assert len(tech.upbring(w, d, [a])) == tech.UPBRINGING_IDEAS


def test_rule_scribes_write_idea_manuals_and_skip_books_they_cant_use_yet():
    from civsim.mind.backends.rule_bot import RuleBackend
    from civsim.world import writing
    from civsim.world.building import Building
    w = world()
    minds = build_minds(w, "rule")
    p = someone(w)
    mind = minds[p.id]
    p.known_recipes |= {"writing", "firemaking"}
    p.inventory.update({"reeds": 4, "berries": 2})
    be = RuleBackend(1)
    be.rng.random = lambda: 0.0                      # always write when there is something to write
    a = be._scribe(w.observe(p.id), mind)            # used to raise KeyError: ideas aren't in the catalog
    assert a.type == "write" and a.params["teaches"] in tech.ideas(w)
    # a library manual for an idea I'm not ready for: read once, then leave it until I learn something
    w.buildings["lib"] = Building("lib", "library", p.id, tuple(p.pos), w.turn)
    hard = next(n for n, r in sorted(tech.ideas(w).items())
                if n not in p.known_recipes and not tech.teachable(w, p, n))
    writing.books(w)["bk1"] = {"id": "bk1", "teaches": hard, "readers": [], "title": "Hard", "kind": "manual",
                               "by": p.id, "text": "", "places": []}
    writing.libraries(w)["lib"] = ["bk1"]
    be.rng.random = lambda: 1.0                      # no writing: only reading would happen
    first = be._scribe(w.observe(p.id), mind)
    assert first.type == "read" and first.params["book"] == "bk1"
    writing.apply_read(w, p, first.params)
    assert hard not in p.known_recipes
    again = be._scribe(w.observe(p.id), mind)
    assert again is None or again.type != "read"
    p.known_recipes.add("pottery")                   # learning something lets me try the book again
    assert be._scribe(w.observe(p.id), mind).type == "read"
