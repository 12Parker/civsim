"""S3 of docs/llm-scale-plan.md: one queue for every model call, most urgent first; auto ticks; parallel turns."""
import threading
import time

import pytest

from civsim.mind.backends.planner_bot import PlannerBackend
from civsim.mind.mind import Mind
from civsim.sim.live import AUTO_MAX_TICK, LiveSim, parse_tick
from civsim.sim.runner import LLMOptions, build_minds, run
from civsim.sim.scheduler import REFLECT, ROUTINE, STORY, URGENT, Scheduler
from civsim.world.world import World
from tests.conftest import HEX, PROTO
from tests.test_planner import Scripted, plan

PAIR = HEX.parents[2] / "worlds" / "realm-pair.json"


def test_the_most_urgent_call_goes_next_and_equal_ones_in_order():
    s, gate, order = Scheduler(workers=1), threading.Event(), []
    s.submit(gate.wait)                                       # hold the only worker
    jobs = [(STORY, "chapter"), (REFLECT, "journal"), (ROUTINE, "morning"), (URGENT, "spoken to"),
            (ROUTINE, "finished"), (URGENT, "attacked")]
    futures = [s.submit_at(p, order.append, name) for p, name in jobs]
    assert s.pending() == 4 + 1 and s.pending((REFLECT, STORY)) == 2   # plans queued, plus the running one
    gate.set()
    for f in futures:
        f.result(timeout=5)
    assert order == ["spoken to", "attacked", "morning", "finished", "journal", "chapter"]
    st = s.stats()
    assert st["done"] == {"urgent": 2, "routine": 3, "reflect": 1, "story": 1} and st["queued"]["urgent"] == 0
    s.shutdown()


def test_waiting_for_plans_ignores_reflections_and_errors_reach_the_caller():
    s, gate = Scheduler(workers=2), threading.Event()
    s.submit_at(REFLECT, gate.wait)                           # a long journal
    f = s.submit_at(URGENT, lambda: 1 / 0)
    assert s.wait_idle(timeout=5)                             # plans are done though the journal isn't
    with pytest.raises(ZeroDivisionError):
        f.result()
    assert not s.wait_idle((REFLECT,), timeout=0.05)
    gate.set()
    assert s.wait_idle((REFLECT,), timeout=5)
    s.shutdown()
    with pytest.raises(RuntimeError):
        s.submit(print)


def test_shutdown_can_cancel_what_is_still_queued():
    s, gate = Scheduler(workers=1), threading.Event()
    s.submit(gate.wait)
    later = s.submit_at(STORY, print, "never")
    s.shutdown(wait=False, cancel_futures=True)
    gate.set()
    assert later.cancelled()


class RecordingPool:
    def __init__(self):
        self.seen = []

    def submit_at(self, priority, fn, *args, **kwargs):
        from concurrent.futures import Future
        self.seen.append((priority, args[0][:40]))
        f = Future()
        f.set_result(fn(*args, **kwargs))
        return f


def test_planner_asks_with_priorities():
    w = World.from_file(PROTO, seed=1)
    pool, client = RecordingPool(), Scripted(plan({"do": "wait"}))
    be = PlannerBackend(seed=1, client=client)
    be.go_async(pool)
    mind = Mind(person_id="ada", backend=be, traits=w.people["ada"].traits)
    for _ in range(12):
        obs = w.observe("ada")
        mind.perceive(obs)
        w.submit("ada", mind.decide(obs))
        w.resolve_turn()
    kinds = [p for p, _ in pool.seen]
    assert kinds[0] == URGENT and ROUTINE in kinds                 # a first plan, then "finished" is routine
    be._journal_day = -1
    mind.memory.days = max(1, mind.memory.days)
    be._journal(w.observe("ada"), mind)
    assert pool.seen[-1][0] == REFLECT


def test_auto_ticks_parse_and_switch_from_the_viewer(tmp_path):
    assert parse_tick("auto") == (True, AUTO_MAX_TICK) and parse_tick("auto:30") == (True, 30.0)
    assert parse_tick(2) == (False, 2.0) and parse_tick("0.5") == (False, 0.5)
    w = World.from_file(HEX, seed=1)
    sim = LiveSim(w, build_minds(w, "rule"), "rule", LLMOptions(), tmp_path, tick_seconds="auto", checkpoint_every=0)
    st = sim.status()
    assert st["tick_auto"] and st["queue"]["workers"] >= 1
    sim.start()
    deadline = time.time() + 10
    while w.turn < 2 and time.time() < deadline:               # rule minds never wait: one turn a second
        time.sleep(0.05)
    sim.control({"tick_seconds": 0.25})
    assert not sim.status()["tick_auto"] and w.turn >= 2
    sim.stop(save=False)


@pytest.mark.parametrize("backend", ["rule", "planner"])
def test_deciding_in_parallel_gives_the_same_turns(backend):
    def hashes(workers):
        w = World.from_file(PAIR, seed=3)
        minds = build_minds(w, backend, LLMOptions(fake=True))
        out = []
        for _ in range(4):
            run(w, minds, 10, workers=workers)
            out.append(w.state_hash())
        return out
    assert hashes(1) == hashes(4)


def test_long_waiting_reflections_age_past_a_backlog_of_plans():
    """Found in the live realms: with routine plans always queued, reflections (and the chronicle) never ran."""
    import time as _time
    from civsim.sim import scheduler as S
    sch = S.Scheduler(workers=1)
    gate = __import__("threading").Event()
    sch.submit_at(S.URGENT, gate.wait)                      # hold the one worker while we queue
    _time.sleep(0.05)
    order = []
    sch.submit_at(S.REFLECT, order.append, "reflect")
    with sch._cv:                                           # pretend it has waited 10 minutes
        sch._heap = [(p, s, (t - 600 if p == S.REFLECT else t), *rest) for p, s, t, *rest in sch._heap]
        S.heapq.heapify(sch._heap)
    for k in range(3):
        sch.submit_at(S.ROUTINE, order.append, f"plan{k}")
    gate.set()
    sch.shutdown(wait=True)
    assert order[0] == "reflect", order


def test_cancelled_requests_are_skipped_and_not_counted():
    import threading as _th
    from civsim.sim import scheduler as S
    sch = S.Scheduler(workers=1)
    gate = _th.Event()
    sch.submit_at(S.URGENT, gate.wait)
    ran = []
    f = sch.submit_at(S.ROUTINE, ran.append, "stale line")
    sch.submit_at(S.ROUTINE, ran.append, "plan")
    assert f.cancel()
    assert sch.stats()["queued"]["routine"] == 1 and sch.pending() == 2   # the plan, and the urgent one running
    gate.set()
    sch.shutdown(wait=True)
    assert ran == ["plan"]


def test_voices_are_paced_to_what_the_model_can_serve(tmp_path):
    from types import SimpleNamespace
    from civsim.sim.attention import Attention
    from civsim.sim.live import LiveSim
    from civsim.sim.runner import LLMOptions, build_minds
    from civsim.world.world import World
    from pathlib import Path
    w = World.from_file(Path(__file__).resolve().parents[1] / "civsim" / "world" / "base.json", seed=1)
    sim = LiveSim(w, build_minds(w, "rule"), "rule", LLMOptions(), tmp_path, tick_seconds=0, checkpoint_every=0)
    att = Attention(k=10)
    backlog = {"n": 100}
    real = sim.pool
    sim.pool = SimpleNamespace(workers=4, stats=lambda: {"queued": {"urgent": 0, "routine": backlog["n"]}})
    w.turn = 0
    sim._pace_voices(att)
    assert att.k == 9                                         # too much waiting: one fewer voice
    for day in range(1, 20):
        w.turn = day * w.day_length
        sim._pace_voices(att)
    assert att.k == 3                                         # never below three
    backlog["n"] = 2
    for day in range(20, 40):
        w.turn = day * w.day_length
        sim._pace_voices(att)
    assert att.k == 10                                        # back up to what was asked for
    sim.pool = real
    sim.stop(save=False)


def test_one_worker_is_kept_for_urgent_calls_and_a_hold_stops_background_work():
    s, gate = Scheduler(workers=2), threading.Event()
    slow = [s.submit_at(REFLECT, gate.wait) for _ in range(3)]  # a night of long journals
    time.sleep(0.1)
    assert s.stats()["running"]["reflect"] == 1                # not both workers
    t = time.monotonic()
    assert s.submit_at(URGENT, lambda: "hi").result(timeout=2) == "hi" and time.monotonic() - t < 1
    s.set_hold(ROUTINE)                                        # someone is talking with the player
    gate.set()
    slow[0].result(timeout=2)
    time.sleep(0.1)
    assert s.stats()["queued"]["reflect"] == 2                 # the running one finished; the rest wait
    assert s.submit_at(ROUTINE, lambda: 2).result(timeout=2) == 2
    s.set_hold(None)
    for f in slow:
        f.result(timeout=2)
    s.shutdown()
    one = Scheduler(workers=1)
    assert one.reserve == 0 and one.submit_at(STORY, lambda: 3).result(timeout=2) == 3
    one.shutdown()
