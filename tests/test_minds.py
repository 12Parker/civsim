"""Milestone 2: drives, mood, rule bot behaviour, survival and personality divergence."""
import statistics
from itertools import combinations

from civsim.mind.backends.rule_bot import RuleBackend
from civsim.mind.drives import Drives, trait_multipliers
from civsim.mind.mind import Mind
from civsim.sim.runner import build_minds, step
from civsim.world.world import World
from tests.conftest import PROTO, act, turn


def _mind(world, pid):
    return Mind(person_id=pid, backend=RuleBackend(seed=0), traits=world.people[pid].traits)


# ---------------------------------------------------------------- drives

def test_traits_shape_multipliers():
    ada = trait_multipliers(["curious", "likes making things", "impatient"])
    cleo = trait_multipliers(["social", "enjoys bargaining", "gets bored easily"])
    assert ada["curiosity"] > 1.5 and ada["ambition"] > 1.5 and ada["social"] == 1.0
    assert cleo["social"] > 2.0
    assert trait_multipliers(["CAUTIOUS"])["curiosity"] < 1.0   # case-insensitive


def test_body_drives_follow_body_state(world):
    world.people["ada"].satiety = 2
    world.people["ada"].energy = 5
    d = Drives(traits=[])
    d.update(world.observe("ada"))
    assert d.values["hunger"] == 0.8 and d.values["rest"] == 0.5 and d.values["safety"] == 0.0


def test_psych_drives_drift_up_and_events_satisfy(world):
    d = Drives(traits=["social"])
    before = d.values["social"]
    obs = world.observe("cleo")
    for _ in range(10):
        d.update(obs)
    assert d.values["social"] > before
    high = d.values["social"]
    obs["last_events"] = [{"kind": "talked", "actor": "cleo", "involves": ["bram"], "data": {}}]
    d.update(obs)
    assert d.values["social"] < high


def test_starving_beats_any_personality():
    d = Drives(traits=["curious", "likes making things", "impatient"])
    d.values.update(hunger=1.0, curiosity=1.0, ambition=1.0, social=1.0)
    assert d.ranked()[0][0] == "hunger"


def test_mood_drops_when_needs_are_unmet(world):
    m = _mind(world, "ada")
    world.people["ada"].satiety = 0
    for _ in range(20):
        m.perceive(world.observe("ada"))
    assert m.mood < 0.3


# ---------------------------------------------------------------- rule bot

def test_rule_bot_eats_when_hungry(world):
    ada = world.people["ada"]
    ada.satiety = 2
    ada.add("berries", 1)
    a = _mind(world, "ada").decide(world.observe("ada"))
    assert (a.type, a.params) == ("eat", {"item": "berries"})


def test_rule_bot_gathers_food_underfoot_when_hungry(world):
    world.people["ada"].satiety = 2
    a = _mind(world, "ada").decide(world.observe("ada"))
    assert (a.type, a.params) == ("gather", {"resource": "berries"})


def test_rule_bot_rests_when_exhausted(world):
    world.people["ada"].energy = 1
    assert _mind(world, "ada").decide(world.observe("ada")).type == "rest"


def test_rule_bot_social_teaches_neighbour(world):
    world.people["bram"].pos = (5, 5)   # next to Cleo
    m = _mind(world, "cleo")
    m.drives.values.update(social=1.0, curiosity=0.0, ambition=0.0)
    a = m.decide(world.observe("cleo"))
    assert a.type == "talk" and a.params["to"] == "bram" and a.params["topic"] in {"fire", "hut"}


def test_rule_bot_answers_trade_offers(world):
    world.people["bram"].pos = (2, 2)
    world.people["ada"].add("wood", 1)
    world.people["bram"].add("berries", 3)
    _, ev = turn(world, {"ada": act("offer_trade", to="bram", give={"wood": 1}, want={"berries": 1})})
    a = _mind(world, "bram").decide(world.observe("bram"))
    assert a.type == "respond_trade" and isinstance(a.params["accept"], bool)


def test_rule_bot_never_steps_into_water(world):
    m = _mind(world, "bram")
    for _ in range(50):
        a = m.decide(world.observe("bram"))
        err = world.submit("bram", a)
        world.resolve_turn()
        assert err is None or "water" not in err


# ---------------------------------------------------------------- whole runs

def _run(seed, turns):
    world = World.from_file(PROTO, seed=seed)
    minds = build_minds(world, "rule")
    for _ in range(turns):
        step(world, minds)
    return world, minds


def test_rule_bots_all_survive_300_turns():
    for seed in range(8):
        world, _ = _run(seed, 300)
        assert all(p.alive for p in world.people.values()), f"death on seed {seed}"


def test_rule_bots_rarely_make_invalid_moves():
    world, _ = _run(1, 200)
    ok = sum(v["ok"] for st in world.stats.values() for v in st.values())
    bad = sum(v["rejected"] for st in world.stats.values() for v in st.values())
    assert bad / (ok + bad) < 0.05


def test_hunger_rises_and_recovers():
    world = World.from_file(PROTO, seed=2)
    minds = build_minds(world, "rule")
    hunger = []
    for _ in range(150):
        step(world, minds)
        hunger.append(minds["ada"].drives.values["hunger"])   # Bram hoards food, so he rarely gets this hungry
    peak = max(hunger)
    assert peak >= 0.5
    assert min(hunger[hunger.index(peak):]) <= peak - 0.2


def test_personalities_diverge():
    """Same rules and world, different traits -> different time spent per drive."""
    def norm(d):
        total = sum(d.values())
        return {k: v / total for k, v in d.items()}

    def tv(a, b):
        return 0.5 * sum(abs(a.get(k, 0) - b.get(k, 0)) for k in set(a) | set(b))

    scores = []
    for seed in range(5):
        world, minds = _run(seed, 300)
        mixes = {pid: norm(m.task_counts) for pid, m in minds.items()}
        scores.append(statistics.mean(tv(mixes[a], mixes[b]) for a, b in combinations(sorted(mixes), 2)))
        assert world.stats["cleo"]["talk"]["ok"] > world.stats["ada"]["talk"]["ok"]
    assert statistics.mean(scores) > 0.15


def test_rule_runs_are_reproducible():
    assert _run(4, 150)[0].state_hash() == _run(4, 150)[0].state_hash()
