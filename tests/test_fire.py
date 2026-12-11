"""M15: materials with properties, weather, and fire that spreads by flammability and wind."""
import json
import pickle

import pytest

from civsim.mind.backends.planner_bot import PlannerBackend
from civsim.mind.backends.rule_bot import RuleBackend
from civsim.mind.llm.prompt import describe_event, render
from civsim.mind.mind import Mind
from civsim.protocol.legal import legal_actions
from civsim.sim.runner import build_minds, step
from civsim.world import elements
from civsim.world.gen import add_fire, generate
from civsim.world.recipes import load_recipes
from civsim.world.world import World
from tests.conftest import PROTO, act, kinds, turn
from tests.test_planner import Scripted, decide, plan

MATERIALS = {"wood": {"flammability": 0.6, "strength": 4, "insulation": 1.0, "density": 0.6},
             "stone": {"flammability": 0.0, "strength": 10, "insulation": 0.7, "density": 2.6}}


def fire_world(fire=None, weather=None, seed=1) -> World:
    spec = json.loads(PROTO.read_text())
    spec["materials"] = MATERIALS
    spec["fire"] = {"spark": 0.0, "spread": 0.0, "rain_douse": 0.0, **(fire or {})}
    if weather is not None:
        spec["weather"] = weather
    for name in ("hut", "storehouse", "farm"):
        spec["recipes"][name]["material"] = {"slot": "wood", "options": ["wood", "stone"]}
    return World(spec, seed)


def give_and_build(w, pid, btype, pos, material=None):
    p = w.people[pid]
    p.pos = pos
    p.known_recipes.add(btype)
    for k, v in elements.cost_with(w.recipes[btype], material).items():
        p.add(k, v)
    params = {"type": btype, **({"material": material} if material else {})}
    errs, ev = turn(w, {pid: act("build", **params)})
    assert errs[pid] is None, errs[pid]
    return w.buildings[w.tiles[pos].building_id], ev


def wait(w, n=1):
    out = []
    for _ in range(n):
        out += turn(w, {})[1]
    return out


# ---------------------------------------------------------------- data

def test_material_table_is_validated():
    with pytest.raises(ValueError):
        elements.load_materials({"wood": {"flammability": 2}})
    with pytest.raises(ValueError):
        elements.load_materials({"wood": {"strength": 0}})
    assert elements.load_materials(MATERIALS)["wood"].floats
    assert not elements.load_materials(MATERIALS)["stone"].floats


def test_recipe_material_slot_must_be_in_cost():
    spec = {"hut": {"kind": "building", "cost": {"wood": 2}, "material": {"slot": "reeds", "options": ["reeds"]}}}
    with pytest.raises(ValueError):
        load_recipes(spec)
    spec = json.loads(PROTO.read_text())
    spec["recipes"]["hut"]["material"] = {"slot": "wood", "options": ["wood", "glass"]}
    spec["materials"] = MATERIALS
    with pytest.raises(ValueError, match="glass"):
        World(spec)


def test_worlds_without_the_sections_are_unchanged():
    w = World.from_file(PROTO, seed=1)
    assert w.weather is None and not w.materials
    b, _ = give_and_build(w, "ada", "hut", (2, 1))
    assert b.material is None and "material" not in b.to_dict()
    assert "weather" not in w.snapshot() and "weather" not in w.observe("ada")["world"]


# ---------------------------------------------------------------- building from a material

def test_build_swaps_the_material_slot_and_sets_hit_points():
    w = fire_world()
    stone, ev = give_and_build(w, "ada", "hut", (2, 1), "stone")
    assert stone.material == "stone" and stone.hp == 10
    built = next(e for e in ev if e["kind"] == "built")
    assert built["data"]["material"] == "stone"
    assert w.people["ada"].count("stone") == 0 and w.people["ada"].count("wood") == 0
    wood, _ = give_and_build(w, "bram", "hut", (3, 4))
    assert wood.material == "wood" and wood.hp == 4


def test_bad_material_choices_are_rejected():
    w = fire_world()
    ada = w.people["ada"]
    ada.known_recipes |= {"hut", "fire"}
    for k, v in w.recipes["hut"].cost.items():
        ada.add(k, v)
    assert "can be made from" in w.validate(ada, act("build", type="hut", material="gold"))
    assert "missing materials" in w.validate(ada, act("build", type="hut", material="stone"))
    assert "chosen material" in w.validate(ada, act("build", type="fire", material="stone"))
    assert "must be a name" in w.validate(ada, act("build", type="hut", material=3))


def test_legal_options_offer_each_material():
    w = fire_world()
    ada = w.people["ada"]
    ada.known_recipes.add("hut")
    ada.add("stone", 8)
    keys = {o.key for o in legal_actions(w, "ada")}
    assert "build_hut_stone" in keys and "build_hut" not in keys      # no wood carried


def test_insulation_scales_the_rest_bonus():
    w = fire_world()
    give_and_build(w, "ada", "hut", (2, 1), "stone")
    ada = w.people["ada"]
    ada.energy = 0
    turn(w, {"ada": act("rest")})
    stone_gain = ada.energy
    w2 = fire_world()
    give_and_build(w2, "ada", "hut", (2, 1))
    ada2 = w2.people["ada"]
    ada2.energy = 0
    turn(w2, {"ada": act("rest")})
    assert ada2.energy - stone_gain == 1      # rest bonus 3 for wood, round(3 * 0.7) = 2 for stone


# ---------------------------------------------------------------- fire

def test_a_hearth_lights_wood_but_not_stone():
    w = fire_world({"spark": 2.0})
    w.place_building("fire", (3, 2))
    wood = w.place_building("hut", (2, 2), "ada")
    stone = w.place_building("hut", (3, 1), "bram", "stone")
    ev = wait(w)
    assert wood.burning and not stone.burning
    lit = next(e for e in ev if e["kind"] == "ignited")
    assert lit["data"]["from"] == "fire" and "ada" in lit["involves"]


def test_burning_destroys_and_undoes_effects():
    w = fire_world({"burn_damage": 2})
    ada = w.people["ada"]
    store, _ = give_and_build(w, "ada", "storehouse", (2, 1))
    farm, _ = give_and_build(w, "bram", "farm", (3, 4))
    cap = ada.capacity
    store.burning = farm.burning = True
    ev = wait(w, 2)
    assert kinds(ev).count("burned") == 2
    assert not w.buildings and w.tiles[(2, 1)].building_id is None
    assert ada.capacity == cap - w.recipes["storehouse"].effects["owner_capacity"]
    t = w.tiles[(3, 4)]
    assert "berries" not in t.regen_every and t.max_resources["berries"] == w.terrain_types["G"].resources["berries"]


def test_fire_spreads_between_buildings_and_rain_stops_it():
    w = fire_world({"spread": 2.0, "rain_douse": 1.0}, weather={"rain": 0.0, "wind_change": 0.0})
    a = w.place_building("hut", (2, 2))
    b = w.place_building("hut", (3, 2))
    a.burning = True
    ev = wait(w)
    assert b.burning and "ignited" in kinds(ev)
    w.weather.raining = True
    w.spec["weather"]["rain_stops"] = 0.0
    ev = wait(w)
    assert not a.burning and not b.burning
    assert kinds(ev).count("extinguished") == 2
    assert not elements.can_ignite(w, a)          # soaked


def test_wind_carries_fire_downwind():
    w = fire_world(weather={})
    w.weather.wind, w.weather.strength = "e", 2
    rules = elements.fire_rules(w)
    assert elements._wind_factor(w, (2, 2), (3, 2), rules) == 2.0
    assert elements._wind_factor(w, (2, 2), (1, 2), rules) == 1.0
    w.weather.strength = 0
    assert elements._wind_factor(w, (2, 2), (3, 2), rules) == 1.0


def test_douse_puts_out_a_fire_next_to_you():
    w = fire_world({"douse": 1.0})
    ada = w.people["ada"]
    assert "nothing is burning" in w.validate(ada, act("douse"))
    hut = w.place_building("hut", (3, 1), "bram")
    hut.burning = True
    assert any(o.key == f"douse_{hut.id}" for o in legal_actions(w, "ada"))
    errs, ev = turn(w, {"ada": act("douse")})
    assert errs["ada"] is None and not hut.burning
    assert "extinguished" in kinds(ev, "ada")


def test_douse_needs_fire_in_the_world():
    w = World.from_file(PROTO)
    assert "no fire" in w.validate(w.people["ada"], act("douse"))


def test_weather_is_reproducible_and_observed():
    def run(seed):
        w = fire_world(weather={"rain": 0.3, "wind_change": 0.5}, seed=seed)
        seen = []
        for _ in range(40):
            wait(w)
            seen.append(tuple(w.weather.to_dict().values()))
        return seen, w
    a, w = run(3)
    assert a == run(3)[0] and len(set(a)) > 2
    obs = w.observe("ada")["world"]["weather"]
    assert set(obs) == {"wind", "wind_strength", "raining"}


def test_burning_world_checkpoints():
    w = fire_world({"spread": 0.5}, weather={})
    w.place_building("hut", (2, 2)).burning = True
    w2 = pickle.loads(pickle.dumps(w))
    assert w2.state_hash() == w.state_hash()
    wait(w, 3), wait(w2, 3)
    assert w2.state_hash() == w.state_hash()


# ---------------------------------------------------------------- minds

def test_rule_bot_douses_and_then_avoids_what_burned():
    w = fire_world({"douse": 1.0})
    hut = w.place_building("hut", (3, 1), "bram")
    hut.burning = True
    minds = build_minds(w, "rule")
    w.people["ada"].satiety = w.body.max_satiety
    obs = w.observe("ada")
    obs["last_events"] = [{"kind": "ignited", "actor": None, "involves": ["ada"],
                           "data": {"material": "wood", "type": "hut", "from": "fire", "pos": [3, 1]}}]
    action = minds["ada"].decide(obs)
    assert action.type == "douse"
    assert minds["ada"].burned_materials == {"wood"}
    recipe = w.observe("ada")["catalog"]["recipes"].get("hut") or w.recipes["hut"].to_dict()
    assert RuleBackend._preferred_material(minds["ada"], recipe) == "stone"


def test_memories_and_descriptions_of_fire():
    from civsim.mind.experience import encode_event
    e = {"kind": "burned", "actor": None, "involves": ["ada"],
         "data": {"type": "hut", "material": "wood", "owner": "ada", "pos": [1, 1]}}
    imp = encode_event(e, "ada", {"ada": "Ada"})
    assert imp.text == "My wood hut burned to the ground." and imp.valence < 0
    assert describe_event(e, "bram", {"ada": "Ada"}) == "Ada's wood hut burned to the ground."


def test_planner_builds_from_a_chosen_material_and_douses():
    w = fire_world({"douse": 1.0})
    ada = w.people["ada"]
    ada.known_recipes.add("hut")
    ada.add("stone", 8)
    client = Scripted(plan({"do": "build", "building": "hut", "material": "Stone"}))
    mind = Mind(person_id="ada", backend=PlannerBackend(seed=1, client=client), traits=ada.traits)
    a = decide(w, "ada", mind)
    assert a.type == "build" and a.params == {"type": "hut", "material": "stone"}
    assert w.buildings[w.tiles[ada.pos].building_id].material == "stone"
    assert "can be swapped for stone" in client.prompts[0]

    w = fire_world({"douse": 1.0})
    hut = w.place_building("hut", (3, 3), "bram")
    hut.burning = True
    w.people["ada"].pos = (2, 1)
    client = Scripted(plan({"do": "douse", "target": "hut"}))
    mind = Mind(person_id="ada", backend=PlannerBackend(seed=1, client=client), traits=ada.traits)
    actions = [decide(w, "ada", mind).type for _ in range(3)]
    assert "douse" in actions and not hut.burning


def test_prompt_shows_weather_and_fires():
    w = fire_world(weather={})
    w.place_building("hut", (2, 2)).burning = True
    mind = Mind(person_id="ada", backend=RuleBackend(1))
    obs = w.observe("ada")
    mind.perceive(obs)
    text = render(obs, mind)
    assert "Weather: dry" in text and "Fire! Burning: a wood hut" in text


# ---------------------------------------------------------------- generated world

def test_generated_fire_world_runs_reproducibly():
    spec = generate(seed=7, fire=True)
    assert spec["recipes"]["hut"]["material"]["options"][0] == "wood" and "fire" in spec

    def run():
        w = World(json.loads(json.dumps(spec)), seed=2)
        minds = build_minds(w, "rule")
        for _ in range(300):
            step(w, minds)
        return w.state_hash(), sum(w.stats[p]["douse"]["ok"] for p in w.stats)
    assert run() == run()


def test_add_fire_skips_missing_materials():
    spec = json.loads(PROTO.read_text())
    add_fire(spec)
    assert set(spec["materials"]) == {"wood", "stone"}
    assert spec["recipes"]["hut"]["material"]["options"] == ["wood", "stone"]
    World(spec)


def test_replay_frames_carry_materials_fire_and_weather(tmp_path):
    from civsim.sim.log import TurnLogger
    from civsim.sim.replay import build_replay
    from civsim.sim.runner import run
    w = World(generate(seed=7, fire=True), seed=2)
    log = tmp_path / "fire.jsonl"
    minds = build_minds(w, "rule")
    with TurnLogger(log) as logger:
        logger.header(w, {pid: "rule" for pid in minds})
        run(w, minds, 120, logger)
        logger.footer(w)
    frames = build_replay(log)["frames"]
    assert all("weather" in f for f in frames)
    hut = next(b for b in frames[-1]["buildings"] if b[0] == "hut")
    assert len(hut) == 6 and hut[4] in ("wood", "stone", "clay", "reeds") and isinstance(hut[5], bool)
