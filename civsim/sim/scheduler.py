"""S3 of docs/llm-scale-plan.md: one queue for every model call in a world, with priorities.

A local model server answers a few requests at a time (OLLAMA_NUM_PARALLEL). With 40 minds, what matters is
what goes first: a person who was just spoken to or attacked shouldn't wait behind a pile of nightly
reflections. The scheduler runs `workers` calls at once and always takes the most urgent one next:

    0  URGENT    a first plan, and replans after something happened between people (talk, gifts, attacks, trades)
                 or a problem to solve (hunger, a failed step)
    1  ROUTINE   a plan finished, a new morning, a plan grown old
    2  REFLECT   the nightly journal
    3  STORY     a life-story chapter

Reflections and chapters fill the gaps between plans, which spreads a night's worth of them over the
next day instead of stalling everyone at dawn. They also age: every AGE_S seconds of waiting counts as one level
more urgent (never past ROUTINE), so with plans always queued (a busy world) the nightly reflections and the
chronicle's passages still get their turn (found in the live realms: 35 reflections queued, 2 done in an hour).

One worker is kept for URGENT calls (`reserve`): the others may all be busy with reflections and chapters, but
a reply to someone who was just spoken to never waits for a slow journal to finish (found in the live realms: a
player's chat partner waited up to 42 s for a free worker). While the player is in a conversation the clock
`hold`s the background work: reflections and chapters already running finish, new ones wait, so the reply
doesn't share the model server with them.

It is a drop-in for ThreadPoolExecutor: `submit(fn, *args)` queues at ROUTINE; `submit_at(priority, fn,
*args)` picks the priority. Results come back as concurrent.futures.Future objects.
"""
from __future__ import annotations

import heapq
import itertools
import threading
import time
from concurrent.futures import Future

URGENT, ROUTINE, REFLECT, STORY = 0, 1, 2, 3
AGE_S = 180.0                 # seconds of waiting that count as one level more urgent (down to ROUTINE)
NAMES = {URGENT: "urgent", ROUTINE: "routine", REFLECT: "reflect", STORY: "story"}
PLAN_PRIORITIES = (URGENT, ROUTINE)


class Scheduler:
    def __init__(self, workers: int = 4, name: str = "mind", reserve: int = 1):
        self.workers = max(1, int(workers))
        self.reserve = min(max(0, int(reserve)), self.workers - 1)    # workers only URGENT calls may take
        self.hold: int | None = None                  # while set, calls less urgent than this wait
        self._heap: list = []
        self._seq = itertools.count()
        self._cv = threading.Condition()
        self._running = {p: 0 for p in NAMES}
        self._shutdown = False
        self.done = {p: 0 for p in NAMES}
        self.waited = {p: 0.0 for p in NAMES}          # seconds spent queued, summed
        self.longest = {p: 0.0 for p in NAMES}
        self._threads = [threading.Thread(target=self._work, name=f"{name}-{k}", daemon=True)
                         for k in range(self.workers)]
        for t in self._threads:
            t.start()

    # ------------------------------------------------------------ the executor interface

    def submit(self, fn, *args, **kwargs) -> Future:
        return self.submit_at(ROUTINE, fn, *args, **kwargs)

    def submit_at(self, priority: int, fn, *args, **kwargs) -> Future:
        f: Future = Future()
        with self._cv:
            if self._shutdown:
                raise RuntimeError("the scheduler has been shut down")
            heapq.heappush(self._heap, (priority, next(self._seq), time.monotonic(), f, fn, args, kwargs))
            self._cv.notify()
        return f

    def shutdown(self, wait: bool = True, cancel_futures: bool = False) -> None:
        with self._cv:
            self._shutdown = True
            if cancel_futures:
                for item in self._heap:
                    item[3].cancel()
                self._heap.clear()
            self._cv.notify_all()
        if wait:
            for t in self._threads:
                t.join()

    def set_hold(self, priority: int | None) -> None:
        """Start nothing less urgent than `priority` until set back to None (running calls finish)."""
        with self._cv:
            self.hold = priority
            self._cv.notify_all()

    # ------------------------------------------------------------ what the clock asks

    def pending(self, priorities=PLAN_PRIORITIES) -> int:
        """Calls of these priorities queued or running."""
        with self._cv:
            return sum(1 for item in self._heap if item[0] in priorities and not item[3].cancelled()) \
                + sum(self._running[p] for p in priorities)

    def wait_idle(self, priorities=PLAN_PRIORITIES, timeout: float | None = None) -> bool:
        """Block until no call of these priorities is queued or running, or `timeout` passes. True when idle."""
        end = None if timeout is None else time.monotonic() + timeout
        with self._cv:
            while (sum(1 for item in self._heap if item[0] in priorities and not item[3].cancelled())
                   + sum(self._running[p] for p in priorities)):
                left = None if end is None else end - time.monotonic()
                if left is not None and left <= 0:
                    return False
                self._cv.wait(left)
            return True

    def stats(self) -> dict:
        with self._cv:
            queued = {NAMES[p]: 0 for p in NAMES}
            for item in self._heap:
                if not item[3].cancelled():                 # (cancelled ones are skipped when their turn comes)
                    queued[NAMES[item[0]]] += 1
            return {"workers": self.workers,
                    "queued": queued,
                    "running": {NAMES[p]: n for p, n in self._running.items()},
                    "done": {NAMES[p]: n for p, n in self.done.items()},
                    "mean_wait_s": {NAMES[p]: round(self.waited[p] / self.done[p], 2) if self.done[p] else 0.0
                                    for p in NAMES},
                    "longest_wait_s": {NAMES[p]: round(v, 2) for p, v in self.longest.items()}}

    # ------------------------------------------------------------ workers

    def _allowed(self, priority: int) -> bool:
        """May a call of this priority start now? URGENT always; others not into the reserved workers, nor
        while held."""
        if priority == URGENT:
            return True
        if self.hold is not None and priority > self.hold:
            return False
        busy = sum(n for p, n in self._running.items() if p != URGENT)
        return busy < self.workers - self.reserve

    def _ready(self) -> bool:
        return any(self._allowed(item[0]) for item in self._heap)

    def _take(self) -> tuple:
        """The next call it may start: by priority, the long-waiting ones aged towards ROUTINE, then by when
        they came."""
        now = time.monotonic()
        def key(item):
            p, seq, queued_at = item[0], item[1], item[2]
            aged = p if p <= ROUTINE else max(ROUTINE, p - (now - queued_at) / AGE_S)
            return (aged, seq)
        if self._allowed(self._heap[0][0]) and (all(item[0] <= ROUTINE for item in self._heap)
                                                 or len(self._heap) == 1):
            return heapq.heappop(self._heap)             # (the common case: no ageing to weigh)
        i = min((k for k in range(len(self._heap)) if self._allowed(self._heap[k][0])),
                key=lambda k: key(self._heap[k]))
        item = self._heap[i]
        self._heap[i] = self._heap[-1]
        self._heap.pop()
        heapq.heapify(self._heap)
        return item

    def _work(self) -> None:
        while True:
            with self._cv:
                while not self._shutdown and not (self._heap and self._ready()):
                    self._cv.wait()
                if not self._heap:
                    return                                  # shut down and drained
                if not self._ready():                       # shutting down: drain what's left anyway
                    self.hold, self.reserve = None, 0
                priority, _, queued_at, f, fn, args, kwargs = self._take()
                if not f.set_running_or_notify_cancel():
                    continue
                waited = time.monotonic() - queued_at
                self.waited[priority] += waited
                self.longest[priority] = max(self.longest[priority], waited)
                self._running[priority] += 1
            try:
                f.set_result(fn(*args, **kwargs))
            except BaseException as e:                      # handed to whoever reads the future
                f.set_exception(e)
            finally:
                with self._cv:
                    self._running[priority] -= 1
                    self.done[priority] += 1
                    self._cv.notify_all()
