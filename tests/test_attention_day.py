"""M5 of docs/day-plan.md: attention from the day's activity."""
import pickle

from civsim.sim import attention as A


def _start(pid, action, turn, **params):
    return {"kind": "activity_started", "actor": pid, "turn": turn, "data": {"action": action, "params": params}}


def test_new_and_social_activities_draw_attention_and_routine_does_not():
    L = 96
    att = A.Attention(k=1)
    for day in range(3):                                   # three days the same: gather wood, then craft planks
        att.feed([_start("a", "gather", day * L + 4, resource="wood"),
                  _start("a", "craft", day * L + 20, item="planks")], day * L + 4, L)
        att.feed([_start("b", "gather", day * L + 4, resource="wood")], day * L + 4, L)
    heat_a = att.heat.get("a", 0.0)
    att.feed([_start("a", "gather", 3 * L + 4, resource="wood")], 3 * L + 4, L)
    assert "a" in att.settled and att.heat.get("a", 0.0) == heat_a     # day 3 was all routine
    att.feed([_start("b", "lesson", 3 * L + 30, topic="pottery")], 3 * L + 30, L)
    assert att.heat["b"] >= A.NOVEL_WEIGHT + A.SOCIAL_WEIGHT and "b" not in att.settled
    assert att.salience("a", None, 3 * L + 31) < att.salience("b", None, 3 * L + 31)
    att.feed([_start("a", "project", 3 * L + 40, name="cart")], 3 * L + 40, L)
    assert "a" not in att.settled                          # something new breaks the routine


def test_day_events_count_only_in_worlds_with_real_days():
    att = A.Attention(k=1)
    ev = [{"kind": "project_done", "actor": "a", "turn": 5, "data": {}}]
    att.feed(ev, 5)
    assert "a" not in att.heat
    att.feed(ev, 5, 96)
    assert att.heat["a"] == A.DAY_EVENT_WEIGHT["project_done"]


def test_old_attention_gains_the_new_fields_on_load():
    from civsim.sim.checkpoint import fill_defaults
    att = A.Attention(k=2)
    del att.days, att.settled
    att = pickle.loads(pickle.dumps(att))
    fill_defaults(att)
    assert att.days == {} and att.settled == set()
