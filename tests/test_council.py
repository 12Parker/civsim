"""A4 of docs/research-ideas.md: one call a day per people sets its townsfolk's tasks."""
from civsim.mind.backends.goal_bot import GoalRuleBackend
from civsim.sim.council import Council
from civsim.sim.runner import LLMOptions, build_minds
from civsim.world import clock
from tests.test_day import world


class Client:
    def __init__(self, reply):
        self.reply, self.prompts = reply, []

    def complete_json(self, system, user, schema=None, max_tokens=0):
        self.prompts.append(user)
        return self.reply(user) if callable(self.reply) else self.reply


def _setup():
    w = world()
    minds = build_minds(w, "planner", LLMOptions(fake=True, protagonists=0, band_plans=True))
    assert isinstance(minds.council, Council)
    w.turn = clock.turn_at(w, 1, 6)
    for m in minds.values():                         # (the director quiets everyone with k = 0: all townsfolk)
        m.backend.voice(False)
    return w, minds


def test_each_morning_one_call_per_people_gives_each_townsperson_a_task():
    w, minds = _setup()
    folk = sorted(w.living_ids())
    names = [w.people[p].name for p in folk]
    res = sorted(w.resource_types)[0]
    client = Client({"need": "wood", "tasks": [{"who": n, "do": "gather", "what": res} for n in names]
                     + [{"who": "Nobody", "do": "gather", "what": "x"}]})
    for m in minds.values():
        m.backend.small_client = client
    w.turn = clock.turn_at(w, 1, 8)
    minds.council.update(w, minds)
    assert len(client.prompts) == 1 and all(n in client.prompts[0] for n in names)
    assert all(minds[p].band_task == {"day": 1, "do": "gather", "what": res, "need": "wood"} for p in folk)
    minds.council.update(w, minds)                   # once a day
    assert len(client.prompts) == 1 and minds.council.stats["tasks"] == len(folk)


def test_townsfolk_take_up_their_task_when_free():
    w, minds = _setup()
    pid = sorted(w.living_ids())[0]
    p, mind = w.people[pid], minds[pid]
    w.turn = clock.turn_at(w, 1, 10)
    p.satiety, p.energy = w.body.max_satiety, 8
    obs = w.observe(pid)
    mind.perceive(obs)
    res = next(r for r, t in sorted(w.resource_types.items()) if not t.food and any(
        tile.get("resources", {}).get(r) for tile in mind.seen.values()))
    mind.band_task = {"day": 1, "do": "gather", "what": res, "need": "x"}
    bot = GoalRuleBackend(1)
    act = bot._decide(obs, mind)
    assert act.reason and res in act.reason and "my people" in act.reason
    mind.band_task["day"] = 0                        # yesterday's task is over
    assert "my people" not in (bot._decide(obs, mind).reason or "")


def test_a_bad_reply_leaves_them_to_habit():
    w, minds = _setup()
    client = Client({"need": "x", "tasks": [{"who": "Nobody", "do": "fly"}]})
    for m in minds.values():
        m.backend.small_client = client
    w.turn = clock.turn_at(w, 1, 8)
    minds.council.update(w, minds)
    assert minds.council.stats["failed"] == 1 and not any(getattr(m, "band_task", None) for m in minds.values())
