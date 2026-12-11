"""A mind a person at the screen controls (M27): play as someone in a live world.

Each turn it does what the player chose, if they chose; otherwise the person acts by habit (the rule
bot), the way slow model minds already do. The player picks from the same legal options the model minds
get, or talks in their own words; the world validates whatever arrives. The person keeps their memory,
feelings and relationships: only who decides changes. Picklable, so checkpoints work mid-game.
"""
from __future__ import annotations

from civsim.mind.backends.rule_bot import RuleBackend
from civsim.protocol.actions import Action


GOAL_TURNS = 80          # B3: give up walking to a build spot after this many turns


class HumanBackend:
    needs_options = False          # options are computed fresh when the player asks, not every turn

    def __init__(self, seed: int, previous=None):
        self.previous = previous   # the backend to give back when the player lets go
        self.habit = RuleBackend(seed)
        self.choice: Action | None = None
        self.stats = {"chosen": 0, "habit_turns": 0}

    def settle(self, *a, **k):            # checkpoints settle in-flight model requests; pass it on
        fn = getattr(self.previous, "settle", None)
        return fn(*a, **k) if fn else None

    def go_then(self, pos, action: Action, now: int, near: int = 0, to: str | None = None) -> None:
        """B3: walk to pos (turn by turn, by the habit's paths), then do the action there (or once within `near`
        tiles of it: next to someone, to talk)."""
        self.choice = None
        self.__dict__["goal"] = (tuple(pos), action, now, near, to or action.params.get("to"))

    def _path_step(self, obs: dict, mind, target, near: int, reason: str, reach: int = 30) -> Action | None:
        """The first step of a shortest way round walls and water to within `near` of target (the habit's greedy
        step gets stuck behind a house wall). None when there's no way within `reach` tiles, or we're there."""
        from collections import deque
        g, start = mind.grid, tuple(obs["self"]["pos"])
        if g.distance(start, target) <= near:
            return None
        self.habit._see_walls(obs, mind)
        first = {start: None}
        todo = deque([start])
        while todo:
            cur = todo.popleft()
            for d in g.dirs:
                nxt = g.step(cur, d)
                if nxt in first or g.distance(start, nxt) > reach or not self.habit._open(mind, cur, d):
                    continue
                first[nxt] = first[cur] or d
                if g.distance(nxt, target) <= near:
                    return Action("move", {"dir": first[nxt]}, reason=reason)
                todo.append(nxt)
        return None

    def choose(self, action: Action, count: int = 1, for_turns: int = 0, now: int = 0) -> None:
        self.choice = action
        self.__dict__["queue"] = [action] * max(0, min(20, count) - 1)   # B1: "make 5": the rest follow, turn by turn
        self.__dict__["repeat"] = (action, now + for_turns) if for_turns else None   # P3: "make for N hours"

    def plan_day(self, steps: list[dict]) -> None:
        """P3: a day's activities in order, each {type, params, hours}; each starts when the last has ended."""
        self.choice = None
        self.__dict__["queue"] = []
        self.__dict__["repeat"] = None
        self.__dict__["day"] = [dict(s) for s in steps][:12]

    def day_left(self) -> list[dict]:
        return list(self.__dict__.get("day") or [])

    def decide(self, obs: dict, mind) -> Action:
        goal = self.__dict__.get("goal")                 # B3: walk to a spot, then do something there
        if self.choice is None and goal is not None:
            pos, action, since = goal[:3]
            near, to = (goal[3], goal[4]) if len(goal) > 4 else (0, None)
            if near and to:                              # (they may have moved: follow them)
                pos = next((tuple(p["pos"]) for p in obs["people_nearby"] if p["id"] == to), pos)
            here = tuple(obs["self"]["pos"])
            if here == tuple(pos) or (near and any(p["id"] == to and p["distance"] <= near
                                                   for p in obs["people_nearby"])):
                self.__dict__["goal"] = None
                self.choice = action
            elif obs["turn"] - since > GOAL_TURNS:
                self.__dict__["goal"] = None
            else:
                step = self._path_step(obs, mind, tuple(pos), near, reason=f"walking there to {action.type}") \
                    or self.habit._step_toward(obs, mind, tuple(pos), reason=f"walking there to {action.type}")
                if step is not None:
                    mind.current_task = "player"
                    self.stats["chosen"] += 1
                    return step
                self.__dict__["goal"] = None             # no way there
        rep = self.__dict__.get("repeat")                # P3: keep making it until the hours are up
        if self.choice is None and rep is not None:
            if obs["turn"] < rep[1]:
                self.choice = Action(rep[0].type, dict(rep[0].params), reason=rep[0].reason)
            else:
                self.__dict__["repeat"] = None
        day = self.__dict__.get("day") or []
        if self.choice is None and day and not self.__dict__.get("queue"):
            s = day.pop(0)                               # P3: the next thing in the player's day
            params = dict(s.get("params") or {})
            if s.get("hours") and s["type"] not in ("eat", "set_routine"):
                params["hours"] = max(0.25, min(12.0, float(s["hours"])))
            self.choice = Action(s["type"], params, reason="the player's day")
        queue = self.__dict__.get("queue") or []
        if self.choice is None and queue:
            self.choice = Action(queue[0].type, dict(queue[0].params), reason=queue[0].reason)
            self.__dict__["queue"] = queue[1:]
        if self.choice is not None:
            action, self.choice = self.choice, None
            if obs["world"].get("time") and action.type in ("craft", "build") and "hours" not in action.params:
                action = Action(action.type, {**action.params, "hours": 12}, reason=action.reason)   # P3: until it's made
            self.stats["chosen"] += 1
            mind.current_task = "player"
            action.reason = action.reason or "the player's choice"
            return action
        chat = self.__dict__.get("chat")                 # in a conversation: stay and listen
        if chat and any(p["id"] == chat for p in obs["people_nearby"]):
            mind.current_task = "player"
            return Action("wait", reason="talking")
        self.stats["habit_turns"] += 1
        action = self.habit.decide(obs, mind)
        action.reason = f"on their own: {action.reason}"[:200]
        return action
