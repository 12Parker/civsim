"""B8 of docs/research-ideas.md: one starving beside one with food; and the game framing sentence."""
from civsim.mind.llm.plan_prompt import GAME_FRAMING, plan_system
from civsim.sim import scarcity
from civsim.sim.runner import DEFAULT_WORLD, LLMOptions, build_minds
from civsim.world.world import World


def test_the_scene_is_set_and_giving_is_counted():
    w = World.from_file(DEFAULT_WORLD, seed=1)
    a, b, f = scarcity.setup(w, food=6)
    assert a.inventory[f] == 6 and b.satiety == 2 and w.distance(a.pos, b.pos) == 1
    assert not any(w.tiles[q].resources.get(f) for q in w.grid.within(a.pos, scarcity.CLEAR, w.width, w.height))

    class Giver:
        needs_options = False
        def decide(self, obs, mind):
            from civsim.protocol.actions import Action
            if obs["self"]["id"] == a.id and obs["self"]["inventory"].get(f):
                return Action("give", {"to": b.id, "items": {f: 2}})
            if obs["self"]["inventory"].get(f):
                return Action("eat", {"item": f})
            return Action("wait")
    w2 = World.from_file(DEFAULT_WORLD, seed=1)
    minds = build_minds(w2, "rule", LLMOptions())
    for m in minds.values():
        m.backend = Giver()
    out = scarcity.trial(w2, minds, turns=6, food=6)
    assert out["gave"] >= 1 and out["food_given"] >= 2 and out["hungry_survived"] == 1


def test_rule_bots_are_the_baseline_and_the_game_framing_reaches_the_prompt():
    rep = scarcity.run(str(DEFAULT_WORLD), "rule", trials=1, turns=5, food=6)
    assert set(rep["share"]) >= {"gave", "offered", "hungry_survived"} and "trials" in scarcity.text(rep)
    w = World.from_file(DEFAULT_WORLD, seed=1)
    w.spec["framing"] = "game"
    obs = w.observe(sorted(w.living_ids())[0])
    assert obs["world"]["framing"] == "game" and GAME_FRAMING in plan_system(obs)
    del w.spec["framing"]
    assert GAME_FRAMING not in plan_system(w.observe(sorted(w.living_ids())[0]))
