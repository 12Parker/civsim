"""A Mind turns an observation into one Action.

The Mind owns the inner life:
- drives (needs that drift), mood and arousal
- a remembered map: tiles seen, blocked tiles, where people were last seen
- episodic memory (recent + kept stores) that is condensed when it sleeps each night
- interests that drift with outcomes, and boredom from repetition

Backends (random, rules, Decisions API) decide what to do given that state.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from civsim.mind.drives import Drives
from civsim.mind.emotions import Feelings, appraise, feeling_multipliers, judged_promise, situation
from civsim.mind.experience import Habituation, Interests, encode_event
from civsim.mind.memory import Memory, MemoryStore
from civsim.mind.social import Relations
from civsim.protocol.geometry import grid_of
from civsim.protocol.actions import Action

POSITIVE = {"ate", "gathered", "crafted", "built", "trade_completed", "learned_recipe", "healed", "talked"}
NEGATIVE = {"action_rejected", "gather_failed", "starving", "trade_declined", "offer_expired"}
MOOD_SMOOTHING = 0.2
DEFAULT_DAY_LENGTH = 10
RECALL_K = 3
SEEN_CAP = 3000          # L4: tiles a mind remembers of the world (the realms are 786,432); small worlds never reach it


def _follow(mind) -> dict:
    from civsim.mind.goals import follow_through
    return follow_through(mind)


class MindBackend(Protocol):
    def decide(self, observation: dict, mind: "Mind") -> Action: ...


NEWS_NUDGE = 0.15        # N3: how far a day's news lifts curiosity or ambition


@dataclass
class Mind:
    person_id: str
    backend: MindBackend
    traits: list[str] = field(default_factory=list)
    drives: Drives = None
    mood: float = 0.5                   # 0 bad .. 1 good
    arousal: float = 0.3                # 0 calm .. 1 agitated
    visited: set = field(default_factory=set)
    seen: dict = field(default_factory=dict)     # (x, y) -> last observed tile dict
    blocked: set = field(default_factory=set)    # tiles we learned we can't enter
    seen_at: dict = field(default_factory=dict)  # L4: (x, y) -> turn last seen, for forgetting far places
    made: set = field(default_factory=set)       # recipes we've crafted/built
    taught: dict = field(default_factory=dict)   # person id -> recipes we've told them about
    people_seen: dict = field(default_factory=dict)  # person id -> (pos, turn) last seen
    names: dict = field(default_factory=dict)        # person id -> name
    task_counts: dict = field(default_factory=dict)  # drive/task name -> turns spent on it
    memory: MemoryStore = field(default_factory=MemoryStore)
    interests: Interests = field(default_factory=Interests)
    habituation: Habituation = field(default_factory=Habituation)
    relations: Relations = field(default_factory=Relations)
    shared: set = field(default_factory=set)         # (person id, resource) locations we've told them
    children: set = field(default_factory=set)
    last_proposal: tuple = (None, -100)              # (person id, turn) of my last family proposal
    recalled: list = field(default_factory=list)       # memories brought to mind this turn
    new_memories: list = field(default_factory=list)   # memories formed this turn
    last_sleep: dict = field(default_factory=dict)
    resources_found: set = field(default_factory=set)
    grid: object = None                              # the world's geometry, from observations
    _genes_applied: bool = False
    goal_name: str | None = None
    current_task: str | None = None
    last_action: Action | None = None
    debug: dict = field(default_factory=dict)        # backend-specific detail, logged each turn
    journal: list = field(default_factory=list)      # nightly entries: {"day", "turn", "text"}
    beliefs: list = field(default_factory=list)      # short statements the person holds, revised nightly
    intention: str = ""                              # what they mean to do tomorrow (from the journal)
    promises: list = field(default_factory=list)     # {"id", "by", "to", "text", "turn", "status"}
    requests: list = field(default_factory=list)     # asked of me: {"by", "items", "turn"}
    day_memories: list = field(default_factory=list)  # the day's memories, captured just before sleep
    bad_foods: set = field(default_factory=set)       # foods that made me sick: I won't eat them again
    good_foods: set = field(default_factory=set)      # foods that healed me
    can_cross: set = field(default_factory=set)       # terrains I can travel over now (raft, canoe)
    animals_seen: dict = field(default_factory=dict)  # species -> (pos, turn) where last seen
    handled: set = field(default_factory=set)         # materials I've ever gathered
    invention_hints: list = field(default_factory=list)  # qualities my failed inventions were missing
    tried_inventions: set = field(default_factory=set)   # material combinations already tried
    feelings: Feelings = field(default_factory=Feelings)  # emotions about something, with causes (P1)
    aspiration: str = ""                             # what they want from life, chosen by themselves (P2)
    aspirations: list = field(default_factory=list)  # earlier aspirations: {"day", "text"}
    projects: list = field(default_factory=list)     # goals over days: see civsim/mind/goals.py
    resolves: list = field(default_factory=list)     # nightly resolves and whether they were kept
    _next_project: int = 0
    values: dict = field(default_factory=dict)       # what matters to them, 0..1 each (P3, civsim/mind/beliefs.py)
    value_shifts: list = field(default_factory=list)  # reflection-driven changes, with reasons
    character: dict = field(default_factory=dict)    # P5: six numbers that drift (civsim/mind/character.py)
    character_seed: dict = field(default_factory=dict)
    belief_book: list = field(default_factory=list)   # beliefs with confidence, origin and history (P3)
    talks: dict = field(default_factory=dict)         # my conversations: open threads, past gists, beliefs told me (C1)
    dropped_beliefs: list = field(default_factory=list)
    creed: str = ""                                    # their outlook, in their words (P3)
    creeds: list = field(default_factory=list)         # earlier creeds: {"day", "text"}
    chapters: list = field(default_factory=list)       # their life story, a chapter a week (P4)
    _next_belief: int = 0
    last_belief_changes: list = field(default_factory=list)   # what changed in their beliefs last night, in words
    _now: int = 0

    def __setstate__(self, state: dict) -> None:
        """Checkpoints from older code lack newer fields: fill them with their defaults."""
        import dataclasses
        self.__dict__.update(state)
        for f in dataclasses.fields(self):
            if f.name not in self.__dict__:
                default = f.default_factory() if f.default_factory is not dataclasses.MISSING else f.default
                setattr(self, f.name, default)

    def __post_init__(self):
        if self.drives is None:
            self.drives = Drives(traits=list(self.traits))
        if self.grid is None:
            self.grid = grid_of({})

    # ------------------------------------------------------------ perception

    def perceive(self, obs: dict) -> None:
        """Update inner state from an observation, before deciding."""
        me = obs["self"]
        now = obs["turn"]
        self.grid = grid_of(obs)
        if me.get("genome") and not self._genes_applied:
            for d in self.drives.mult:
                self.drives.mult[d] = me["genome"].get(d, self.drives.mult[d])
            self._genes_applied = True
        self.names[me["id"]] = me["name"]
        self.can_cross = set(me.get("can_cross", []))
        for pid, trust in me.get("acquaintances", {}).items():     # people I already know at the start
            if pid not in self.relations.people:
                from civsim.mind.social import Relation
                self.relations.people[pid] = Relation(trust=trust, familiarity=1)
        pos = tuple(me["pos"])
        new_tiles = 0 if pos in self.visited else 1
        self.visited.add(pos)
        self.new_memories = []

        if self._night_fell(obs):
            self.sleep(now)

        for t in obs.get("visions", []):                    # far sight: distant land, seen once
            self.seen.setdefault(tuple(t["pos"]), t)
        if me.get("underground"):                          # T7: the cave has its own map
            cave = self.__dict__.setdefault("cave_seen", {})
            for t in obs["visible_tiles"]:
                cave[tuple(t["pos"])] = t
        seen_at = self.seen_at
        for t in ([] if me.get("underground") else obs["visible_tiles"]):
            tp = tuple(t["pos"])
            self.seen[tp] = t
            seen_at[tp] = now
            if not t.get("walkable", True):
                self.blocked.add(tp)
            for res, n in t.get("resources", {}).items():
                if n > 0 and res not in self.resources_found:
                    self.resources_found.add(res)
                    if now > 0:
                        self._remember(now, "found", f"I found {res} at {list(tp)}.", 0.45, 0.3, (res, "discovery"), me)
        for a in obs.get("animals_nearby", []):
            self.animals_seen[a["species"]] = (tuple(a["pos"]), now)
        for p in obs["people_nearby"]:
            if p["id"] not in self.names:
                self.names[p["id"]] = p["name"]
                if now > 0:
                    self._remember(now, "met", f"I met {p['name']}.", 0.5, 0.3, (p["id"],), me)
            self.people_seen[p["id"]] = (tuple(p["pos"]), now)

        events = obs.get("last_events", [])
        hunger_before = self.drives.values.get("hunger", 0.0)
        made_before = set(self.made)
        for e in events:
            if e["actor"] == self.person_id:
                if e["kind"] in ("crafted", "built"):
                    self.made.add(e["data"].get("item") or e["data"].get("type"))
                if e["kind"] == "action_rejected" and e["data"]["action"]["type"] == "move":
                    d = e["data"]["action"]["params"].get("dir")
                    grid = grid_of(obs)
                    if d in grid.dirs:
                        self.blocked.add(grid.step(pos, d))
            imp = encode_event(e, self.person_id, self.names, hunger_before, made_before)
            if imp:
                self._remember(now, imp.kind, imp.text, imp.salience, imp.valence, imp.tags, me)

        for e in events:
            sh = e["data"].get("shared") if e["kind"] == "talked" else None
            if sh and e["data"].get("to") == self.person_id:
                p = tuple(sh["pos"])
                known = self.seen.get(p)
                if known is None or known.get("hearsay"):
                    in_water = sh["resource"] in obs["catalog"].get("gathered_from_adjacent", [])
                    earlier = dict(known["resources"]) if known else {}       # keep tips already heard
                    self.seen[p] = {"pos": list(p), "terrain": "unknown",
                                    "resources": {**earlier, sh["resource"]: 1},
                                    "walkable": not in_water and (known or {}).get("walkable", True),
                                    "hearsay": e["actor"]}
            if e["kind"] == "talked" and e["actor"] == self.person_id and e["data"].get("topic"):
                self.taught.setdefault(e["data"]["to"], set()).add(e["data"]["topic"])
            if e["kind"] == "talked" and e["actor"] == self.person_id and e["data"].get("shared"):
                self.shared.add((e["data"]["to"], e["data"]["shared"]["resource"]))
        self.relations.update(events, self.person_id, now)
        from civsim.mind import conversation as C            # C1: my side of each conversation
        self.ended_talks = C.observe(self, obs)
        for e in events:                                     # K3: a belief carried by art waits for my reflection
            if e["kind"] == "art_seen" and e["actor"] == self.person_id and e["data"].get("belief"):
                C.book(self)["heard"] = (C.book(self)["heard"] + [{"from": e["data"]["by"], "text": e["data"]["belief"],
                                                                   "turn": now}])[-C.KEEP_HEARD:]
            if e["kind"] == "read" and e["actor"] == self.person_id and e["data"].get("first"):   # a book's words too
                C.book(self)["heard"] = (C.book(self)["heard"] + [{"from": e["data"]["by"], "text": e["data"]["text"][:200],
                                                                   "turn": now}])[-C.KEEP_HEARD:]
        for e in events:
            delta = C.trust_change(e, self.person_id)
            if delta:
                r = self.relations.get(e["actor"])
                r.trust = max(0.0, min(1.0, r.trust + delta))
        self._track_promises(events, now)
        self._appraise(obs, events, hunger_before, made_before, now)
        from civsim.mind import beliefs as B                # P3: values seeded from personality, moved by events
        if not self.values:
            self.values = B.seed_values(self.traits)
        for e in events:
            B.nudge_values(self, e)
        if "society" in obs["self"]:                     # P5-P6 (worlds with societies): character, ideas in talk
            from civsim.mind import character as CH
            CH.drift(self, events, now, obs["world"].get("day_length", 10))
            for e in events:
                d = e.get("data") or {}
                if e["kind"] == "talked" and d.get("to") == self.person_id and d.get("value") in self.values:
                    trust = self.relations.get(e["actor"]).trust if e["actor"] in self.relations.people else 0.5
                    v = self.values[d["value"]]              # (smaller steps near the top: no runaway)
                    step = B.EVENT_STEP * trust * (0.5 + CH.openness(self)) * (B.HIGH - v) / (B.HIGH - B.LOW)
                    self.values[d["value"]] = round(B._clamp(v + step), 3)
            if now % obs["world"].get("day_length", 10) == 0:   # each dawn, values settle back a little to the person's own
                own = B.seed_values(self.traits)
                for k in self.values:
                    self.values[k] = round(self.values[k] + 0.02 * (own.get(k, 0.5) - self.values[k]), 3)
        for e in events:
            if e["actor"] == self.person_id and e["kind"] == "sickened":
                self.bad_foods.add(e["data"]["item"])
            if e["actor"] == self.person_id and e["kind"] == "healed" and e["data"].get("by"):
                self.good_foods.add(e["data"]["by"])
        for e in events:
            if e["actor"] == self.person_id and e["kind"] == "gathered":
                self.handled.add(e["data"]["resource"])
            if (e["actor"] == self.person_id and e["kind"] == "action_rejected"
                    and e["data"]["action"]["type"] == "build" and "within" in e["data"]["error"]):
                self.made.add(e["data"]["action"]["params"].get("type"))    # one stands nearby: good enough
            if e["actor"] == self.person_id and e["kind"] == "invention_failed":
                self.tried_inventions.add(tuple(sorted(e["data"]["materials"])))
                if e["data"].get("hint"):
                    self.invention_hints = (list(e["data"]["hint"]) + self.invention_hints)[:4]
            if e["actor"] == self.person_id and e["kind"] == "invented":
                self.invention_hints = []
        for e in events:                                   # watching someone fall sick teaches too
            if e["kind"] == "sickened" and e["actor"] != self.person_id:
                self.bad_foods.add(e["data"]["item"])

        if self.last_action is not None:
            good = any(e["actor"] == self.person_id and e["kind"] in POSITIVE for e in events)
            self.habituation.record(self.last_action, good)

        self.interests.update(events, self.person_id, new_tiles)
        self.drives.extra = self.interests.drive_multipliers()
        self.drives.update(obs, new_tiles=new_tiles)
        if self.habituation.boredom > 0:
            from civsim.mind.experience import BOREDOM_CURIOSITY
            self.drives.values["curiosity"] = min(1.0, self.drives.values["curiosity"]
                                                  + BOREDOM_CURIOSITY * self.habituation.boredom)
        for e in events:
            if e["kind"] == "read_news" and e["actor"] == self.person_id:   # N3: news stirs the wish to go and to make
                from civsim.mind.emotions import NEWS_EXPLORING, NEWS_MAKING
                kinds = {i.get("kind") for i in e["data"].get("items") or []}
                for drive, which in (("curiosity", NEWS_EXPLORING), ("ambition", NEWS_MAKING)):
                    if kinds & which and drive in self.drives.values:
                        self.drives.values[drive] = min(1.0, self.drives.values[drive] + NEWS_NUDGE)
        for e in events:
            if e["kind"] == "born":
                self.names[e["data"]["child"]] = e["data"]["name"]
                if self.person_id in e["data"]["parents"]:
                    self.children.add(e["data"]["child"])
        self._update_feelings(obs)
        self.recalled = self.memory.recall(now, self._context(obs), k=RECALL_K)

    def _track_promises(self, events: list, now: int) -> None:
        me = self.person_id
        for e in events:
            d = e["data"]
            if e["kind"] == "talked" and d.get("promise") and me in (e["actor"], d.get("to")):
                self.promises.append({"id": len(self.promises) and self.promises[-1]["id"] + 1 or 1,
                                      "by": e["actor"], "to": d["to"], "text": d["promise"], "turn": now,
                                      "status": "open"})
            if e["kind"] == "talked" and d.get("request") and d.get("to") == me:
                self.requests.append({"by": e["actor"], "items": dict(d["request"]), "turn": now})
            if e["kind"] in ("gave", "trade_completed") and e["actor"] == me:
                to = d.get("to") if e["kind"] == "gave" else d.get("from")
                self.requests = [r for r in self.requests if r["by"] != to]   # answered
        self.requests = [r for r in self.requests if now - r["turn"] <= 40][-5:]
        self.promises = [p for p in self.promises if p["status"] == "open" or now - p["turn"] <= 100][-12:]

    def judge_promise(self, pid: int, kept: bool) -> None:
        """Called after the journal judges a promise made to me as kept or broken."""
        for p in self.promises:
            if p["id"] == pid and p["status"] == "open" and p["to"] == self.person_id:
                p["status"] = "kept" if kept else "broken"
                self.relations._bump(p["by"], "kept_promise" if kept else "broke_promise")
                self.feelings.feel(*judged_promise(kept, p["by"], p["text"], self.names), self._now)

    def _appraise(self, obs: dict, events: list, hunger_before: float, made_before: set, now: int) -> None:
        """Emotions about something (P1): old feelings fade, then what happened and how things stand stir new ones."""
        f = self.feelings
        if not f.mult:
            f.mult = feeling_multipliers(self.traits)
        self._now = now
        f.fade()
        trust = {pid: r.trust for pid, r in self.relations.people.items()}
        from civsim.mind.conversation import appraise as by_tone
        name = lambda pid: self.names.get(pid, pid)          # noqa: E731
        for e in events:
            for kind, about, cause, intensity in appraise(e, self.person_id, self.names, trust, hunger_before, made_before):
                f.feel(kind, about, cause, intensity, now)
            for kind, about, cause, intensity in by_tone(e, self.person_id, name):    # C1: how it was said
                f.feel(kind, about, cause, intensity, now)
        hunger = 1 - obs["self"]["satiety"] / max(1, obs["self"]["max_satiety"])
        for kind, about, cause, intensity in situation(obs, f, hunger, now):
            f.feel(kind, about, cause, intensity, now)

    def _remember(self, now: int, kind: str, text: str, salience: float, valence: float,
                  tags: tuple, me: dict) -> Memory | None:
        similar = self.memory.similar_recent(kind, tags)
        strength = salience * (0.6 + 0.6 * self.arousal) * self.habituation.novelty(similar)
        mem = self.memory.new(text, now, kind, strength, valence, tags)
        energy_frac = me["energy"] / me["max_energy"]
        if self.memory.add_recent(mem, now, energy_frac):
            self.new_memories.append(mem)
            return mem
        return None

    def _context(self, obs: dict) -> set[str]:
        ctx = {p["id"] for p in obs["people_nearby"]}
        for t in obs["visible_tiles"]:
            ctx.update(r for r, n in t.get("resources", {}).items() if n > 0)
        v = self.drives.values
        if v["hunger"] > 0.5:
            ctx.update({"food", "hunger"})
        if v["ambition"] > 0.5:
            ctx.update(obs["self"]["known_recipes"])
        if obs["offers_to_me"]:
            ctx.add("trade")
        return ctx

    def goal(self, obs: dict):
        """Current (sticky) goal recipe: (name, recipe, missing) or None."""
        from civsim.mind.social import pick_goal
        g = pick_goal(obs, self.made, self.goal_name)
        self.goal_name = g[0] if g else None
        return g

    def _night_fell(self, obs: dict) -> bool:
        day_length = obs.get("world", {}).get("day_length", DEFAULT_DAY_LENGTH)
        return obs["turn"] > 0 and obs["turn"] // day_length > self.memory.days

    def sleep(self, now: int) -> dict:
        today = sorted(self.memory.recent, key=lambda m: -m.strength)[:12]
        self.day_memories = [m.render() for m in sorted(today, key=lambda m: m.turn)]
        self.last_sleep = self.memory.sleep(now)
        self.forget_far()
        return self.last_sleep

    def forget_far(self, cap: int = SEEN_CAP) -> int:
        """L4: a mind's map of the world can't grow without end over a long life. Past `cap` tiles, forget the
        least recently seen (never a tile with a building on it), down to 90% of the cap; visits and known
        blockages are forgotten with them. Maps smaller than the cap (every small world) are untouched."""
        if len(self.seen) <= cap:
            return 0
        at = self.seen_at
        keep = {p for p, t in self.seen.items() if t.get("building")}
        drop = sorted((p for p in self.seen if p not in keep), key=lambda p: at.get(p, -1))
        drop = drop[:max(0, len(self.seen) - int(cap * 0.9))]
        for p in drop:
            del self.seen[p]
            at.pop(p, None)
        self.visited &= self.seen.keys()
        self.blocked &= self.seen.keys()
        for p in [p for p in at if p not in self.seen]:
            del at[p]
        return len(drop)

    def _update_feelings(self, obs: dict) -> None:
        events = [e for e in obs.get("last_events", []) if e["actor"] == self.person_id]
        outcome = sum(1 for e in events if e["kind"] in POSITIVE) - sum(1 for e in events if e["kind"] in NEGATIVE)
        need = sum(v for d, v in self.drives.values.items() if d != "kin") / (len(self.drives.values) - 1)
        target = max(0.0, min(1.0, 0.75 - need + 0.15 * outcome - 0.15 * self.habituation.boredom
                              + 0.25 * self.feelings.net()))      # what they feel colours the mood (P1)
        self.mood += MOOD_SMOOTHING * (target - self.mood)
        self.arousal = max(self.drives.values.values())

    # ------------------------------------------------------------ decision

    def decide(self, observation: dict) -> Action:
        self.perceive(observation)
        action = self.backend.decide(observation, self)
        self.last_action = action
        if self.current_task:
            self.task_counts[self.current_task] = self.task_counts.get(self.current_task, 0) + 1
        return action

    def state(self) -> dict:
        return {
            "drives": self.drives.to_dict(),
            "mood": round(self.mood, 3),
            "arousal": round(self.arousal, 3),
            "task": self.current_task,
            "goal": self.goal_name,
            "tiles_known": len(self.seen),
            "boredom": round(self.habituation.boredom, 2),
            "interests": self.interests.to_dict(),
            "relations": self.relations.to_dict(),
            "memory": self.memory.to_dict(),
            "recalled": [m.render() for m in self.recalled],
            **({"slept": self.last_sleep} if self.last_sleep and self.last_sleep.get("day") == self.memory.days
               and self.memory.days and not self.memory.recent[2:] else {}),
            **({"debug": self.debug} if self.debug else {}),
            **({"tier": "protagonist" if self.backend.voiced else "townsfolk"}
               if hasattr(getattr(self, "backend", None), "voiced") else {}),
            **({"journal": self.journal[-1]} if self.journal else {}),
            **({"emotions": self.feelings.to_list(self.names)} if self.feelings.active else {}),
            **({"aspiration": self.aspiration} if self.aspiration else {}),
            **({"projects": [dict(p) for p in self.projects[-8:]]} if self.projects else {}),
            **({"follow_through": _follow(self)} if self.resolves else {}),
            **({"values": dict(self.values)} if self.values else {}),
            **({"value_shifts": self.value_shifts[-4:]} if self.value_shifts else {}),
            **({"character": dict(self.character)} if self.character else {}),
            **({"belief_book": [{k: b[k] for k in ("id", "text", "confidence", "origin", "since_day", "changed_day")}
                                | ({"last": b["history"][-1]} if b["history"] else {}) for b in self.belief_book]}
               if self.belief_book else {}),
            **({"creed": self.creed, "creeds": self.creeds[-5:]} if self.creed else {}),
            **({"chapters": self.chapters[-6:]} if self.chapters else {}),
            **({"beliefs": list(self.beliefs)} if self.beliefs else {}),
            **({"intention": self.intention} if self.intention else {}),
            **({"promises": [p for p in self.promises if p["status"] == "open"]}
               if any(p["status"] == "open" for p in self.promises) else {}),
        }
