"""A world that runs on a clock: turns advance every `tick_seconds` of wall time, indefinitely.

The world is still turn-based underneath (so rule-bot runs stay reproducible from a seed); the
clock only decides when the next turn happens. Planner minds ask their model in background threads
and keep acting on their current plan, or by habit, while it thinks, so a slow model never stalls
the world. Choice backends (decisions, local) still ask once per turn and will stretch a tick.

Everything lives in one data directory:
    run.jsonl         light turn log (events every turn; minds and state every `log_full_every`)
    turn-*.ckpt       checkpoints every `checkpoint_every` turns, and on shutdown
"""
from __future__ import annotations

import gzip
import json
import os
import shutil
import queue
import threading
import time
from collections import deque
from pathlib import Path

from civsim.sim import checkpoint
from civsim.sim.log import TurnLogger, compact_state
from civsim.sim.replay import FrameBuilder
from civsim.sim.runner import llm_usage, step

LOG_NAME = "run.jsonl"
ROTATE_MB = 256        # L3: past this, the log is rotated at the next checkpoint (run-<turn>.jsonl.gz)
HISTORY_POINTS = 2000      # a whole run's charts fit in this many points; resolution halves as it grows


SLEEP_TICK = 0.25         # P3: seconds a turn while the player sleeps
DAY_ACTS = ("sleep", "rest", "gather", "tend", "study", "read", "lesson", "travel", "craft", "build", "project",
            "set_routine", "apprentice", "order", "fill")   # P3: with hours; P4: orders, apprentices

class History:
    """Society-level numbers over an entire run, at a resolution that coarsens as the run grows
    (every turn at first; then every 2, 4, 8, ... turns), so months of history stay small."""

    FIELDS = ("alive", "born", "died", "recipes", "buildings", "trades", "mood")

    def __init__(self):
        self.every = 1
        self.points: list[dict] = []
        self._acc: dict | None = None

    def add(self, world, events: list, minds: dict) -> None:
        living = [world.people[p] for p in world.living_ids()]
        moods = [m.mood for m in minds.values()]
        sample = {"turn": world.turn, "alive": len(living),
                  "born": sum(1 for e in events if e["kind"] == "born"),
                  "died": sum(1 for e in events if e["kind"] == "died"),
                  "recipes": round(sum(len(p.known_recipes) for p in living) / max(1, len(living)), 2),
                  "buildings": len(world.buildings),
                  "trades": sum(1 for e in events if e["kind"] == "trade_completed"),
                  "mood": round(sum(moods) / len(moods), 3) if moods else None}
        acc = self._acc
        if acc is None:
            self._acc = acc = dict(sample, n=0)
        else:                                    # counts add up; levels take the latest value
            for k in ("born", "died", "trades"):
                acc[k] += sample[k]
            for k in ("turn", "alive", "recipes", "buildings", "mood"):
                acc[k] = sample[k]
        acc["n"] += 1
        if acc["n"] >= self.every:
            acc.pop("n")
            self.points.append(acc)
            self._acc = None
            if len(self.points) > HISTORY_POINTS:
                self._halve()

    def _halve(self) -> None:
        merged = []
        for a, b in zip(self.points[::2], self.points[1::2]):
            merged.append(dict(b, born=a["born"] + b["born"], died=a["died"] + b["died"],
                               trades=a["trades"] + b["trades"]))
        if len(self.points) % 2:
            merged.append(self.points[-1])
        self.points = merged
        self.every *= 2

    def to_dict(self) -> dict:
        return {"every": self.every, "points": list(self.points)}


class _Recorder:
    """Stands in for a TurnLogger in `step()`: forwards to the file log and keeps a compact turn
    record (with per-turn tile changes) for the live frame builder."""
    light_every = 0

    def __init__(self, file_log: TurnLogger, tiles: dict):
        self.file_log = file_log
        self.tiles = tiles
        self.record = None

    def turn(self, turn, observations, actions, events, state_hash, minds=None, snapshot=None):
        self.file_log.turn(turn, observations, actions, events, state_hash, minds, snapshot)
        self.observations = observations             # the last turn's, for /inspect (not kept in frames)
        self.record = {"turn": turn, "events": events, "actions": actions, "minds": minds or {},
                       "state": compact_state(snapshot, self.tiles)}


AUTO_MIN_TICK = 1.0          # --tick auto: never faster than this, so the viewer can follow
CHAT_HOLD = 90.0             # seconds the clock waits for the player to answer in a conversation
CHAT_MIN_TICK = 0.4          # seconds between turns while a conversation moves along
CHAT_REACH = 12              # how far away someone can be for the player to go over and talk
AUTO_MAX_TICK = 15.0         # ... and never slower than this, waiting for minds that are still thinking


def parse_tick(value) -> tuple[bool, float]:
    """'auto' or 'auto:N' (N = the longest a turn waits for minds, in seconds), or a number of seconds per turn."""
    if isinstance(value, str) and value.strip().lower().startswith("auto"):
        _, _, ceiling = value.partition(":")
        return True, max(AUTO_MIN_TICK, min(3600.0, float(ceiling) if ceiling else AUTO_MAX_TICK))
    return False, max(0.0, min(3600.0, float(value)))


class LiveSim:
    def __init__(self, world, minds, backend, llm, data_dir: str | Path, tick_seconds: float = 2.0,
                 checkpoint_every: int = 200, keep: int = 5, workers: int = 2, log_full_every: int = 10,
                 buffer: int = 600, resumed_offset: int | None = None, history: History | None = None,
                 chronicle=None, gazette=None):
        self.world, self.minds, self.backend, self.llm = world, minds, backend, llm
        self.dir = Path(data_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.tick_auto, self.tick_seconds = parse_tick(tick_seconds)
        self.checkpoint_every, self.keep, self.buffer = checkpoint_every, keep, buffer
        self.lock = threading.RLock()
        self.paused = False
        self.note = ""                           # why the world stopped, if it did
        from civsim.sim.scheduler import Scheduler
        self.pool = Scheduler(workers)              # S3: every model call in this world, most urgent first
        self.last_tick = 0.0                        # how long the last turn took, waits included
        self.subscribers: set[queue.Queue] = set()
        self.started = time.time()
        self.session_turns = 0
        self.last_checkpoint: str | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.history = history or History()
        from civsim.sim.chronicle import Chronicle
        self.chronicle = chronicle or Chronicle(Path(data_dir) / "chronicle.jsonl")     # L8
        from civsim.sim.perf import Perf
        self.perf = Perf(Path(data_dir) / "perf.jsonl")                                   # what viewers and the sim cost
        from civsim.sim.gazette import Gazette
        self.gazette = gazette or Gazette(Path(data_dir) / "gazette.jsonl")               # N1: the daily paper
        self.player: str | None = None           # who the person at the screen plays (M27)
        self.player_wait = 0.0                   # seconds the clock waits for their choice (0 = don't wait)
        self.player_log: list[dict] = []         # what happened to them lately, in their own terms
        self.followed: str | None = None         # who the viewer follows (S5: they always have a voice)
        self.chat: str | None = None             # who the player is talking with (the clock waits on the talk)
        self.chat_lines: list[dict] = []         # what the two of them said, oldest first
        self._nudge = threading.Event()          # the player said something: don't wait out the tick
        from civsim.mind.backends.human import HumanBackend
        for pid, m in minds.items():             # resumed mid-game: the player's person is still theirs
            if isinstance(m.backend, HumanBackend) and world.people[pid].alive:
                self.player = pid

        log_path = self.dir / LOG_NAME
        appending = resumed_offset is not None and log_path.exists()
        if appending:                            # drop turns logged after the checkpoint we resumed from
            with log_path.open("r+b") as f:
                f.truncate(resumed_offset)
        self.log = TurnLogger(log_path, light_every=max(1, log_full_every), append=appending)
        snap = world.snapshot()
        backends = {pid: type(m.backend).__name__ for pid, m in minds.items()}
        if appending:
            self.log.seed_tiles(snap)
        else:
            self.log.header(world, backends)
        self._tiles = {f"{t['pos'][0]},{t['pos'][1]}": {"r": t["resources"], "b": t["building_id"]}
                       for t in snap["tiles"]}
        self.frames = FrameBuilder(world.spec, world.seed, snap, backends)
        self.frames.throttle = world.day_length                     # big slow layers once a day (perf)
        for pid, p in world.people.items():      # people born before a resume
            if pid not in self.frames.people:
                self.frames.add_person(pid, p.name, p.genome or None, getattr(p, "generation", 0),
                                       list(getattr(p, "parents", []) or []) or None, getattr(p, "looks", None))
        self.sent_people = len(self.frames.people)    # how many people viewers know of (sent again when it grows)
        self._attach()

    # ------------------------------------------------------------ turns

    def _attach(self) -> None:
        for m in self.minds.values():
            be = m.backend
            if hasattr(be, "go_async") and getattr(be, "pool", None) is None:
                be.go_async(self.pool, quick_wait=0.25 if self.tick_auto else min(0.25, self.tick_seconds / 4))

    def _pace_voices(self, attention) -> None:
        """Each dawn: fewer protagonists while the model can't keep up, more again when it can (down to 3, up to the
        number asked for). A run left for months shouldn't depend on choosing --protagonists just right."""
        if attention is None or not hasattr(self.pool, "stats") or self.world.turn % self.world.day_length:
            return
        k_max = attention.__dict__.setdefault("k_max", attention.k)
        q = self.pool.stats()["queued"]
        backlog, workers = q.get("urgent", 0) + q.get("routine", 0), getattr(self.pool, "workers", 4)
        if backlog > 8 * workers and attention.k > min(3, k_max):
            attention.k -= 1
        elif backlog < 2 * workers and attention.k < k_max:
            attention.k += 1

    def step_once(self) -> dict | None:
        with self.lock:
            attention = getattr(self.minds, "attention", None)
            self._pace_voices(attention)
            if attention is not None:
                attention.follow = {p for p in (self.player, self.followed) if p}
            rec = _Recorder(self.log, self._tiles)
            t_step = time.perf_counter()
            step(self.world, self.minds, rec)
            self.perf.note_step(time.perf_counter() - t_step)
            self._attach()                           # minds for anyone born this turn
            self.session_turns += 1
            if rec.record:
                self.history.add(self.world, rec.record["events"], self.minds)
                week = self.chronicle.add(self.world, rec.record["events"])           # L8: a week's history
                writer = next((m.backend.client for m in self.minds.values() if getattr(m.backend, "client", None)), None)
                if writer is not None and not getattr(self, "_chronicle_retried", False):
                    self._chronicle_retried = True       # passages lost to a restart are asked for again
                    from civsim.sim.scheduler import REFLECT as STORY   # (weekly: with the reflections, not behind them)
                    for e in [e for e in self.chronicle.entries[-4:] + getattr(self.chronicle, "eras", [])[-2:] if not e.get("text")]:
                        self.pool.submit_at(STORY, self.chronicle.write_up, e, writer)
                if week is not None and writer is not None:
                    from civsim.sim.scheduler import REFLECT as STORY   # (weekly: with the reflections, not behind them)
                    self.pool.submit_at(STORY, self.chronicle.write_up, week, writer)
                    eras = getattr(self.chronicle, "eras", [])
                    if eras and eras[-1]["weeks"][1] == week["week"]:
                        self.pool.submit_at(STORY, self.chronicle.write_up, eras[-1], writer)
                edition = self.gazette.add(self.world, rec.record["events"])       # N1: a day's paper
                if edition is not None and writer is not None and edition.get("lead"):
                    from civsim.sim.scheduler import STORY
                    self.pool.submit_at(STORY, self.gazette.write_up, edition, writer)
                self._note_for_player(rec.record["events"])
            if rec.record:                           # dev: what each person saw and did last turn (/inspect)
                self.last_turn = {"turn": rec.record["turn"], "observations": getattr(rec, "observations", {}),
                                  "actions": rec.record["actions"], "events": rec.record["events"]}
            self._pulse(rec.record["events"] if rec.record else [])
            frame = self.frames.add(rec.record) if rec.record else None
            self._trim()
            people_changed = frame is not None and len(self.frames.people) != getattr(self, "sent_people", -1)
            if people_changed:                     # someone new (born, or added any other way) since viewers last heard
                self.sent_people = len(self.frames.people)
            if self.checkpoint_every and self.world.turn % self.checkpoint_every == 0:
                self.save()
            if self.world.turn % 50 == 0:
                self.health()                          # logs warnings when they change
        if frame is not None:
            msg = {"frame": frame, "turns": self.world.turn, "series": self.frames.series_point(),
                   "history": self.history.points[-1] if self.history.points else None}
            if people_changed:
                msg["people"] = self.frames.people
            self._publish(msg)
        return frame

    def _trim(self) -> None:
        """Keep the last `buffer` frames in memory; fold dropped tile changes into the base state."""
        fb = self.frames
        extra = len(fb.frames) - self.buffer
        if extra <= 0:
            return
        dropped = fb.frames[:extra]
        for f in dropped:
            fb.initial["tiles"].update(f["tiles"])
        del fb.frames[:extra]
        fb.fold_into_head(dropped)                  # R1: the first frame keeps the layers that went unchanged
        s = fb.series
        for key in ("turn", "pop", "generation", "known"):
            del s[key][:extra]
        for g in s["genes"]:
            del s["genes"][g][:extra]

    # ------------------------------------------------------------ running on a clock

    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, name="world", daemon=True)
        self._thread.start()

    def _player_asleep(self) -> bool:
        """P3: while the person you play sleeps, the night goes by quickly (worlds with real days)."""
        p = self.world.people.get(self.player) if self.player else None
        return p is not None and p.alive and (p.__dict__.get("activity") or {}).get("action") == "sleep"

    def _loop(self) -> None:
        due = time.monotonic()
        while not self._stop.is_set():
            if self.paused:
                self._stop.wait(0.2)
                due = time.monotonic()
                continue
            self._wait_for_player()
            try:
                self.step_once()
            except Exception as e:                    # never let one bad turn kill a months-long run
                self.paused, self.note = True, f"paused after an error on turn {self.world.turn}: {e!r}"[:300]
                self._publish({"status": self.status()})
                continue
            if not self.world.living_ids():
                self.paused, self.note = True, "everyone has died"
                self.save()
                self._publish({"status": self.status()})
            if self.tick_auto:                        # S3: the next turn as soon as the minds have caught up
                started = due
                self.pool.wait_idle(timeout=max(0.0, started + self.tick_seconds - time.monotonic()))
                rest = started + AUTO_MIN_TICK - time.monotonic()
                if rest > 0:
                    self._stop.wait(rest)
                due = time.monotonic()
                self.last_tick = due - started
                continue
            if self.chat and self._chat_pace():       # talking: the clock follows the conversation
                due = time.monotonic()
                continue
            due += self.tick_seconds if not self._player_asleep() else min(self.tick_seconds, SLEEP_TICK)
            delay = due - time.monotonic()
            if delay > 0:
                self._stop.wait(delay)
            else:
                due = time.monotonic()                # running behind: don't try to catch up in a burst

    def _chat_partner_thinking(self) -> bool:
        """They're working out what to say to the player (not to someone else)."""
        m = self.minds.get(self.chat)
        f = getattr(m.backend, "_talk_future", None) if m is not None else None
        return f is not None and f[1] == self.player and not f[0].done()

    def _chat_live(self) -> bool:
        """Still talking: both alive and within reach of each other (or the player walking over)."""
        w, h = self.world, self._human()
        if h is None or self.chat not in w.people or not w.people[self.chat].alive:
            return False
        near = w.distance(w.people[self.player].pos, w.people[self.chat].pos) <= 1
        return near or h.__dict__.get("goal") is not None

    def _chat_pace(self) -> bool:
        """In a conversation the next turn comes when it's due: as soon as the player has said something, or the
        other person has their answer ready; while it's the player's turn to speak the clock waits for them (up to
        CHAT_HOLD seconds). Returns False when the conversation is over (the usual clock takes over)."""
        if not self._chat_live():
            self._end_chat()
            return False
        h = self._human()
        until = time.monotonic() + CHAT_HOLD
        self._nudge.clear()
        while not self._stop.is_set() and not self.paused and time.monotonic() < until:
            if h.choice is not None or h.__dict__.get("goal") is not None:
                self._stop.wait(CHAT_MIN_TICK)        # the player said something (or is walking over)
                return True
            if self._chat_partner_thinking():
                self._nudge.wait(0.1)
                continue
            last = self.chat_lines[-1] if self.chat_lines else None
            if last is not None and last["by"] == self.player:
                self._stop.wait(CHAT_MIN_TICK)        # their turn: a turn for them to hear it and think
                return True
            self._nudge.wait(0.25)                    # the player's turn to speak
            self._nudge.clear()
        return True

    def _end_chat(self) -> None:
        if self.chat:
            m = self.minds.get(self.chat)
            if m is not None and getattr(m.backend, "__dict__", None) is not None:
                m.backend.__dict__.pop("urgent_with", None)
        h = self._human()
        if h is not None:
            h.__dict__.pop("chat", None)
        self.chat = None
        if hasattr(self.pool, "set_hold"):
            self.pool.set_hold(None)                  # reflections and chapters go on again

    def _start_chat(self, h, other: str) -> None:
        if self.chat != other:
            self._end_chat()
            self.chat, self.chat_lines = other, []
        h.__dict__["chat"] = other
        be = self.minds[other].backend
        if hasattr(be, "go_async"):                   # model minds answer the player first, with the main model
            be.__dict__["urgent_with"] = self.player
        if hasattr(self.pool, "set_hold"):            # and the model server isn't busy with journals meanwhile
            from civsim.sim.scheduler import ROUTINE
            self.pool.set_hold(ROUTINE)

    def chat_view(self) -> dict:
        """GET /chat: the conversation the player is in."""
        with self.lock:
            if not self.chat or self.chat not in self.world.people:
                return {"with": None, "lines": []}
            p = self.world.people[self.chat]
            names = {self.player: self.world.people[self.player].name if self.player in self.world.people else "you",
                     self.chat: p.name}
            h = self._human()
            goal = h.__dict__.get("goal") if h is not None else None
            queued = (goal[1] if goal else None) or (h.choice if h is not None else None)
            pending = queued.params.get("message") if queued is not None and queued.type == "talk" else None
            return {"with": self.chat, "name": p.name, "turn": self.world.turn,
                    **({"pending": pending} if pending else {}), "walking": goal is not None,
                    "near": self.world.distance(self.world.people[self.player].pos, p.pos) <= 1,
                    "thinking": self._chat_partner_thinking(),
                    "lines": [{**ln, "name": names.get(ln["by"], ln["by"]), "mine": ln["by"] == self.player}
                              for ln in self.chat_lines]}

    def stop(self, save: bool = True) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=30)
        if save:
            self.save()
        self.log.close()
        self.pool.shutdown(wait=False, cancel_futures=True)

    # ------------------------------------------------------------ playing as a person (M27)

    def _human(self):
        m = self.minds.get(self.player) if self.player else None
        from civsim.mind.backends.human import HumanBackend
        return m.backend if m is not None and isinstance(m.backend, HumanBackend) else None

    def _wait_for_player(self) -> None:
        """With "wait for me" on, hold the clock (up to player_wait seconds) until the player has chosen."""
        h = self._human()
        if h is None or self.player_wait <= 0:
            return
        until = time.monotonic() + self.player_wait
        while h.choice is None and not self._stop.is_set() and not self.paused and time.monotonic() < until:
            self._stop.wait(0.1)

    def _note_for_player(self, events: list[dict]) -> None:
        if not self.player:
            return
        for e in events:                          # the conversation the player is in, line by line
            d = e["data"]
            if e["kind"] == "talked" and self.chat and {e["actor"], d.get("to")} == {self.player, self.chat}:
                self.chat_lines.append({"turn": e["turn"], "by": e["actor"], "text": d.get("message") or "",
                                        "tone": d.get("tone") or "friendly",
                                        **({"taught": d["taught"]} if d.get("taught") else {}),
                                        **({"end": True} if d.get("end") else {})})
                del self.chat_lines[:-60]
        from civsim.mind.llm.prompt import describe_event
        names = {pid: p.name for pid, p in self.world.people.items()}
        for e in events:
            if self.player in (e["actor"], *e["involves"]) and e["kind"] not in ("moved", "rested"):
                text = describe_event(e, self.player, names)
                if text:
                    self.player_log.append({"turn": e["turn"], "kind": e["kind"], "text": text})
        del self.player_log[:-30]

    def _play(self, cmd: dict) -> None:
        from civsim.mind.backends.human import HumanBackend
        from civsim.protocol.actions import MAX_MESSAGE_LEN, Action
        from civsim.protocol.legal import legal_actions
        if not isinstance(cmd, dict):
            raise ValueError("play must be an object")
        if "as" in cmd:
            pid = cmd["as"]
            if pid not in self.world.people or not self.world.people[pid].alive:
                raise ValueError(f"no living person '{pid}'")
            self._play({"release": True})
            m = self.minds[pid]
            m.backend = HumanBackend(seed=self.world.seed * 7919 + len(self.world.people), previous=m.backend)
            self.player, self.player_log = pid, []
            return
        if "be" in cmd:                                       # be yourself: a newcomer from outside, played at once
            b = cmd["be"] if isinstance(cmd["be"], dict) else {"name": cmd["be"]}
            god = {"do": "arrive", "name": b.get("name"), **({"pos": b["pos"]} if b.get("pos") else {})}
            err, event = self.world.intervene(god)
            if err:
                raise ValueError(err)
            pid = event["actor"]
            self.minds[pid] = self.minds.spawn(self.world, pid)
            p = self.world.people[pid]
            self.frames.add_person(pid, p.name, p.genome or None, 0, None, getattr(p, "looks", None))
            self._publish({"god": event, "people": self.frames.people})
            self.sent_people = len(self.frames.people)
            self._play({"as": pid})
            return {"ok": True, "as": pid, "name": p.name, "pos": list(p.pos)}
        h = self._human()
        if cmd.get("release"):
            self._end_chat()
            if h is not None:
                self.minds[self.player].backend = h.previous or h.habit
                self._attach()
            self.player, self.player_log = None, []
            return
        if "wait" in cmd:
            self.player_wait = max(0.0, min(120.0, float(cmd["wait"])))
            return
        if h is None:
            raise ValueError("you aren't playing anyone")
        if not self.world.people[self.player].alive:
            raise ValueError("the person you played has died")
        if "choose" in cmd:
            options = {o.key: o for o in legal_actions(self.world, self.player)}
            if cmd["choose"] not in options:
                raise ValueError(f"'{cmd['choose']}' isn't something you can do now")
            h.choose(Action(options[cmd["choose"]].action.type, dict(options[cmd["choose"]].action.params),
                            reason="the player's choice"))
        elif "build" in cmd or "check" in cmd:               # M33: build mode (a piece in a slot, or "would it hold?")
            return self._play_build(h, cmd.get("build") or cmd.get("check"), only_check="check" in cmd)
        elif "craft" in cmd or "make" in cmd or "design" in cmd:     # B1: the crafting book
            me, w = self.world.people[self.player], self.world
            if "craft" in cmd:
                name = str(cmd["craft"])
                r = w.recipes.get(name)
                if r is None:
                    raise ValueError(f"there's no recipe called '{name}'")
                params = {"item": name} if r.kind == "item" else {"type": name}
                if cmd.get("material"):
                    params["material"] = str(cmd["material"])
                action = Action("craft" if r.kind == "item" else "build", params, reason="the player's crafting")
            elif "make" in cmd:
                action = Action("make", {"design": str(cmd["make"])}, reason="the player's crafting")
            else:
                d = cmd["design"] if isinstance(cmd["design"], dict) else {}
                action = Action("design", {k: d[k] for k in ("materials", "form", "name", "description", "traits")
                                           if k in d}, reason="the player's invention")
            err = w.validate(me, action)
            if err:
                raise ValueError(err)
            hours = cmd.get("hours")                         # P3: "make for N hours"
            if hours and action.type == "craft" and w.spec.get("clock"):
                from civsim.world import clock
                h.choose(action, 1, for_turns=clock.turns(w, max(0.25, min(12.0, float(hours)))), now=w.turn)
                return {"ok": True, "doing": action.type, "hours": float(hours)}
            h.choose(action, int(cmd.get("count", 1)) if action.type != "design" else 1)
            return {"ok": True, "doing": action.type}
        elif "day" in cmd:                                    # P3: plan your day: activities in order, with hours
            if not self.world.spec.get("clock"):
                raise ValueError("this world has no clock: plan turn by turn")
            steps = cmd["day"] if isinstance(cmd["day"], list) else []
            allowed = set(DAY_ACTS) | {"eat", "talk", "wait"}
            out = []
            for s in steps[:12]:
                if not isinstance(s, dict) or s.get("type") not in allowed:
                    raise ValueError("each step of a day is {type, params, hours}; types: " + ", ".join(sorted(allowed)))
                hrs = s.get("hours")
                if hrs is not None and (not isinstance(hrs, (int, float)) or isinstance(hrs, bool) or hrs <= 0):
                    raise ValueError("hours must be a positive number")
                out.append({"type": s["type"], "params": dict(s.get("params") or {}), **({"hours": hrs} if hrs else {})})
            h.plan_day(out)
            me = self.world.people[self.player]
            a = me.__dict__.get("activity")
            if out and a and not str(a.get("reason", "")).startswith("the player"):   # habit's work gives way
                from civsim.world import activities
                activities.end(self.world, me, "interrupted", "the player planned the day")
            return {"ok": True, "day": len(out)}
        elif "build_at" in cmd or "check_at" in cmd:          # B3: build where you point in walk view
            return self._play_build_at(h, cmd.get("build_at") or cmd.get("check_at"), only_check="check_at" in cmd)
        elif "act" in cmd:                                    # B2: the inventory panel (hold, drop, eat)
            a = cmd["act"] if isinstance(cmd["act"], dict) else {}
            allowed = ("equip", "drop", "eat") + (DAY_ACTS if self.world.spec.get("clock") else ())
            if a.get("type") not in allowed:
                raise ValueError("act takes " + ", ".join(allowed))
            action = Action(a["type"], dict(a.get("params") or {}), reason="the player's choice")
            err = self.world.validate(self.world.people[self.player], action)
            if err:
                raise ValueError(err)
            h.choose(action)
            return {"ok": True, "doing": action.type}
        elif "chat" in cmd:                                   # open a conversation (walking over if need be)
            other = str((cmd["chat"] or {}).get("with") if isinstance(cmd["chat"], dict) else cmd["chat"])
            w = self.world
            if other not in w.people or not w.people[other].alive or other == self.player:
                raise ValueError("there's nobody like that to talk to")
            me = w.people[self.player]
            if w.distance(me.pos, w.people[other].pos) > CHAT_REACH:
                raise ValueError(f"{w.people[other].name} is too far away: go closer first")
            if w.distance(me.pos, w.people[other].pos) > 1:
                h.go_then(w.people[other].pos, Action("wait", {}, reason="going over to talk"), w.turn, near=1, to=other)
            self._start_chat(h, other)
            self._nudge.set()
            return self.chat_view()
        elif "chat_end" in cmd:
            self._end_chat()
            return {"ok": True}
        elif "say" in cmd:
            say = cmd["say"] if isinstance(cmd["say"], dict) else {}
            params = {"to": say.get("to"), "message": str(say.get("message", ""))[:MAX_MESSAGE_LEN]}
            if not params["message"].strip():
                raise ValueError("say something")
            if say.get("end"):
                params["end"] = True
            action = Action("talk", params, reason="the player's words")
            w = self.world
            other = w.people.get(params["to"])
            if other is not None and other.alive and 1 < w.distance(w.people[self.player].pos, other.pos) <= CHAT_REACH:
                h.go_then(other.pos, action, w.turn, near=1)    # walk over, then say it
            else:
                err = w.validate(w.people[self.player], action)
                if err:
                    raise ValueError(err)
                h.choose(action)
            if other is not None:
                self._start_chat(h, params["to"])
                if say.get("end"):
                    h.__dict__.pop("chat", None)
            self._nudge.set()
        else:
            raise ValueError("play takes as, be, chat, chat_end, choose, say, craft, make, design, act, build_at, "
                             "check_at, wait or release")

    def _play_build_at(self, h, b, only_check: bool) -> dict:
        """B3: a building (recipe) or a monument (blueprint) at a tile: would it go there (check), or go there and
        build it. The world checks it as if the person stood there; the person walks there first if they don't."""
        import copy
        from civsim.protocol.actions import Action
        w, me = self.world, self.world.people[self.player]
        if not isinstance(b, dict) or not isinstance(b.get("pos"), (list, tuple)) or len(b["pos"]) != 2:
            raise ValueError("build_at needs a pos and a type or a blueprint")
        pos = (int(b["pos"][0]), int(b["pos"][1]))
        if b.get("blueprint"):
            params = {"blueprint": str(b["blueprint"])}
            for k in ("dedication", "inscription", "material"):
                if b.get(k):
                    params[k] = str(b[k])[:120]
            action = Action("found", params, reason="the player's building")
        else:
            params = {"type": str(b.get("type", ""))}
            if b.get("material"):
                params["material"] = str(b["material"])
            action = Action("build", params, reason="the player's building")
        if not w.in_bounds(pos) or not w.walkable(pos):
            err = "you can't build there"
        else:
            there = copy.copy(me)                         # the same person, standing on that tile
            there.pos = pos
            err = w.validate(there, action)
        if only_check:
            return {"ok": err is None, "error": err}
        if err:
            raise ValueError(err)
        if tuple(me.pos) == pos:
            h.choose(action)
            return {"ok": True, "doing": action.type}
        h.go_then(pos, action, w.turn)
        return {"ok": True, "doing": "walking", "to": list(pos)}

    def _play_build(self, h, b, only_check: bool) -> dict:
        """M33: place a piece the player picked (shaping the part first if they only carry its material), or just say
        whether it could stand there. b: {shape, material, slot ("wall_e", "centre"...), level, where ("here" or a dir)}."""
        from civsim.protocol.actions import Action
        from civsim.world import build
        if not isinstance(b, dict) or not build.enabled(self.world):
            raise ValueError("there's no building grid in this world")
        me, w = self.world.people[self.player], self.world
        shape, material = str(b.get("shape", "")), str(b.get("material", ""))
        where = b.get("where") or "here"
        pos = me.pos if where == "here" else (w.grid.step(me.pos, where) if where in w.grid.dirs else None)
        if pos is None or not w.in_bounds(pos) or shape not in w.shapes:
            raise ValueError("pick a shape you can make, and a slot on your tile or the next one")
        slot = f"{b.get('slot')}@{int(b.get('level', 0))}"
        err = build.place_error(w, pos, slot, material, w.shapes[shape])
        if only_check:
            return {"ok": err is None, "error": err}
        if err:
            raise ValueError(err)
        part = f"{material}_{shape}"
        if me.count(part):
            action = Action("place", {"part": part, "slot": b.get("slot"), "level": int(b.get("level", 0)), "where": where},
                            reason="the player's building")
        else:
            action = Action("shape", {"shape": shape, "material": material}, reason="the player's building: the part first")
        err = w.validate(me, action)
        if err:
            raise ValueError(err)
        h.choose(action)
        return {"ok": True, "doing": action.type}

    def craft_book(self) -> dict:
        """B1: the crafting book of the person the player plays."""
        from civsim.sim import craftbook
        with self.lock:
            if not self.player or not self.world.people[self.player].alive:
                return {"error": "you aren't playing anyone"}
            return json.loads(json.dumps(craftbook.book(self.world, self.player, self.minds.get(self.player))))

    def player_view(self) -> dict:
        """What the player sees: their person, what they can do right now, and what happened to them."""
        from civsim.protocol.legal import legal_actions
        with self.lock:
            out = {"player": self.player, "wait": self.player_wait, "turn": self.world.turn}
            if self.player and not self.world.people[self.player].alive:
                out["dead"] = True
                out["log"] = list(self.player_log[-12:])
                return out
            h = self._human()
            if h is None:
                return out
            p = self.world.people[self.player]
            out["person"] = {"id": p.id, "name": p.name, "alive": p.alive, "pos": list(p.pos),
                             "satiety": p.satiety, "health": p.health, "energy": p.energy,
                             "inventory": dict(sorted(p.inventory.items())), "known": sorted(p.known_recipes),
                             **({"held": dict(p.__dict__["held"])} if p.__dict__.get("held") else {}),
                             **({"hands": True} if self.world.spec.get("equip") else {})}
            out["chosen"] = h.choice.to_dict() if h.choice else None
            if self.world.spec.get("clock"):                  # P3: the day: routine, what's queued, what's under way
                obs = self.world.observe(self.player, with_options=False)
                me = obs["self"]
                from civsim.world import clock
                out["day"] = {"queued": h.day_left(), "doing": p.__dict__.get("activity"),
                              "clock": clock.hhmm(clock.hour(self.world)),
                              "near": [{"id": q["id"], "name": q["name"], "trade": q.get("trade"),
                                        "distance": q["distance"]} for q in obs.get("people_nearby", [])
                                       if q["distance"] <= 3][:8],
                              **{k: me[k] for k in ("routine", "projects", "orders", "master", "skills", "trade")
                                 if k in me}}
            out["stats"] = dict(h.stats)
            out["log"] = list(self.player_log[-12:])
            if p.alive:
                out["options"] = [{"key": o.key, "type": o.action.type, "text": o.description}
                                  for o in legal_actions(self.world, self.player)]
                out["nearby"] = [{"id": q.id, "name": q.name} for q in self.world.people.values()
                                 if q.alive and q.id != p.id and self.world.distance(q.pos, p.pos) <= 1]
                from civsim.world import build
                if build.enabled(self.world):                # M33: what build mode offers
                    out["build"] = {"levels": build.levels(self.world), "dirs": list(self.world.grid.dirs),
                                    "shapes": {n: {"from": dict(sh.sources), "fits": list(sh.fits)}
                                               for n, sh in sorted(self.world.shapes.items()) if sh.fits}}
            return json.loads(json.dumps(out))

    @property
    def shots(self):
        """Screenshot tests' pictures, by run (dev; civsim/sim/shots.py). Made on first use, not checkpointed."""
        if "_shots" not in self.__dict__:
            from civsim.sim.shots import ShotStore
            self._shots = ShotStore()
        return self._shots

    def tech_view(self) -> dict:
        """T6: the tree and what each people knows (GET /tech, the tech page)."""
        from civsim.world import tech
        with self.lock:
            return tech.page(self.world)

    def inspect(self, pid: str) -> dict | None:
        """Everything about one person for the debug tab and the console: their state, what they saw and did last
        turn and why, their mind's state and their backend's working state (plan, task, counters)."""
        from civsim.sim.inspector import inspect_person
        with self.lock:
            return inspect_person(self.world, self.minds, pid, getattr(self, "last_turn", None))

    def control(self, cmd: dict) -> dict:
        result = None
        if cmd.get("measure"):                       # the next viewer report runs "measure each part" (/perf)
            self.perf.ask_measure()
        if "play" in cmd:
            with self.lock:
                result = self._play(cmd["play"])
        if "god" in cmd:                             # god mode (M26): checked by the world like an action
            with self.lock:
                err, event = self.world.intervene(cmd["god"])
            if err:
                raise ValueError(err)
            self._publish({"god": event})
        if cmd.get("reload_data"):                    # dev: the world file's recipes, items, body... (hotdata)
            path = getattr(self, "world_path", None)
            if not path:
                raise ValueError("no world file to reload from: start the server with --world")
            from civsim.world import hotdata
            with self.lock:
                result = {"reloaded": hotdata.reload(self.world, path)}
        if cmd.get("step") and self.paused:          # one turn while paused
            self.step_once()
        if "paused" in cmd:
            self.paused = bool(cmd["paused"])
            if not self.paused:
                self.note = ""
        if "tick_seconds" in cmd:
            self.tick_auto, self.tick_seconds = parse_tick(cmd["tick_seconds"])
        if "follow" in cmd:                          # S5: the viewer's focus
            pid = cmd["follow"]
            self.followed = pid if isinstance(pid, str) and pid in self.world.people else None
        if cmd.get("checkpoint"):
            self.save()
        status = self.status()
        self._publish({"status": status})
        return {**status, **({"play_result": result} if result is not None else {})}

    # ------------------------------------------------------------ persistence

    def rotate_log(self) -> Path | None:
        """L3: move a big run.jsonl aside as run-<turn>.jsonl, gzip it in the background, and start a new log with
        a header at this turn (so each piece replays on its own). Called at a checkpoint, before it's written."""
        path = self.dir / LOG_NAME
        if not path.exists() or path.stat().st_size < getattr(self, "rotate_bytes", ROTATE_MB * 1_000_000):
            return None
        self.log.close()
        old = self.dir / f"run-{self.world.turn:09d}.jsonl"
        os.replace(path, old)
        self.log = TurnLogger(path, light_every=self.log.light_every)
        self.log.header(self.world, {pid: type(m.backend).__name__ for pid, m in self.minds.items()})

        def pack():
            with old.open("rb") as src, gzip.open(old.with_suffix(".jsonl.gz.tmp"), "wb", compresslevel=6) as dst:
                shutil.copyfileobj(src, dst, 1 << 20)
            os.replace(old.with_suffix(".jsonl.gz.tmp"), old.with_suffix(".jsonl.gz"))
            old.unlink(missing_ok=True)
        threading.Thread(target=pack, name="log-gzip", daemon=True).start()
        return old

    def save(self) -> str:
        with self.lock:
            self.rotate_log()
            self.log.flush()
            offset = (self.dir / LOG_NAME).stat().st_size
            path = checkpoint.save(checkpoint.checkpoint_path(self.dir, self.world.turn), self.world, self.minds,
                                   self.backend, self.llm, extra={"log_offset": offset, "history": self.history,
                                                                      "chronicle": self.chronicle,
                                                                      "gazette": self.gazette})
            checkpoint.prune(self.dir, self.keep)
            self.last_checkpoint = path.name
            return path.name

    # ------------------------------------------------------------ for viewers

    def init_payload(self) -> dict:
        with self.lock:
            out = self.frames.result()
            out["meta"]["turns"] = self.world.turn
            out["meta"]["live"] = True
            out["status"] = self.status()
            out["history"] = self.history.to_dict()
            return json.loads(json.dumps(out))         # a copy, safe to serialise outside the lock

    def chunks_view(self) -> dict:
        """W6: how the world is split into chunks, which are asleep (W3) and which hold built tiles (W5)."""
        from civsim.world import dormancy
        with self.lock:
            w = self.world
            size = int((w.spec.get("chunks") or {}).get("size", 32))
            built = sorted(w.tiles.chunks) if w._lazy else []
            return {"size": size, "cols": (w.width + size - 1) // size, "rows": (w.height + size - 1) // size,
                    "dormant": dormancy.enabled(w), "asleep": [list(c) for c in dormancy.asleep(w)],
                    "built": [list(c) for c in built], "held_animals": dormancy.sleeping_counts(w),
                    "turn": w.turn}

    def chunk_view(self, cx: int, cy: int) -> dict | None:
        """W6: one chunk's terrain and the current state of its tiles, read without building anything."""
        from civsim.world import dormancy
        with self.lock:
            w = self.world
            size = int((w.spec.get("chunks") or {}).get("size", 32))
            x0, y0 = cx * size, cy * size
            if cx < 0 or cy < 0 or x0 >= w.width or y0 >= w.height:
                return None
            x1, y1 = min(w.width, x0 + size), min(w.height, y0 + size)
            get = w.tiles.view if w._lazy else w.tiles.__getitem__
            tiles = {}
            for y in range(y0, y1):
                for x in range(x0, x1):
                    t = get((x, y))
                    tiles[f"{x},{y}"] = {"r": {k: v for k, v in t.resources.items() if v > 0}, "b": t.building_id}
            elev = w.spec.get("elevation")
            return {"cx": cx, "cy": cy, "size": size, "x0": x0, "y0": y0, "turn": w.turn,
                    "map": [w.spec["map"][y][x0:x1] for y in range(y0, y1)],
                    "elevation": [elev[y][x0:x1] for y in range(y0, y1)] if elev else None,
                    "asleep": bool(dormancy.enabled(w) and dormancy._state(w)[(cx, cy)]["asleep"] is not None),
                    "tiles": tiles}

    def status(self) -> dict:
        usage = llm_usage(self.minds) or {}
        thinking = sum(1 for m in self.minds.values() if getattr(m.backend, "_future", None) is not None)
        habit = sum(getattr(m.backend, "stats", {}).get("habit_turns", 0) for m in self.minds.values())
        elapsed = max(1e-9, time.time() - self.started)
        return {"turn": self.world.turn, "paused": self.paused, "note": self.note,
                "tick_seconds": self.tick_seconds, "tick_auto": self.tick_auto,
                "last_tick_s": round(self.last_tick, 2), "queue": self.pool.stats(),
                "alive": len(self.world.living_ids()),
                "turns_per_minute": round(self.session_turns / elapsed * 60, 1),
                "uptime_s": round(elapsed), "thinking": thinking, "habit_turns": habit,
                "model_calls": usage.get("calls", 0), "model_fallbacks": usage.get("fallbacks", 0),
                "last_checkpoint": self.last_checkpoint, "viewers": len(self.subscribers),
                "interventions": getattr(self.world, "interventions", 0),
                "player": self.player, "player_wait": self.player_wait,
                **({"attention": self.minds.attention.to_dict({pid: p.name for pid, p in self.world.people.items()})}
                   if getattr(self.minds, "attention", None) is not None else {})}

    # ------------------------------------------------------------ L3: health, for a run left alone for months

    def _pulse(self, events: list) -> None:
        """One sample per turn for /health: time, turn, alive, deaths, model calls and fallbacks."""
        if not hasattr(self, "pulses"):
            self.pulses, self.deaths, self.peak_alive = deque(maxlen=4000), 0, 0
        self.deaths += sum(1 for e in events if e.get("kind") == "died")
        alive = len(self.world.living_ids())
        self.peak_alive = max(self.peak_alive, alive)
        usage = llm_usage(self.minds) or {}
        self.pulses.append((time.time(), self.world.turn, alive, self.deaths,
                            usage.get("calls", 0), usage.get("fallbacks", 0)))

    def health(self) -> dict:
        """What someone checking on a long run wants to know, and warnings when something looks wrong."""
        now, pulses = time.time(), list(getattr(self, "pulses", []))
        last = pulses[-1] if pulses else (self.started, self.world.turn, len(self.world.living_ids()), 0, 0, 0)
        hour = [p for p in pulses if now - p[0] <= 3600]
        day_turns = self.world.day_length
        day = [p for p in pulses if self.world.turn - p[1] <= day_turns]
        recent = pulses[-100:]
        calls = recent[-1][4] - recent[0][4] if len(recent) > 1 else 0
        fails = recent[-1][5] - recent[0][5] if len(recent) > 1 else 0
        disk = shutil.disk_usage(self.dir)
        data_mb = sum(f.stat().st_size for f in self.dir.iterdir() if f.is_file()) / 1e6
        ckpt_turn = int(self.last_checkpoint[len(checkpoint.PREFIX):-5]) if self.last_checkpoint else None
        out = {"turn": self.world.turn, "paused": self.paused, "alive": last[2], "peak_alive": getattr(self, "peak_alive", last[2]),
               "turns_last_hour": (hour[-1][1] - hour[0][1]) if len(hour) > 1 else 0,
               "deaths_last_day": (day[-1][3] - day[0][3]) if len(day) > 1 else 0,
               "model_calls_recent": calls, "model_fallbacks_recent": fails,
               "seconds_since_turn": round(now - last[0]), "last_checkpoint": self.last_checkpoint,
               "turns_since_checkpoint": self.world.turn - ckpt_turn if ckpt_turn is not None else None,
               "disk_free_gb": round(disk.free / 1e9, 1), "data_mb": round(data_mb, 1)}
        warn = []
        if not self.paused and not self.tick_auto and out["seconds_since_turn"] > max(120, 10 * (self.tick_seconds or 0)):
            warn.append(f"no turn for {out['seconds_since_turn']} s")
        if calls >= 10 and fails / calls > 0.5:
            warn.append(f"the model failed {fails} of its last {calls} calls (rule bots are standing in)")
        if out["peak_alive"] >= 10 and out["alive"] < out["peak_alive"] * 0.5:
            warn.append(f"population fell to {out['alive']} from a peak of {out['peak_alive']}")
        if out["alive"] == 0:
            warn.append("everyone has died")
        if out["disk_free_gb"] < 2:
            warn.append(f"only {out['disk_free_gb']} GB of disk left")
        if self.checkpoint_every and out["turns_since_checkpoint"] is not None and out["turns_since_checkpoint"] > 2 * self.checkpoint_every:
            warn.append(f"no checkpoint for {out['turns_since_checkpoint']} turns")
        backends = set(self.backend.values()) if isinstance(self.backend, dict) else {self.backend}
        if backends & {"local", "planner"} and self.llm is not None:   # do the local models fit in memory?
            from civsim.sim import modelfit
            if now - self.__dict__.get("_fit_at", 0) > modelfit.CHECK_SECONDS:
                self._fit, self._fit_at = modelfit.check(self.llm), now
            warn += self.__dict__.get("_fit", [])
        out["warnings"], out["ok"] = warn, not warn
        if warn != getattr(self, "_warned", []):          # say so in the server's log when it changes
            self._warned = warn
            print(f"[health] turn {self.world.turn}: " + ("; ".join(warn) if warn else "ok again"), flush=True)
        return out

    def digest(self, hours: float = 12) -> dict:
        """What happened while you were away: the chronicle's lines in the last `hours`, the numbers then and now,
        the passages written, and how the run held up (for someone checking on a run in the morning)."""
        since = time.time() - hours * 3600
        pulses = [p for p in list(getattr(self, "pulses", [])) if p[0] >= since]
        first = pulses[0] if pulses else None
        news = [n for n in self.chronicle.news_after(0, self.chronicle.NEWS) if n["t"] >= since]
        kinds: dict = {}
        for n in news:
            kinds[n["kind"]] = kinds.get(n["kind"], 0) + 1
        passages = [{"week": e.get("week"), "era": e.get("era"), "text": e["text"]}
                    for e in self.chronicle.entries + getattr(self.chronicle, "eras", [])
                    if e.get("text") and first and e.get("turn", e.get("to_day", 0) * self.world.day_length) >= first[1]]
        alive = len(self.world.living_ids())
        deaths = (pulses[-1][3] - first[3]) if len(pulses) > 1 else 0
        h = self.health()
        return {"hours": hours, "from_turn": first[1] if first else self.world.turn, "to_turn": self.world.turn,
                "turns": self.world.turn - first[1] if first else 0,
                "alive": {"then": first[2] if first else alive, "now": alive},
                "born": max(0, alive - (first[2] if first else alive) + deaths), "died": deaths,
                "model_calls": (pulses[-1][4] - first[4]) if len(pulses) > 1 else 0,
                "model_fallbacks": (pulses[-1][5] - first[5]) if len(pulses) > 1 else 0,
                "happened": kinds, "lines": [n["text"] for n in news][-80:], "passages": passages[-8:],
                "health": {"ok": h["ok"], "warnings": h["warnings"]}}

    def subscribe(self) -> queue.Queue:
        q: queue.Queue = queue.Queue(maxsize=200)
        self.subscribers.add(q)
        return q

    def unsubscribe(self, q: queue.Queue) -> None:
        self.subscribers.discard(q)

    def _publish(self, msg: dict) -> None:
        data = json.dumps(msg, separators=(",", ":"))
        if "frame" in msg and hasattr(self, "perf"):
            self.perf.note_frame(len(data))
        for q in list(self.subscribers):
            try:
                q.put_nowait(data)
            except queue.Full:                         # a stalled viewer: drop it, it can reconnect
                self.subscribers.discard(q)
