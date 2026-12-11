"""Planner backend: the model writes multi-step plans with free parameters; the executor carries them out."""
from civsim.mind.llm.plan_prompt import plan_system
from civsim.mind.backends.planner_bot import PlannerBackend
from civsim.mind.llm.plan_prompt import build_plan_prompt, normalize_steps, parse_qty
from civsim.mind.mind import Mind
from civsim.protocol.actions import Action
from civsim.sim.runner import LLMOptions, build_minds, run
from civsim.world.world import World
from tests.conftest import PROTO


class Scripted:
    """Returns queued plan replies in order; records prompts."""

    def __init__(self, *replies):
        self.replies, self.prompts = list(replies), []
        from civsim.mind.llm.client import Usage
        self.usage = Usage(price_per_m=0.0)

    def complete_json(self, system, user, schema=None, max_tokens=400):
        self.prompts.append(user)
        self.usage.requests += 1
        r = self.replies.pop(0) if self.replies else {"plan": "idle", "thought": "", "steps": [{"do": "wait"}], "feeling": 2}
        if isinstance(r, Exception):
            raise r
        return r


def plan(*steps, text="a plan"):
    return {"thought": "hm", "plan": text, "steps": list(steps), "feeling": 3}


def setup(world, pid, client):
    be = PlannerBackend(seed=1, client=client)
    mind = Mind(person_id=pid, backend=be, traits=world.people[pid].traits)
    return be, mind


def decide(world, pid, mind):
    action = mind.decide(world.observe(pid))
    world.submit(pid, action)
    for other in world.living_ids():
        if other != pid:
            world.submit(other, Action("wait"))
    world.resolve_turn()
    return action


# ---------------------------------------------------------------- parsing

def test_parse_qty_reads_many_spellings():
    assert parse_qty("2 wood, 1 fish") == {"wood": 2, "fish": 1}
    assert parse_qty("wood:3") == {"wood": 3}
    assert parse_qty("berries") == {"berries": 1}
    assert parse_qty({"stone": 2}) == {"stone": 2}
    assert parse_qty("two wood and a fish") == {"wood": 2, "fish": 1}
    assert parse_qty("") is None and parse_qty("2 wood; 3") is None and parse_qty({"wood": 0}) is None


def test_normalize_steps_maps_names_aliases_and_drops_junk():
    steps, notes = normalize_steps(
        [{"do": "talk", "person": "Bram", "message": "hi", "topic": "hut"},
         {"do": "offer_trade", "to": "Cleo", "give": "2 wood", "want": "1 fish"},
         {"do": "fly", "to": "moon"}, "nonsense", {"do": "gather", "resource": "Stone", "amount": "2"}],
        {"bram": "Bram", "cleo": "Cleo"})
    assert steps[0] == {"do": "talk", "to": "bram", "message": "hi", "teach": "hut"}
    assert steps[1] == {"do": "offer_trade", "to": "cleo", "give": {"wood": 2}, "want": {"fish": 1}}
    assert steps[2] == {"do": "gather", "resource": "stone", "amount": 2}
    assert len(notes) == 2


def test_prompt_lists_steps_people_and_what_recipes_lack():
    w = World.from_file(PROTO, seed=1)
    _, mind = setup(w, "ada", Scripted())
    obs = w.observe("ada")
    mind.perceive(obs)
    mind.names["bram"] = "Bram"
    text = build_plan_prompt(obs, mind, reason="You're getting your bearings.")
    assert '"do": "offer_trade"' in plan_system(obs) and 'Bram ("bram")' in text   # S2: steps in the fixed part
    assert "To make a stone_axe you still need" in text
    assert "Working toward" not in text           # the model sets its own goals


# ---------------------------------------------------------------- execution

def test_multi_step_plan_runs_over_several_turns_with_one_call():
    w = World.from_file(PROTO, seed=1)
    client = Scripted(plan({"do": "gather", "resource": "berries", "amount": 2}, {"do": "rest", "until": 10}))
    be, mind = setup(w, "ada", client)
    w.people["ada"].energy = 6
    actions = [decide(w, "ada", mind).type for _ in range(4)]
    assert client.usage.requests == 1
    assert actions[0] in ("gather", "move") and "rest" in actions


def test_free_trade_bundle_reaches_the_world():
    w = World.from_file(PROTO, seed=1)
    ada, bram = w.people["ada"], w.people["bram"]
    bram.pos = ada.pos
    ada.add("wood", 3)
    client = Scripted(plan({"do": "offer_trade", "to": "Bram", "give": "3 wood", "want": "2 berries"}))
    be, mind = setup(w, "ada", client)
    mind.names["bram"] = "Bram"
    a = decide(w, "ada", mind)
    assert a.type == "offer_trade" and a.params == {"to": "bram", "give": {"wood": 3}, "want": {"berries": 2}}
    assert any(o.give == {"wood": 3} for o in w.offers.values())


def test_talk_walks_over_then_speaks_its_own_words():
    w = World.from_file(PROTO, seed=1)
    client = Scripted(plan({"do": "talk", "to": "bram", "message": "Fancy a basket?", "teach": "stone_axe"}))
    be, mind = setup(w, "ada", client)
    mind.people_seen["bram"] = (w.people["bram"].pos, 0)
    mind.names["bram"] = "Bram"
    for _ in range(12):
        a = decide(w, "ada", mind)
        if a.type == "talk":
            break
    assert a.type == "talk" and a.params["message"] == "Fancy a basket?" and a.params["topic"] == "stone_axe"
    assert "stone_axe" in w.people["bram"].known_recipes


def test_craft_fetches_missing_materials_before_making():
    w = World.from_file(PROTO, seed=1)
    client = Scripted(plan({"do": "craft", "item": "stone axe"}))
    be, mind = setup(w, "ada", client)
    decide(w, "ada", mind)
    kinds = [s["do"] for s in be.plan.steps]
    assert kinds[-1] == "craft" and "gather" in kinds          # materials inserted ahead of the craft
    assert client.usage.requests == 1


def test_failure_is_reported_back_to_the_model():
    w = World.from_file(PROTO, seed=1)
    client = Scripted(plan({"do": "go_to", "target": "the moon"}), plan({"do": "rest"}))
    be, mind = setup(w, "ada", client)
    decide(w, "ada", mind)
    assert client.usage.requests == 2
    assert "couldn't be done" in client.prompts[1] and "the moon" in client.prompts[1]


def test_spelling_of_items_is_forgiven():
    w = World.from_file(PROTO, seed=1)
    w.people["ada"].add("berries", 2)
    w.people["ada"].satiety = 5
    client = Scripted(plan({"do": "eat", "item": "berry"}))
    be, mind = setup(w, "ada", client)
    assert decide(w, "ada", mind).params == {"item": "berries"}


def test_hunger_triggers_a_new_plan_and_reflex_eats_when_starving():
    w = World.from_file(PROTO, seed=1)
    client = Scripted(plan({"do": "explore", "turns": 20}), plan({"do": "wait", "turns": 5}))
    be, mind = setup(w, "ada", client)
    decide(w, "ada", mind)
    w.people["ada"].satiety = 2
    decide(w, "ada", mind)
    assert client.usage.requests == 2 and "hungry" in client.prompts[1]
    w.people["ada"].satiety = 1
    w.people["ada"].add("berries", 1)
    assert decide(w, "ada", mind).type == "eat"


def test_being_spoken_to_prompts_a_new_plan():
    w = World.from_file(PROTO, seed=1)
    w.people["bram"].pos = w.people["ada"].pos
    client = Scripted(plan({"do": "explore", "turns": 20}), plan({"do": "wait"}))
    be, mind = setup(w, "ada", client)
    mind.decide(w.observe("ada"))
    w.submit("ada", Action("wait"))
    w.submit("bram", Action("talk", {"to": "ada", "message": "Hello there"}))
    w.submit("cleo", Action("wait"))
    w.resolve_turn()
    mind.decide(w.observe("ada"))
    assert client.usage.requests == 2 and "Hello there" in client.prompts[1]


def test_model_errors_fall_back_to_rules_and_never_crash():
    w = World.from_file(PROTO, seed=1)
    client = Scripted(RuntimeError("boom"), {"nothing": "useful"}, plan({"do": "wait"}))
    be, mind = setup(w, "ada", client)
    for _ in range(3):
        decide(w, "ada", mind)
    assert be.stats["fallbacks"] == 2 and be.stats["calls"] == 1


def test_fake_planner_runs_a_whole_world_without_rejections():
    w = World.from_file(PROTO, seed=2)
    minds = build_minds(w, "planner", LLMOptions(fake=True))
    run(w, minds, 60)
    rejected = sum(v["rejected"] for st in w.stats.values() for v in st.values())
    assert rejected <= 3
    calls = sum(m.backend.stats["calls"] for m in minds.values())
    assert 0 < calls < 60 * len(minds)                 # plans span several turns


def test_build_walks_to_open_ground_and_rests_when_too_tired():
    w = World.from_file(PROTO, seed=1)
    ada = w.people["ada"]
    recipe = w.recipes["hut"]
    for k, v in recipe.cost.items():
        ada.add(k, v)
    forest = next(p for p, t in w.tiles.items() if t.terrain == "forest")
    ada.pos = forest
    ada.energy = 1
    client = Scripted(*[plan({"do": "build", "building": "hut"})] * 5)
    be, mind = setup(w, "ada", client)
    first = decide(w, "ada", mind)
    assert first.type in ("rest", "move")
    for _ in range(15):
        a = decide(w, "ada", mind)
        if a.type == "build":
            break
    assert a.type == "build" and w.buildings
    assert sum(v["rejected"] for v in w.stats["ada"].values()) == 0


def test_steps_drop_json_debris_and_keep_quarter_hours():
    from civsim.mind.llm.plan_prompt import normalize_steps
    steps, notes = normalize_steps([{"do": "eat", "item": "grain", "value": "}, {"},
                                    {"do": "gather", "resource": "wood", "hours": 1.5},
                                    {"do": "study", "idea": "writing", "hours": "0.4"},
                                    {"do": "gather", "resource": "[\"wood\"]", "hours": 2}], {})
    assert steps[0] == {"do": "eat", "item": "grain"}
    assert steps[1]["hours"] == 1.5 and steps[2]["hours"] == 0.5 and "resource" not in steps[3]
    assert any("isn't a name" in n for n in notes)


def test_day_worlds_require_hours_on_lasting_steps():
    from civsim.mind.llm.plan_prompt import PLAN_SCHEMA, plan_schema
    assert plan_schema({"world": {}}) is PLAN_SCHEMA
    s = plan_schema({"world": {"time": {"clock": "08:00"}}})
    lasting, other = s["properties"]["steps"]["items"]["anyOf"]
    assert "hours" in lasting["required"] and "gather" in lasting["properties"]["do"]["enum"]
    assert "talk" in other["properties"]["do"]["enum"] and "gather" not in other["properties"]["do"]["enum"]
