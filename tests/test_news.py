"""N2-N3: news people read on the boards of settlements, and what it does to them."""
import json
from functools import lru_cache

from civsim.world import landmarks, news, works
from civsim.world.gen import generate
from civsim.world.world import World


@lru_cache(maxsize=1)
def _spec():
    return json.dumps(generate(seed=3, width=48, height=36, founders=4, bands=2, geo=True, peoples=True, society=True))


def world():
    w = World(json.loads(_spec()), seed=1)
    w._events = []
    return w


def board_for(w, pid):
    works.settlements(w)["test"] = {"name": "Testholm", "band": 0, "pos": list(w.people[pid].pos), "founded": 0, "size": 5}


def test_society_worlds_have_boards_and_others_dont():
    assert news.enabled(world())
    assert "news" not in generate(seed=3, width=32, height=24)


def test_news_goes_up_and_people_at_a_board_read_it_and_learn_the_place():
    w = world()
    a, b = sorted(w.living_ids())[:2]
    board_for(w, a)
    far = next(t for t in w.tiles if w.walkable(t) and w.distance(t, w.people[a].pos) > 20)
    for q in sorted(w.living_ids())[1:]:
        w.people[q].pos = far
    lm = next(lm for lm in w.spec["landmarks"] if lm["id"] not in landmarks.places(w.people[a]))
    w.emit("summit", b, {"landmark": lm["id"], "metres": 1200, "pos": list(lm["pos"])})
    w.emit("gathered", b, {"resource": "wood", "amount": 1})          # not news
    news.tick(w)
    items = news.state(w)["items"]
    assert len(items) == 1 and "1200 m" in items[0]["text"] and items[0]["landmark"] == lm["id"]
    read = [e for e in w._events if e.kind == "read_news"]
    assert [e.actor for e in read] == [a]                             # b is far from any board
    assert read[0].data["items"][0]["kind"] == "summit"
    assert landmarks.places(w.people[a])[lm["id"]]["from"] == "news"
    w._events = []
    news.tick(w)                                                      # nothing new: no second reading
    assert not [e for e in w._events if e.kind == "read_news"]


def test_old_news_comes_down_and_the_list_is_bounded():
    w = world()
    a = sorted(w.living_ids())[0]
    w.spec["news"] = {"keep": 3, "read": 2, "days": 1}
    for i in range(5):
        w.emit("designed", a, {"name": f"thing {i}", "pos": list(w.people[a].pos)})
    news.tick(w)
    assert [i["text"] for i in news.state(w)["items"]] == [f"{w.people[a].name} invented the thing {i}." for i in (2, 3, 4)]
    w.turn += 2 * w.day_length
    assert news.current(w) == []


def test_a_mind_is_moved_by_the_news_and_remembers_it():
    from civsim.sim.runner import build_minds
    w = world()
    a = sorted(w.living_ids())[0]
    board_for(w, a)
    m = build_minds(w, "rule")[a]
    m.perceive(w.observe(a))
    before = dict(m.drives.values)
    w._events = []
    w.emit("monument_finished", a, {"blueprint": "stone_circle", "pos": list(w.people[a].pos)})
    w.emit("hoard_found", sorted(w.living_ids())[1], {"name": "the Grey Hoard", "pos": list(w.people[a].pos)})
    news.tick(w)
    w.last_events[a] = [e.to_dict() for e in w._events if e.concerns(a)]
    m.perceive(w.observe(a))
    assert m.drives.values["ambition"] > before["ambition"] or m.drives.values["ambition"] == 1.0
    assert any(mem.text.startswith("On the board:") for mem in m.memory.recent)
    assert any(e.kind == "hope" for e in m.feelings.active)
