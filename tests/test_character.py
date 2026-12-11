"""P5 (a character that drifts) and P6 (values that spread in talk and pass to children)."""
from civsim.mind import beliefs as B
from civsim.mind import character as CH
from civsim.protocol.actions import VALUE_NAMES, Action


def test_value_names_match_the_minds():
    assert VALUE_NAMES == B.VALUES


def test_character_is_seeded_from_traits():
    c = CH.seed(["curious", "shy", "cautious about strangers"])
    assert c["openness"] > 0.6 and c["sociability"] < 0.4 and c["caution"] > 0.6 and c["warmth"] == 0.5


class _Fake:
    def __init__(self, traits):
        self.traits, self.person_id, self.character, self.character_seed, self.people_seen = traits, "p1", {}, {}, {}


def test_experience_moves_character_within_bounds():
    m = _Fake(["family-minded"])
    CH.drift(m, [], 1, 20)
    w0 = m.character["warmth"]
    gifts = [{"kind": "gave", "actor": "p2", "data": {"to": "p1"}}] * 5
    CH.drift(m, gifts, 2, 20)
    assert m.character["warmth"] > w0
    for t in range(3, 400):                               # a long run of betrayal can't move it past the bound
        CH.drift(m, [{"kind": "promise_broken", "actor": "p2", "data": {"to": "p1"}}], t, 20)
    assert m.character["warmth"] >= m.character_seed["warmth"] - CH.BOUND - 1e-9
    assert "slower to trust" in CH.describe(m)


def test_a_rule_bot_chat_argues_its_value_and_the_listener_takes_some_of_it(tmp_path):
    import json
    from civsim.sim.runner import build_minds
    from civsim.world.gen import generate
    from civsim.world.world import World
    w = World(json.loads(json.dumps(generate(seed=3, width=48, height=36, founders=4, bands=2, geo=True, peoples=True,
                                                society=True))), seed=1)
    minds = build_minds(w, "rule")
    a, b = sorted(w.living_ids())[:2]
    w.people[b].pos = w.people[a].pos
    for pid in (a, b):
        minds[pid].perceive(w.observe(pid))
    minds[a].values = {v: 0.5 for v in B.VALUES} | {"knowledge": 0.9}
    before = minds[b].values["knowledge"]
    act = Action("talk", {"to": b, "message": "hello", "value": "knowledge"})
    assert w.validate(w.people[a], act) is None
    assert w.validate(w.people[a], Action("talk", {"to": b, "value": "gold"})) is not None
    w.submit(a, act)
    w.resolve_turn()
    minds[b].perceive(w.observe(b))
    assert minds[b].values["knowledge"] > before
    assert minds[b].character and minds[b].character_seed      # P5 is on in worlds with societies


def test_children_start_with_a_softened_copy_of_their_parents_values():
    import json
    from civsim.sim.runner import build_minds
    from civsim.world.gen import generate
    from civsim.world.world import World
    w = World(json.loads(json.dumps(generate(seed=3, width=48, height=36, founders=4, bands=2, geo=True, peoples=True,
                                                society=True))), seed=1)
    minds = build_minds(w, "rule")
    a, b = sorted(w.living_ids())[:2]
    for pid in (a, b):
        minds[pid].values = {v: 0.5 for v in B.VALUES} | {"tradition": 0.95}
    child = w.people[a].__class__(id="c1", name="Kid", pos=w.people[a].pos, traits=["curious"])
    child.parents = [a, b]
    w.people["c1"] = child
    m = minds.spawn(w, "c1")
    own = B.seed_values(m.traits)["tradition"]
    assert abs(m.values["tradition"] - round(0.5 * own + 0.5 * 0.95, 3)) < 1e-9


def test_graves_are_kept_where_people_died_in_worlds_with_societies():
    import json
    from civsim.world.gen import generate
    from civsim.world.world import World
    w = World(json.loads(json.dumps(generate(seed=3, width=48, height=36, founders=4, bands=2, geo=True, peoples=True,
                                                society=True))), seed=1)
    pid = sorted(w.living_ids())[0]
    pos = list(w.people[pid].pos)
    w.kill(pid, "old age")
    g = w.snapshot()["graves"]
    assert g == [{"pos": pos, "name": w.people[pid].name, "turn": w.turn}]
    plain = World(json.loads(json.dumps(generate(seed=3, width=48, height=36, founders=4, bands=2))), seed=1)
    q = sorted(plain.living_ids())[0]
    plain.kill(q, "old age")
    assert "graves" not in plain.snapshot()


def test_learning_by_watching_a_maker_twice():
    import json
    from civsim.protocol.actions import Action
    from civsim.world.gen import generate
    from civsim.world.world import World
    w = World(json.loads(json.dumps(generate(seed=3, width=48, height=36, founders=4, bands=1, geo=True, society=True))), seed=1)
    a, b = sorted(w.living_ids())[:2]
    pa, pb = w.people[a], w.people[b]
    recipe = next(r for r in sorted(pa.known_recipes) if w.recipes[r].kind == "item" and r not in pb.known_recipes)
    pb.pos = pa.pos
    for _ in range(2):
        for k, n in w.recipes[recipe].cost.items():
            pa.add(k, n)
        w.submit(a, Action("craft", {"item": recipe}))
        w.submit(b, Action("rest"))
        w.resolve_turn()
    assert recipe in pb.known_recipes
    assert any(e["kind"] == "learned_recipe" and e["data"].get("watching") for e in w.last_events[b])


def test_talk_borne_values_settle_instead_of_running_away():
    import json
    from civsim.protocol.actions import Action
    from civsim.sim.runner import build_minds
    from civsim.world.gen import generate
    from civsim.world.world import World
    w = World(json.loads(json.dumps(generate(seed=3, width=48, height=36, founders=4, bands=2, geo=True, peoples=True,
                                                society=True, hunger=False))), seed=1)
    minds = build_minds(w, "rule")
    a, b = sorted(w.living_ids())[:2]
    w.people[b].pos = w.people[a].pos
    minds[b].perceive(w.observe(b))
    for _ in range(300):                                      # argued at every turn for 300 turns
        w.people[b].pos = w.people[a].pos
        w.submit(a, Action("talk", {"to": b, "message": "x", "value": "knowledge"}))
        w.resolve_turn()
        minds[b].perceive(w.observe(b))
    assert minds[b].values["knowledge"] < B.HIGH              # it rose, but it doesn't pin at the top
