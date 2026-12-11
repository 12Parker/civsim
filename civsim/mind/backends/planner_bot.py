"""Planner backend: a generative model writes its own multi-step plan; this carries it out.

The model is not limited to a menu. It composes steps from a small verb vocabulary with free
parameters (go anywhere, trade any bundle, say anything; see `llm/plan_prompt.py`). Each turn the
current step turns into one concrete action, using rule-bot pathfinding for walking. The world still
validates everything; failures are fed back to the model when it next plans.

The model is asked again only when something calls for it: the plan ran out, a step failed or an
action was rejected, someone spoke to or traded with this person, a need became urgent, or the plan
got old. So a plan costs one call per several turns instead of one per turn.

Two reflexes need no model: rest when energy is 0 (nothing else is possible) and eat when starving
with food in hand. Any model failure falls back to the rule bot for that turn.
"""
from __future__ import annotations

import math
import random
import re
from collections import Counter, deque
from dataclasses import dataclass, field

from civsim.mind import conversation as conv
from civsim.mind.backends.decisions_bot import DecisionsBackend
from civsim.mind.backends.rule_bot import RuleBackend
from civsim.mind.llm.plan_prompt import (JOURNAL_SCHEMA, JOURNAL_SYSTEM, plan_schema, plan_system,
                                         build_journal_prompt, build_plan_prompt, describe_step,
                                         normalize_steps, parse_qty, read_journal)
from civsim.mind.llm.talker import TemplateTalker
from civsim.protocol.actions import TALK_RANGE, Action
from civsim.protocol.geometry import grid_of
from civsim.protocol.trade import OFFER_RANGE

MAX_PLAN_AGE = 20          # turns before a plan is reconsidered anyway (10 hours in worlds with real days)
HOURLY = {"gather", "craft", "build", "study", "tend", "lesson", "read", "rest", "project"}   # M2: actions a step can give hours
DEFAULT_HOURS = {"gather": 1.5, "study": 2, "craft": 6, "build": 6, "tend": 2, "lesson": 1, "read": 1, "rest": 1, "project": 2}


def _verb_action(verb: str) -> str:
    return {"tend": "tend", "lesson": "lesson", "project": "project"}.get(verb, verb)
STEP_TURN_LIMIT = 25       # a single step that takes longer than this has failed
HUNGRY_SATIETY = 3         # at or below this, a plan without food in it is reconsidered
TIRED_ENERGY = 1
FEELING_BLEND = 0.3
ASYNC_RETRY_DELAY = 5      # turns to wait before asking again after a failed background request
ONE_SHOT = {"craft", "build", "douse", "shape", "place", "take", "talk", "give", "offer_trade", "respond_trade", "start_family", "invent", "drop", "cast", "name", "descend", "claim", "design", "make", "found", "art", "perform", "shape_land", "attune", "burn", "write", "shelve", "propose_custom", "support_custom", "post"}
# hunt is multi-turn: stalk, strike until the animal is down (meat in hand) or gone
MAX_JOURNAL = 30           # entries kept per person
PACE_REST_UNTIL = 8        # rest to this energy rather than work down to exhaustion


@dataclass
class Plan:
    text: str
    thought: str
    steps: list[dict]
    made_turn: int
    reason: str
    i: int = 0
    state: dict = field(default_factory=dict)      # scratch for the current step
    done: list[str] = field(default_factory=list)
    fetch_for: tuple | None = None                 # (index of a make step, its item) after fetching materials

    @property
    def current(self) -> dict | None:
        return self.steps[self.i] if self.i < len(self.steps) else None

    def advance(self) -> None:
        self.done.append(describe_step(self.steps[self.i]))
        self.i += 1
        self.state = {}

    def remaining(self) -> list[dict]:
        return self.steps[self.i:]


def in_a_rut(plans: list[str], window: int = 6, times: int = 4):
    """(plan, count) when one plan (case and punctuation aside) is most of the day's recent plans, else None."""
    import re
    from collections import Counter
    recent = [re.sub(r"[^a-z ]", "", p.lower()).strip() for p in plans[-window:]]
    if len(recent) < times:
        return None
    text, n = Counter(recent).most_common(1)[0]
    if n < times:
        return None
    return next(p for p in reversed(plans[-window:]) if re.sub(r"[^a-z ]", "", p.lower()).strip() == text), n


MAX_REPAIRS, REPAIR_EXPLORE_TURNS = 2, 20
AHEAD_MIN_TURNS = 4            # A2: a last step this long (an hour of 15-minute turns) is worth planning past     # A1: mends a plan may take before the model is asked; a search's length
PARTY_STRAY = 10        # H2: a voiced hero this far from the leader catches up before going on with the plan

class PlannerBackend:
    needs_options = True       # option descriptions are shown as hints, not as the only choices

    def __init__(self, seed: int, client, talker=None, max_plan_age: int = MAX_PLAN_AGE, max_tokens: int = 400,
                 small_client=None, voiced: bool = True):
        self.rng = random.Random(seed)
        self.client = client
        self.small_client = small_client       # S4: routine replans; `client` keeps the moments that matter
        self.voiced = voiced                   # S5: False = townsfolk: a weekly reflection (L9), days by a goal-directed rule bot
        self.townbot = None
        self._talk_future = None               # C1: (future, who, turn asked) for my next line in a conversation
        self._opening = None                   # C1: (who, why) townsfolk going over to talk
        self.talker = talker or TemplateTalker(seed)
        self.fallback = RuleBackend(seed)
        self.nav = self.fallback               # pathfinding and map helpers
        self.max_plan_age = max_plan_age
        self.max_tokens = max_tokens
        self.plan: Plan | None = None
        self.history: deque[str] = deque(maxlen=3)
        self.stats = Counter()
        self.replan_reasons = Counter()
        self.day_plans: list[str] = []            # what they set out to do since last night (P2)
        self.recent: deque[str] = deque(maxlen=4)
        self._acting = "?"
        self.pending_reason: str | None = None
        self.pool = None                       # set by go_async() in live worlds
        self.quick_wait = 0.0
        self._future = None
        self._asked: tuple = (None, 0)
        self._missed: list[str] = []
        self._retry_at = 0
        self._journal_day = 0
        self._journal_future = None
        self._chapter_future = None
        self.journaling = True

    def __setstate__(self, state: dict) -> None:
        """Older checkpoints lack newer attributes: fill in defaults."""
        defaults = {"pool": None, "quick_wait": 0.0, "_future": None, "_asked": (None, 0), "_missed": [],
                    "_retry_at": 0, "_journal_day": 0, "_journal_future": None, "journaling": True, "day_plans": [],
                    "_chapter_future": None, "small_client": None, "voiced": True, "townbot": None,
                    "_talk_future": None, "_opening": None,
                    "pending_reason": None, "_acting": "?"}
        self.__dict__.update({**defaults, **state})

    # ------------------------------------------------------------ main

    def decide(self, obs: dict, mind) -> Action:
        self._journal(obs, mind)
        self._collect_chapter(mind)
        self._after_talks(obs, mind)
        line = self._converse(obs, mind)                # C1: a conversation in progress comes first
        if line is not None:
            return line
        if obs["self"].get("underground"):              # T7: below, they go by habit until they come up
            action = self.fallback.decide(obs, mind)
            action.reason = f"in the cave: {action.reason}"[:200]
            return action
        P = obs["self"].get("party")                    # H2: a hero who strays far from the leader catches up
        if P and not P["you_lead"]:
            lead = next((c for c in P["companions"] if c["id"] == P["leader"]), None)
            if lead and lead["distance"] > PARTY_STRAY and obs["self"]["energy"] >= 3:
                step = self.fallback._step_toward(obs, mind, tuple(lead["pos"]), reason=f"catching up with {lead['name']}")
                if step is not None:
                    return step
        if not self.voiced:
            return self._by_day(obs, mind)
        if self.pool is not None:
            return self._decide_async(obs, mind)
        reflex = self._reflex(obs, mind)
        if reflex:
            self.stats["reflexes"] += 1
            return self._finish(reflex, mind, obs, step="reflex")
        between = self._between_plans(obs, mind)
        if between is not None:
            return between

        reason = self._replan_reason(obs, mind)
        for _ in range(2):                         # at most one extra plan when a step fails at once
            if reason:
                try:
                    self._replan(obs, mind, reason)
                except Exception as e:             # network, bad JSON, empty plan
                    return self._fall_back(obs, mind, e)
            if self.plan is not None and self._urgent(obs):   # the plan ignores an urgent need: instinct
                self.stats["instinct_turns"] += 1
                action = self.fallback.decide(obs, mind)
                action.reason = f"instinct: {action.reason}"[:200]
                return action
            action, failure = self._run_steps(obs, mind)
            if action is not None:
                return self._finish(action, mind, obs)
            if failure is None:                        # M2: finished early in its part of the day: habit till the next
                between = self._between_plans(obs, mind)
                if between is not None:
                    return between
            reason = failure or f"You finished your plan ({self.plan.text}).{self._repair_note()}"
        self.pending_reason = reason              # tell the model next turn, with the plan still in view
        if self.plan is not None:
            self.plan.i = len(self.plan.steps)
        return self._fall_back(obs, mind, RuntimeError(reason))

    # ------------------------------------------------------------ thinking in the background (live worlds)

    # ------------------------------------------------------------ S5: voiced by day, or townsfolk

    def voice(self, on: bool) -> None:
        """Promote (on) to a protagonist who plans in their own words by day, or demote to townsfolk, who keep
        their nightly reflection (beliefs, values, creed, projects) and live by a rule bot steered by them."""
        if on == self.voiced:
            return
        self.voiced = on
        if self._future is not None:
            self._future.cancel()                             # (a plan for a life they've left behind)
        self.plan, self._future, self._missed = None, None, []
        self.pending_reason = "Get your bearings: you've been going about your days by habit." if on else None
        self.stats["promotions" if on else "demotions"] += 1

    # ------------------------------------------------------------ C1: conversations, a line at a time

    def _line_client(self):
        return self.client if self.voiced or self.small_client is None else self.small_client

    def _converse(self, obs: dict, mind) -> Action | None:
        """Answer someone waiting for me, wait while I think of what to say or while they answer, or open a
        conversation a townsperson came over for. None when there's no conversation to be in."""
        names = {p["id"]: p["name"] for p in obs["people_nearby"]} | dict(mind.names)
        me = obs["self"]
        if me["satiety"] <= 1 or me["energy"] <= 0:              # needs come first
            if self._talk_future is not None:
                self._talk_future[0].cancel()                 # (a line nobody will say: don't spend the model on it)
            self._talk_future, self._opening = None, None
            return None
        near = {p["id"] for p in obs["people_nearby"] if p["distance"] <= conv.TALK_RANGE}
        if self._talk_future is not None:
            future, other, asked = self._talk_future
            if not future.done():
                patience = TALK_PATIENCE * (5 if other == self.__dict__.get("urgent_with") else 1)
                if obs["turn"] - asked > patience or other not in near:
                    future.cancel()                           # (still queued: it would take a model slot for nothing)
                    self._talk_future = None
                    conv.close(mind, other)
                    return None
                return Action("wait", reason=f"thinking what to say to {names.get(other, other)}")
            self._talk_future = None
            return self._line(future, obs, mind, other, near, names)
        other, opening = conv.my_turn(mind, obs), None
        if other is None and self._opening is not None:
            (other, opening), self._opening = self._opening, None
            if other not in near:
                return None
        if other is None:
            pid = conv.listening_to(mind, obs)
            if pid:
                return Action("wait", reason=f"listening to {names.get(pid, pid)}")
            vip = self.__dict__.get("urgent_with")          # someone at the screen is talking with me: I stay
            if vip and any(p["id"] == vip and p["distance"] <= conv.TALK_RANGE for p in obs["people_nearby"]):
                return Action("wait", reason=f"talking with {names.get(vip, vip)}")
            return None
        prompt = conv.build_prompt(obs, mind, other, opening)
        vip = other == self.__dict__.get("urgent_with")     # the player is talking to me: answer first, in full voice
        client = self.client if vip else self._line_client()
        if self.pool is None:
            from concurrent.futures import Future
            f = Future()
            try:
                f.set_result(client.complete_json(conv.SYSTEM, prompt, conv.SCHEMA, max_tokens=LINE_TOKENS))
            except Exception as e:
                f.set_exception(e)
            return self._line(f, obs, mind, other, near, names)
        future = self._submit(URGENT if self.voiced or vip else ROUTINE, client.complete_json, conv.SYSTEM, prompt,
                              conv.SCHEMA, max_tokens=LINE_TOKENS)
        if self.quick_wait:
            try:
                future.result(timeout=self.quick_wait)
                return self._line(future, obs, mind, other, near, names)
            except Exception:
                pass
        self._talk_future = (future, other, obs["turn"])
        return Action("wait", reason=f"thinking what to say to {names.get(other, other)}")

    def _line(self, future, obs, mind, other, near, names) -> Action | None:
        try:
            params = conv.read(future.result(), obs, mind, other)
        except Exception as e:
            self.stats["talk_errors"] += 1
            mind.debug = {"talk_error": str(e)[:200]}
            conv.close(mind, other)
            return None
        if other not in near:
            return None
        self.stats["lines"] += 1
        return Action("talk", params, reason=f"talking with {names.get(other, other)}")

    def _after_talks(self, obs, mind) -> None:
        """A protagonist rethinks the day once a conversation is over (not after every line, as before)."""
        ended = getattr(mind, "ended_talks", None) or []
        if not ended or not self.voiced:
            return
        names = dict(mind.names)
        bits = []
        for pid in ended:
            past = conv.book(mind)["past"].get(pid) or []
            if past and past[-1]["turn"] <= obs["turn"]:
                bits.append(f"{names.get(pid, pid)} ({past[-1]['gist']})")
        if bits and not self.pending_reason:
            self.pending_reason = "You finished talking with " + "; ".join(bits)[:300] + "."

    def _journal_client(self):
        """Protagonists reflect with the main model; townsfolk with the small one when there is one (S5)."""
        return self.client if self.voiced or self.small_client is None else self.small_client

    def _by_day(self, obs: dict, mind) -> Action:
        if self.townbot is None:
            from civsim.mind.backends.goal_bot import GoalRuleBackend
            self.townbot = GoalRuleBackend(self.rng.randrange(1 << 30))
        self.stats["townsfolk_turns"] += 1
        action = self.townbot.decide(obs, mind)
        if action.type == "talk" and action.params.get("to"):      # C1: say it in their own words instead
            other = action.params["to"]
            if conv.since_last(mind, other, obs["turn"]) >= OPEN_COOLDOWN:
                topic = action.params.get("topic")
                self._opening = (other, f"you came to teach them how to make a {topic}" if topic
                                 else action.reason or "to see how they are")
                line = self._converse(obs, mind)
                if line is not None:
                    return line
        action.reason = f"by day: {action.reason}"[:200]
        mind.debug = {"plan": None, "thought": None, "step": None, "tier": "townsfolk"}
        return action

    def go_async(self, pool, quick_wait: float = 0.0) -> None:
        """Ask the model in a background thread (`pool` is a concurrent.futures executor). The person
        keeps following their current plan, or acts by habit (the rule bot), while the model thinks;
        the new plan takes over on the first turn after it arrives. All mind state is still only
        changed on the world's thread. A reply that comes within `quick_wait` seconds is used at once."""
        self.pool = pool
        self.quick_wait = quick_wait

    def _decide_async(self, obs: dict, mind) -> Action:
        turn = obs["turn"]
        if self.__dict__.get("_ahead") and self._future is not None and self._future.done():
            self._ahead = False                        # A2: a plan asked for ahead has come
            p = self.plan
            last_running = p is not None and p.i == len(p.steps) - 1 and p.state.get("lasting")
            if last_running and not self.pending_reason and not self._missed:
                p.advance()                            # the last step was carried on by the world: it's done
                self.stats["ahead_used"] += 1
            else:                                      # something happened since: ask afresh
                self._future = None
                self.stats["ahead_dropped"] += 1
        if self._future is not None and self._future.done():
            future, (reason, asked) = self._future, self._asked
            self._future = None
            try:
                self._install(future.result(), asked, reason, mind)
                self.stats["think_turns"] += turn - asked
            except Exception as e:
                self.stats["fallbacks"] += 1
                self._retry_at = turn + ASYNC_RETRY_DELAY
                mind.debug = {"fallback": str(e)[:200]}
                self.pending_reason = self.pending_reason or reason
            if self._missed and self._future is None:
                self.pending_reason = " ".join(dict.fromkeys(self._missed))
                self._missed = []

        reflex = self._reflex(obs, mind)
        if reflex:
            self.stats["reflexes"] += 1
            return self._finish(reflex, mind, obs, step="reflex")
        between = self._between_plans(obs, mind) if self._future is None else None
        if between is not None:
            return between

        if self._future is None and turn >= self._retry_at:
            reason = self._replan_reason(obs, mind)
            if reason:
                self._ask(obs, mind, reason)
                self._take_quick_reply(turn, mind)
        elif self._future is not None:
            missed = self._replan_reason(obs, mind)
            if missed and _reason_kind(missed) in ("whisper", "rejected", "spoken_to", "trade", "family", "gift", "invention", "attacked"):
                self._missed.append(missed)            # tell the model once it's free

        urgent = self.plan is not None and self._urgent(obs)
        if self.plan is not None and self.plan.current is not None and not urgent:
            action, failure = self._run_steps(obs, mind)
            if action is not None:
                self._ask_ahead(obs, mind, action)
                return self._finish(action, mind, obs)
            if failure:
                if self._future is None and turn >= self._retry_at:
                    self._ask(obs, mind, failure)
                    if self._take_quick_reply(turn, mind):
                        action, _ = self._run_steps(obs, mind)
                        if action is not None:
                            return self._finish(action, mind, obs)
                else:
                    self.pending_reason = failure

        self.stats["habit_turns"] += 1                 # nothing planned yet: act by habit meanwhile
        action = self.fallback.decide(obs, mind)
        action.reason = f"thinking; by habit: {action.reason}"[:200]
        mind.debug = {"plan": self.plan.text if self.plan else None, "step": "habit (thinking)",
                      "thought": self.plan.thought if self.plan else None, "why": self._asked[0] if self._future else None}
        return action

    def _ask_ahead(self, obs: dict, mind, action: Action) -> None:
        """A2 of docs/research-ideas.md (after ScaleSim's invocation distance): the last step of a plan has gone to
        the world for an hour or more; we know when the plan will run out, so the next plan is asked for now, at a
        low priority, in the model's idle time. It is used when the step ends if nothing has happened since."""
        p, t = self.plan, obs["world"].get("time")
        hours = (action.params or {}).get("hours")
        if (self._future is not None or not t or not hours or p is None or p.i != len(p.steps) - 1
                or not p.state.get("lasting") or self.pending_reason or self._missed
                or hours * 60 / max(1, t["minutes_per_turn"]) < AHEAD_MIN_TURNS):
            return
        self._ask(obs, mind, f"You're about to finish your plan ({p.text}), {describe_step(p.steps[-1])} taking "
                             f"you about {hours:g} hours more. Plan what comes after.", priority=REFLECT)
        self._ahead = True
        self.stats["ahead_asked"] += 1

    def _urgent(self, obs: dict) -> bool:
        """A body need the current plan doesn't cover, or a predator right next to you: survive by
        habit (the rule bot flees or eats) instead of carrying on with the plan."""
        me, rest = obs["self"], self.plan.remaining()
        pos = tuple(me["pos"])
        if any((t.get("building") or {}).get("burning") and _dist(obs, pos, tuple(t["pos"])) <= 1
               for t in obs["visible_tiles"]) and not any(s["do"] == "douse" for s in rest[:1]):
            return True
        if any(a.get("danger") and a["distance"] <= 1 for a in obs.get("animals_nearby", [])) \
                and not any(s["do"] == "hunt" for s in rest[:1]):
            return True
        return ((me["satiety"] <= HUNGRY_SATIETY and not any(self._is_food_step(s, obs) for s in rest))
                or (me["energy"] <= TIRED_ENERGY and not any(s["do"] == "rest" for s in rest)))

    def _plan_client(self, reason: str):
        """S4: the small model for routine replans (a plan finished, a new morning, a plan grown old); the main one
        for a first plan, for problems to solve and for anything that happened between people."""
        if self.small_client is None or _reason_kind(reason) in BIG_MOMENTS:
            return self.client
        self.stats["small_calls"] += 1
        return self.small_client

    def _ask(self, obs: dict, mind, reason: str, priority: int | None = None) -> None:
        mind.__dict__["plan_block"] = self._block(obs)
        rut = in_a_rut(self.day_plans)
        if rut:                                        # L4: a mind going round in circles gets a nudge
            reason = (f"{reason} You have set out to \"{rut[0]}\" {rut[1]} times today. Do something different "
                      f"now: go somewhere new, see someone, make or learn something.")
        prompt = build_plan_prompt(obs, mind, self.plan, reason, list(self.history))
        self._asked = (reason, obs["turn"])
        urgent = _reason_kind(reason) in BIG_MOMENTS
        self._future = self._submit(priority if priority is not None else URGENT if urgent else ROUTINE,
                                    self._plan_client(reason).complete_json,
                                    plan_system(obs), prompt, plan_schema(obs), max_tokens=self.max_tokens)

    def _submit(self, priority: int, fn, *args, **kwargs):
        """A pool with priorities (civsim.sim.scheduler, S3) takes the most urgent call first; a plain one doesn't."""
        at = getattr(self.pool, "submit_at", None)
        return at(priority, fn, *args, **kwargs) if at else self.pool.submit(fn, *args, **kwargs)

    def _take_quick_reply(self, turn: int, mind) -> bool:
        """Wait up to `quick_wait` for the reply just asked for; install it if it arrives."""
        if not self.quick_wait or self._future is None:
            return False
        try:
            reply = self._future.result(timeout=self.quick_wait)
        except TimeoutError:
            return False
        except Exception:
            return False                       # handled as a failure on the next turn
        reason, asked = self._asked
        self._future = None
        try:
            self._install(reply, asked, reason, mind)
            return True
        except Exception as e:
            self.stats["fallbacks"] += 1
            self._retry_at = turn + ASYNC_RETRY_DELAY
            mind.debug = {"fallback": str(e)[:200]}
            return False

    def settle(self) -> None:
        """Before a checkpoint: nothing to do; an in-flight request is re-asked after loading."""

    def __getstate__(self):
        state = dict(self.__dict__)
        if state.get("_future") is not None:
            state["pending_reason"] = state.get("pending_reason") or state["_asked"][0]
        if state.get("_journal_future") is not None:
            state["_journal_day"] -= 1                   # write tonight's journal again after loading
        state["_future"], state["pool"], state["_journal_future"] = None, None, None
        if state.get("_ahead"):                          # A2: a plan asked ahead is just asked again when needed
            state["_ahead"] = False
            if state.get("pending_reason") == state["_asked"][0]:
                state["pending_reason"] = None
        state["_chapter_future"] = None                   # a chapter in flight is asked for again after loading
        state["_talk_future"] = None                      # C1: a line in flight is asked for again on my next turn
        return state

    # ------------------------------------------------------------ the nightly journal

    def _journal(self, obs: dict, mind) -> None:
        """After each night's sleep, the model writes a journal entry, revises beliefs, sets an
        intention for the day and judges promises made to this person. In live worlds this runs in
        the background like planning; a new plan is asked for once the intention is set."""
        if not self.journaling:
            return
        f = self._journal_future
        if f is not None and f.done():
            self._journal_future = None
            try:
                self._install_journal(f.result(), obs, mind)
            except Exception:
                self.stats["journal_errors"] += 1
        day = mind.memory.days
        if day <= self._journal_day or self._journal_future is not None:
            return
        self._journal_day = day
        offset = sum(map(ord, str(getattr(mind, "person_id", ""))))  # staggered: not all townsfolk on one night
        if not getattr(self, "voiced", True) and (day + offset) % UNVOICED_JOURNAL_DAYS:
            return                                     # L9: only protagonists write every night (72 a night was a
                                                       # backlog the model could never clear); others once a week
        prompt = build_journal_prompt(obs, mind)
        if self.pool is not None:
            self._journal_future = self._submit(REFLECT, self._journal_client().complete_json, JOURNAL_SYSTEM, prompt,
                                                    JOURNAL_SCHEMA, max_tokens=800)
            return
        try:
            self._install_journal(self._journal_client().complete_json(JOURNAL_SYSTEM, prompt, JOURNAL_SCHEMA, max_tokens=800),
                                  obs, mind)
        except Exception:
            self.stats["journal_errors"] += 1

    def _install_journal(self, reply, obs: dict, mind) -> None:
        j = read_journal(reply)
        mind.journal.append({"day": mind.memory.days, "turn": obs["turn"], "text": j["entry"]})
        del mind.journal[:-MAX_JOURNAL]
        from civsim.mind import beliefs as B             # P3: beliefs change by small edits, not wholesale
        if j["belief_changes"]:
            mind.last_belief_changes = B.apply_belief_changes(mind, j["belief_changes"], mind.memory.days)
        elif j["beliefs"] and not mind.belief_book:     # an older-style reply: a plain list starts the book
            B.seed_from_list(mind, j["beliefs"], mind.memory.days)
        elif j["beliefs"]:
            pass                                         # a whole new list would overwrite: ignore it
        if j["value_shift"]:
            B.shift_value(mind, j["value_shift"]["value"], j["value_shift"]["direction"], j["value_shift"]["because"],
                          mind.memory.days)
        if j["creed"] and B.creed_due(mind, mind.memory.days):
            B.set_creed(mind, j["creed"], mind.memory.days)
        from civsim.mind import goals                  # was last night's resolve kept? (before tonight's replaces it)
        goals.judge_resolve(mind, j["resolved_kept"], mind.memory.days)
        if j["intention"]:
            mind.intention = j["intention"]
            self.pending_reason = self.pending_reason or f"A new day. You resolved: {j['intention']}"
        for pid, kept in j["promises"]:
            mind.judge_promise(pid, kept)
        goals.apply_reflection(mind, j["aspiration"], j["projects"], mind.memory.days, obs["turn"])
        self.day_plans = []
        self._chapter(obs, mind)                         # P4: a week's journal becomes a chapter of their story
        if j["feeling"] is not None:
            mind.mood += FEELING_BLEND * (max(0.0, min(1.0, j["feeling"] / 4)) - mind.mood)
        self.stats["journals"] += 1
        conv.book(mind)["heard"] = []                     # C1: tonight's reflection has weighed what they were told

    def _chapter(self, obs: dict, mind) -> None:
        from civsim.mind import story
        span = story.due(mind)
        if span is None or getattr(self, "_chapter_future", None) is not None:
            return
        prompt = story.build_prompt(mind, obs["self"]["name"], span)
        if self.pool is not None:
            self._chapter_future = (self._submit(STORY, self.client.complete_json, story.SYSTEM, prompt, story.SCHEMA,
                                                     max_tokens=400), span)
            return
        try:
            story.install(mind, story.read(self.client.complete_json(story.SYSTEM, prompt, story.SCHEMA, max_tokens=400)), span)
            self.stats["chapters"] += 1
        except Exception:
            self.stats["chapter_errors"] += 1

    def _collect_chapter(self, mind) -> None:
        pending = getattr(self, "_chapter_future", None)
        if pending is None or not pending[0].done():
            return
        from civsim.mind import story
        self._chapter_future = None
        try:
            story.install(mind, story.read(pending[0].result()), pending[1])
            self.stats["chapters"] += 1
        except Exception:
            self.stats["chapter_errors"] += 1

    # ------------------------------------------------------------ when to think again

    def _replan_reason(self, obs: dict, mind) -> str | None:
        me, my_id = obs["self"], obs["self"]["id"]
        names = {p["id"]: p["name"] for p in obs["people_nearby"]} | dict(mind.names)
        if self.pending_reason:
            reason, self.pending_reason = self.pending_reason, None
            return reason
        t = obs["world"].get("time")
        if t and me.get("routine") and me["routine"]["now"] not in ("sleep",) \
                and mind.__dict__.get("day_planned") != t["day"] and t["hour"] >= int(me["routine"]["wake"][:2]):
            mind.__dict__["day_planned"] = t["day"]           # M2: one plan for the day, in the morning
            return (f"A new day begins ({t['clock']}). Plan your morning: 2 to 4 steps, each with \"hours\" "
                    f"(they add up to about {me['routine']['work_hours'] / 2:g} hours of work).")
        if self.plan is None:
            return "You're getting your bearings."
        for e in obs["last_events"]:
            d = e["data"]
            if e["kind"] == "action_rejected" and e["actor"] == my_id:
                return f"Your last action ({d['action']['type']}) failed: {d['error']}."
            if e["kind"] == "landmark_seen" and e["actor"] == my_id:      # T6
                called = f' that your band calls {d["name"]}' if d.get("name") else " that no one in your band has named"
                return (f"You can see something remarkable: {d['about']} at {d['pos'][0]},{d['pos'][1]} [{d['landmark']}]"
                        f"{called}.")
            if e["kind"] == "offer_made" and d.get("to") == my_id:
                return f"{names.get(d['from'], d['from'])} offered you a trade (offer id {d['id']})."
            if e["kind"] in ("trade_completed", "trade_declined") and d.get("from") == my_id:
                verb = "accepted" if e["kind"] == "trade_completed" else "declined"
                return f"{names.get(d['to'], d['to'])} {verb} your trade offer."
            if e["kind"] == "attacked" and d.get("victim") == my_id:
                return f"A {d['species']} attacked you! Your health is {d['health']}."
            if e["kind"] == "invented" and e["actor"] == my_id:
                return f"You invented something: you can now make a {d['recipe']}" + (f" (you call it {d['called']})" if d.get("called") else "") + "!"
            if e["kind"] == "invention_failed" and e["actor"] == my_id:
                hint = f" It seemed to need something {' and '.join(d['hint'])}." if d.get("hint") else " Nothing came of it."
                return "Your attempt to invent something didn't work." + hint
            if e["kind"] == "gave" and d.get("to") == my_id:
                return f"{names.get(e['actor'], e['actor'])} gave you {', '.join(f'{v} {k}' for k, v in d['items'].items())}."
            if e["kind"] == "whispered" and d.get("person") == my_id:     # B5: a dream, an omen, a rumour
                lead = {"dream": "You had a dream", "omen": "You saw an omen", "rumour": "You heard a rumour"}
                return f'{lead.get(d.get("kind"), "You had a dream")}: {d.get("text")}'
            if e["kind"] == "family_proposed" and d.get("to") == my_id:
                return f"{names.get(e['actor'], e['actor'])} asked you to start a family."
        if self.plan.current is None:
            return f"You finished your plan ({self.plan.text})." + self._repair_note()
        rest = self.plan.remaining()
        from civsim.mind import goals                  # P2: needs interrupt projects, they don't erase them
        act = goals.active(mind)
        back = f' Afterwards, get back to: {act[0]["title"]}.' if act else ""
        if me["satiety"] <= HUNGRY_SATIETY and not any(self._is_food_step(s, obs) for s in rest):
            return "You're getting dangerously hungry." + back
        if me["energy"] <= TIRED_ENERGY and not any(s["do"] == "rest" for s in rest):
            return "You're exhausted." + back
        t = obs["world"].get("time")
        limit = self.max_plan_age if not t else max(self.max_plan_age, 600 // max(1, t["minutes_per_turn"]))
        if obs["turn"] - self.plan.made_turn >= limit:
            return "It's been a while; time to take stock."
        return None

    def _replan(self, obs: dict, mind, reason: str) -> None:
        mind.__dict__["plan_block"] = self._block(obs)
        from civsim.mind import goals                  # M4: projects with a measure are checked; reached ones done
        reached = goals.track(mind, obs, mind.memory.days)
        if reached:
            reason = f"You did it: {'; '.join(reached)}. " + reason
        prompt = build_plan_prompt(obs, mind, self.plan, reason, list(self.history))
        reply = self._plan_client(reason).complete_json(plan_system(obs), prompt, plan_schema(obs), max_tokens=self.max_tokens)
        self._install(reply, obs["turn"], reason, mind)

    def _install(self, reply, turn: int, reason: str, mind) -> None:
        if not isinstance(reply, dict):
            raise ValueError("the plan reply wasn't a JSON object")
        steps, notes = normalize_steps(reply.get("steps"), dict(mind.names))
        if not steps:
            raise ValueError("the plan had no usable steps" + (f" ({'; '.join(notes)})" if notes else ""))
        if self.plan is not None:
            self.history.append(f'"{self.plan.text}" ({len(self.plan.done)}/{len(self.plan.steps)} steps done)')
        self.plan = Plan(text=str(reply.get("plan", ""))[:200] or "(no stated goal)",
                         thought=str(reply.get("thought", ""))[:200], steps=steps,
                         made_turn=turn, reason=reason)
        self.stats["calls"] += 1
        self.stats["dropped_steps"] += len(notes)
        from civsim.mind import goals                  # P2: credit the project this plan serves
        served = goals.note_plan(mind, reply.get("project"), turn,
                                 sum(float(s.get("hours") or 0) for s in steps if s.get("do") in HOURLY))
        self.day_plans.append(self.plan.text + (f' (for "{served["title"]}")' if served else ""))
        del self.day_plans[:-8]
        self.replan_reasons[_reason_kind(reason)] += 1
        feeling = reply.get("feeling")
        if isinstance(feeling, (int, float)) and not isinstance(feeling, bool) and math.isfinite(feeling):
            mind.mood += FEELING_BLEND * (max(0.0, min(1.0, feeling / 4)) - mind.mood)

    def _run_steps(self, obs: dict, mind) -> tuple[Action | None, str | None]:
        """Advance through finished steps until one yields an action. Returns (action, failure)."""
        while (step := self.plan.current) is not None:
            st = self.plan.state
            if st.get("lasting"):                  # M2: a step given hours was carried on by the world: it's done
                self.plan.advance()
                continue
            fetch = self.plan.fetch_for
            if fetch and fetch[0] == self.plan.i:
                st["fetched"] = True
            st["turns"] = st.get("turns", 0) + 1
            if st["turns"] > STEP_TURN_LIMIT:
                return None, f"Your step {describe_step(step)} was taking too long, so you gave up on it."
            try:
                kind, value = getattr(self, f"_do_{step['do']}")(step, obs, mind, st)
            except Exception as e:             # a bug in a step must not take the mind down
                kind, value = "fail", f"something went wrong ({type(e).__name__})"
            if kind == "act":
                cost = self._energy_cost(obs, value.type)
                energy = obs["self"]["energy"]
                if energy < cost:                          # rest first rather than be refused
                    self._acting = f"resting before {describe_step(step)}"
                    return Action("rest"), None
                if cost and energy - cost <= TIRED_ENERGY and not any(s["do"] == "rest" for s in self.plan.remaining()):
                    self.plan.steps.insert(self.plan.i, {"do": "rest", "until": PACE_REST_UNTIL})
                    self.plan.state = {}
                    self.stats["paced"] += 1
                    self._acting = f"resting before {describe_step(step)}"
                    return Action("rest"), None
                self._acting = describe_step(step)
                hours = step.get("hours") or (DEFAULT_HOURS.get(value.type) if not step.get("amount")
                                              else max(0.5, min(4.0, 0.3 * int(step["amount"]))))   # 3 wood: ~1 h
                if hours and value.type in HOURLY and value.type == _verb_action(step["do"]) and obs["world"].get("time"):
                    value = Action(value.type, {**value.params, "hours": max(0.5, min(float(hours), 12))},
                                   reason=value.reason)        # M2: the world keeps at it; the step ends with it
                    st["lasting"] = True
                    return value, None
                if step["do"] in ONE_SHOT and value.type != "move":    # walking there doesn't finish it
                    self.plan.advance()
                return value, None
            if kind == "done_insert":         # material steps were inserted ahead of this one
                continue
            if kind == "fail":
                failed = describe_step(step)
                self.plan.state = {}
                if self._repair(step, value, obs):       # A1: mended without a model call
                    continue
                return None, f"Your step {failed} couldn't be done: {value}." + self._repair_note()
            self.plan.advance()
        return None, None

    # ------------------------------------------------------------ A1: mend a plan before asking for a new one

    def _repair(self, step: dict, why: str, obs: dict) -> bool:
        """A1 of docs/research-ideas.md (AIvilization's tiered re-planning): a step that can't be done is mended
        here when it can be: something not seen yet is looked for first; otherwise, with more of the plan to go,
        the step is skipped. At most MAX_REPAIRS a plan and once a step; then the model is asked as before.
        What was mended is told to the model with the next plan."""
        if not self.__dict__.get("repairs_on", True) or self.plan is None:
            return False
        p = self.plan
        if p.__dict__.setdefault("repairs", 0) >= MAX_REPAIRS or step.get("_mended"):
            return False
        step["_mended"] = True
        what = describe_step(step)
        m = re.search(r"(?:haven't seen any|don't know where any) ([a-z_ ]+?)(?: is| lately)?(?:[;.]|$)", why)
        if m and step["do"] != "explore":
            p.steps.insert(p.i, {"do": "explore", "looking_for": m.group(1), "turns": REPAIR_EXPLORE_TURNS})
            note = f"you went looking for {m.group(1)} before {what}"
        elif p.i + 1 < len(p.steps):
            p.advance()
            p.done[-1] = f"(skipped) {p.done[-1]}"
            note = f"you skipped {what} ({why})"
        else:
            return False
        p.repairs += 1
        self.stats["repairs"] += 1
        self.__dict__.setdefault("_repair_notes", []).append(note)
        return True

    def _repair_note(self) -> str:
        notes = self.__dict__.get("_repair_notes") or []
        self._repair_notes = []
        return f" Earlier in the plan {'; '.join(notes)}." if notes else ""

    # ------------------------------------------------------------ bookkeeping

    def _finish(self, action: Action, mind, obs: dict, step: str | None = None) -> Action:
        if action.type == "talk" and not action.params.get("message"):
            action.params["message"] = self.talker.line(obs, mind, action.params)[:200]
        p = self.plan
        current = step or self._acting
        action.reason = (f"{current}: {p.text}" if p else current)[:200]
        mind.current_task = DecisionsBackend._category(action)
        self.recent.append(action.type)
        mind.debug = {"plan": p.text if p else None, "thought": p.thought if p else None,
                      "step": current, "steps": [describe_step(s) for s in p.steps] if p else [],
                      "made": p.made_turn if p else None, "why": p.reason if p else None}
        return action

    def _fall_back(self, obs: dict, mind, err: Exception) -> Action:
        self.stats["fallbacks"] += 1
        action = self.fallback.decide(obs, mind)
        action.reason = f"fallback ({type(err).__name__}): {action.reason}"[:200]
        mind.debug = {"fallback": str(err)[:200]}
        return action

    @staticmethod
    def _block(obs: dict):
        t, r = obs["world"].get("time"), obs["self"].get("routine")      # the morning, the afternoon, the evening
        return (t["day"], 0 if t["hour"] < 12 else 1 if t["hour"] < 18 else 2) if t and r else None

    def _between_plans(self, obs: dict, mind) -> Action | None:
        """M2/M5: in a real day, a plan that's finished before its part of the day is over leaves the rest of that
        part to habit (the rule bot), and the next part gets a new plan: a few calls a day, not one per step."""
        b = self._block(obs)
        talked = (self.pending_reason or "").startswith("You finished talking")   # (told at the next plan)
        if b is None or self.plan is None or self.plan.current is not None or (self.pending_reason and not talked):
            return None
        if mind.__dict__.get("plan_block") != b or any(
                e["kind"] in ("offer_made", "family_proposed", "attacked", "gave") and e["actor"] != obs["self"]["id"]
                for e in obs["last_events"]):
            return None
        self.stats["habit_turns"] = self.stats.get("habit_turns", 0) + 1
        action = self.fallback.decide(obs, mind)
        action.reason = f"habit: {action.reason}"[:200]
        return action

    def _reflex(self, obs: dict, mind=None) -> Action | None:
        me = obs["self"]
        food = self.fallback._food(obs, mind)
        if me["satiety"] <= 1:
            edible = sorted((f for f in me["inventory"] if f in food), key=lambda f: -food[f])
            if edible:
                return Action("eat", {"item": edible[0]})
        if me["energy"] == 0:
            return Action("rest")
        r = me.get("routine")                          # M2: nights and mealtimes look after themselves (no call)
        if r and mind is not None and r["now"] in ("sleep", "eat") and not me.get("underground"):
            act = self.fallback._routine(obs, mind)
            if act is not None and act.type in ("sleep", "travel", "eat"):
                return act
        return None

    # ------------------------------------------------------------ names and places

    @staticmethod
    def _canon(name, obs: dict) -> str | None:
        """Map the model's spelling (berry, berrie, Stone, stone axe) onto a real item name."""
        if not isinstance(name, str) or not name.strip():
            return None
        name = name.strip().lower().replace(" ", "_")
        cat = obs["catalog"]
        known = set(cat["resources"]) | set(cat["recipes"]) | set(obs["self"]["inventory"]) | set(cat["food"])
        if name in known:
            return name
        forms = {name + "s", name + "es", name[:-1], name[:-2], name[:-1] + "ies", name[:-3] + "y"}
        if name.endswith("y"):
            forms.add(name[:-1] + "ies")
        return next((k for k in sorted(known) if k in forms), name)

    def _is_food_step(self, s: dict, obs: dict) -> bool:
        food = obs["catalog"]["food"]
        if s["do"] == "eat":
            return True
        if s["do"] == "gather":
            return self._canon(s.get("resource"), obs) in food
        if s["do"] == "go_to":
            return self._canon(s.get("target"), obs) in food
        return False


    def _step_toward(self, obs: dict, mind, target, reason: str) -> Action | None:
        """First step of a shortest path over the remembered map (unseen tiles count as passable),
        stopping next to the target if it can't be walked on. Greedy stepping as a last resort."""
        from collections import deque as _dq
        grid = mind.grid
        start, target = tuple(obs["self"]["pos"]), tuple(target)
        w, h = obs["world"]["width"], obs["world"]["height"]

        crossing = getattr(mind, "can_cross", set())
        self.nav._see_walls(obs, mind)                  # build grid: walls seen block their edges
        walls = mind.walls

        def passable(p):
            if not (0 <= p[0] < w and 0 <= p[1] < h):
                return False
            t = mind.seen.get(p)
            cross = t is not None and t.get("terrain") in crossing
            if p in mind.blocked and not cross:
                return False
            return t is None or t.get("walkable", True) or cross

        goal_ok = passable(target)
        first = {start: None}
        queue = _dq([start])
        while queue:
            cur = queue.popleft()
            if cur == target or (not goal_ok and grid.path_distance(cur, target) == 1):
                if cur == start:
                    return None
                while first[cur] is not None and first[cur][0] != start:
                    cur = first[cur][0]
                return Action("move", {"dir": first[cur][1]}, reason=reason)
            for d in grid.dirs:
                nxt = grid.step(cur, d)
                if nxt not in first and passable(nxt) and (cur, d) not in walls:
                    first[nxt] = (cur, d)
                    queue.append(nxt)
        return self.nav._step_toward(obs, mind, target, reason)

    @staticmethod
    def _energy_cost(obs: dict, action_type: str) -> int:
        return next((a["energy_cost"] for a in obs["catalog"]["actions"] if a["name"] == action_type), 0)

    def _here(self, obs: dict) -> dict:
        pos = tuple(obs["self"]["pos"])
        return next((t for t in obs["visible_tiles"] if tuple(t["pos"]) == pos), {"resources": {}})

    def _can_gather_here(self, obs: dict, res: str) -> bool:
        pos = tuple(obs["self"]["pos"])
        if res in obs["catalog"]["gathered_from_adjacent"]:
            return any(t["resources"].get(res, 0) > 0 and _dist(obs, pos, tuple(t["pos"])) == 1
                       for t in obs["visible_tiles"])
        return self._here(obs)["resources"].get(res, 0) > 0

    def _person(self, obs: dict, mind, pid: str):
        """(position, distance or None if not in sight) for a person, or (None, None) if unknown."""
        seen = next((p for p in obs["people_nearby"] if p["id"] == pid), None)
        if seen:
            return tuple(seen["pos"]), seen["distance"]
        if pid in mind.people_seen:
            return mind.people_seen[pid][0], None
        return None, None

    def _walk_to_person(self, obs, mind, pid: str, within: int, st: dict):
        """('done', None) when within range, else an act/fail tuple."""
        name = mind.names.get(pid, pid)
        if pid == obs["self"]["id"]:
            return "fail", "that's you"
        pos, dist = self._person(obs, mind, pid)
        if pos is None:
            return "fail", f"you don't know where {name} is" if pid in mind.names else f"you don't know anyone called '{pid}'"
        if dist is not None and dist <= within:
            return "done", None
        if dist is None and tuple(obs["self"]["pos"]) == pos:
            return "fail", f"{name} isn't where you last saw them"
        step = self._step_toward(obs, mind, pos, reason=f"going to {name}")
        return ("act", step) if step else ("fail", f"you can't find a way to {name}")

    def _locate(self, obs, mind, target: str):
        """A target string -> ('person', id) | ('resource', name) | ('building', type) | ('place', pos) | None."""
        if target in mind.names or target in {p["id"] for p in obs["people_nearby"]}:
            return "person", target
        for lid, p in (obs["self"].get("places") or {}).items():          # T6: a landmark, by id or by its name
            if target == lid or (p["name"] and target.strip().lower() == p["name"].lower()):
                return "place", tuple(p["pos"])
        res = self._canon(target, obs)
        if res in obs["catalog"]["resources"]:
            return "resource", res
        m = re.fullmatch(r"\(?\[?\s*(-?\d+)\s*[, ]\s*(-?\d+)\s*\]?\)?", target)
        if m:
            return "place", (int(m.group(1)), int(m.group(2)))
        if any((t.get("building") or {}).get("type") == target for t in mind.seen.values()):
            return "building", target
        terrains = {t.get("terrain") for t in mind.seen.values()} - {None}
        word = next((w for w in re.findall(r"[a-z]+", target) if w in terrains), None)
        if word:
            return "terrain", word
        return None

    # ------------------------------------------------------------ steps: each returns (kind, value)
    # kind is "act" (value = Action for this turn), "done" (move on), or "fail" (value = why)

    def _do_go_to(self, s, obs, mind, st):
        target = s.get("target")
        if not target:
            return "fail", "no target given"
        found = self._locate(obs, mind, target)
        pos = tuple(obs["self"]["pos"])
        if found is None:
            return "fail", f"you don't know what or where '{target}' is"
        kind, what = found
        if kind == "person":
            return self._walk_to_person(obs, mind, what, 1, st)
        if kind == "resource":
            if self._can_gather_here(obs, what):
                return "done", None
            tiles = self.nav._resource_tiles(mind, what)
            if not tiles:
                return "fail", f"you haven't seen any {what}; explore to find some"
            goal = min(tiles, key=lambda t: (_dist(obs, pos, t), t))
        elif kind == "building":
            spots = [p for p, t in mind.seen.items() if (t.get("building") or {}).get("type") == what]
            goal = min(spots, key=lambda t: (_dist(obs, pos, t), t))
        elif kind == "terrain":
            spots = [p for p, t in mind.seen.items() if t.get("terrain") == what and p not in mind.blocked
                     and t.get("walkable", True)]
            if not spots:
                return "fail", f"you can't walk onto {what}"
            goal = min(spots, key=lambda t: (_dist(obs, pos, t), t))
        else:
            goal = what
            w, h = obs["world"]["width"], obs["world"]["height"]
            if not (0 <= goal[0] < w and 0 <= goal[1] < h):
                return "fail", f"{list(goal)} is outside the world"
        if pos == goal:
            return "done", None
        step = self._step_toward(obs, mind, goal, reason=f"going to {target}")
        return ("act", step) if step else ("fail", f"you can't find a way to {target}")

    def _do_explore(self, s, obs, mind, st):
        looking = self._canon(s.get("looking_for"), obs)
        if looking:
            if self.nav._resource_tiles(mind, looking) or any(
                    (t.get("building") or {}).get("type") == looking for t in mind.seen.values()):
                return "done", None
        if st["turns"] > max(1, min(s.get("turns") or 6, 20)):
            return "done", None
        step = self.nav._explore(obs, mind, reason="exploring")
        return ("act", step) if step else ("fail", "there's nowhere new to explore from here")

    def _do_gather(self, s, obs, mind, st):
        res = self._canon(s.get("resource"), obs)
        if res not in obs["catalog"]["resources"]:
            return "fail", f"'{s.get('resource')}' isn't something you can gather (there's {', '.join(obs['catalog']['resources'])})"
        me = obs["self"]
        have = me["inventory"].get(res, 0)
        st.setdefault("start", have)
        got = have - st["start"]
        if got >= max(1, min(s.get("amount") or 3, 20)):
            return "done", None
        if sum(me["inventory"].values()) >= me["inventory_cap"]:
            return ("done", None) if got else ("fail", "your hands are full")
        if self._can_gather_here(obs, res):
            return "act", Action("gather", {"resource": res})
        tiles = self.nav._resource_tiles(mind, res)
        if not tiles:
            return ("done", None) if got else ("fail", f"you don't know where any {res} is")
        pos = tuple(me["pos"])
        goal = min(tiles, key=lambda t: (_dist(obs, pos, t), t))
        step = self._step_toward(obs, mind, goal, reason=f"fetching {res}")
        return ("act", step) if step else ("fail", f"you can't find a way to the {res}")

    def _do_eat(self, s, obs, mind, st):
        me, food = obs["self"], self.fallback._food(obs, mind)
        if me["satiety"] >= me["max_satiety"] or st.get("ate", 0) >= max(1, min(s.get("amount") or 1, 10)):
            return "done", None
        item = self._canon(s.get("item"), obs)
        if not item or item not in food:
            edible = sorted((f for f in me["inventory"] if f in food), key=lambda f: -food[f])
            if item and item not in food:
                return "fail", f"{item} isn't food"
            if not edible:
                return "fail", "you have no food"
            item = edible[0]
        if not me["inventory"].get(item):
            return ("done", None) if st.get("ate") else ("fail", f"you have no {item}")
        st["ate"] = st.get("ate", 0) + 1
        return "act", Action("eat", {"item": item})

    def _do_equip(self, s, obs, mind, st):                  # B2: hold something ready
        item, hand = s.get("item") or "", s.get("hand") or "main"
        if (obs["self"].get("held") or {}).get(hand) == item:
            return "done", None
        if st.get("tried"):
            return "fail", f"couldn't take the {item} in hand"
        st["tried"] = True
        return "act", Action("equip", {"item": item, "hand": hand})

    def _do_study(self, s, obs, mind, st):                  # T5: work at an idea for a while
        T = obs.get("tech")
        if not T:
            return "fail", "there's nothing to study in this world"
        idea = str(s.get("idea") or "").strip().lower().replace(" ", "_")
        if idea in T["ideas"]:
            return "done", None
        nxt = {n["idea"]: n for n in T["next"]}
        if idea not in nxt:
            ready = ", ".join(n.replace("_", " ") for n in nxt) or "nothing yet"
            return "fail", f"you aren't ready to study {idea.replace('_', ' ')} (ready: {ready})"
        if st.get("turns", 0) >= max(1, min(int(s.get("turns") or 6), 20)):
            return "done", None
        st["turns"] = st.get("turns", 0) + 1
        return "act", Action("study", {"idea": idea})

    def _do_quest(self, s, obs, mind, st):                  # H2: the party's quest log
        P = obs["self"].get("party")
        if not P:
            return "fail", "you aren't one of a party of heroes"
        if st.get("sent"):
            return "done", None
        st["sent"] = True
        if s.get("done"):
            return "act", Action("quest", {"done": True, "outcome": str(s.get("outcome") or s.get("text") or "done")})
        return "act", Action("quest", {"text": str(s.get("text") or "")})

    def _do_sleep(self, s, obs, mind, st):                  # M2: real days
        if st.get("sent"):
            return "done", None
        st["sent"] = True
        return "act", Action("sleep", {"until": s["until"]} if s.get("until") is not None else {})

    def _do_tend(self, s, obs, mind, st):
        if st.get("sent"):
            return "done", None
        fields = [p for p, t in mind.seen.items() if (t.get("building") or {}).get("type") == "field"]
        if not fields:
            return "fail", "you know of no field to tend (build one: a field takes 2 wood)"
        pos = tuple(obs["self"]["pos"])
        best = min(fields, key=lambda f: (_dist(obs, pos, f), f))
        if _dist(obs, pos, best) > 1:
            step = self._step_toward(obs, mind, best, reason="going out to the field")
            return ("act", step) if step else ("fail", "you can't find a way to the field")
        st["sent"] = True
        return "act", Action("tend", {})

    def _do_lesson(self, s, obs, mind, st):
        if st.get("sent"):
            return "done", None
        what = str(s.get("what") or "").strip().lower().replace(" ", "_")
        if not what:
            return "fail", "say what the lesson is on"
        st["sent"] = True
        return "act", Action("lesson", {"topic": what})

    def _do_project(self, s, obs, mind, st):              # K6
        if st.get("sent"):
            return "done", None
        name = str(s.get("name") or "").strip().lower().replace(" ", "_")
        if not name:
            return "fail", "say which project"
        params = {"name": name}
        if s.get("with"):                                  # names were made ids by normalize_steps
            params["with"] = s["with"]
        st["sent"] = True
        return "act", Action("project", params)

    def _do_market(self, s, obs, mind, st):                # B1
        if st.get("sent"):
            return "done", None
        me = obs["self"]
        mp = me.get("market_prices")
        if mp is None or not me.get("market"):
            return "fail", "it isn't market day, or there's no market near"
        side = "sell" if s.get("sell") else "buy" if s.get("buy") else None
        lot = parse_qty(s.get(side)) if side else None
        if not lot:
            return "fail", 'say what to sell or buy, e.g. "3 wood"'
        good, n = next(iter(lot.items()))
        good = self._canon(good, obs) or good
        if mp.get("prices") is None:
            step = self._step_toward(obs, mind, tuple(me["market"]), reason="going to market")
            return ("act", step) if step else ("fail", "you can't find a way to the market")
        st["sent"] = True
        return "act", Action("market", {side: {good: max(1, min(int(n), 10))}})

    def _do_found_village(self, s, obs, mind, st):         # daughter villages
        if st.get("sent"):
            return "done", None
        v = obs["self"].get("villages")
        if not v or not v["crowded"]:
            return "fail", "home isn't crowded: there's room there yet"
        pos = tuple(obs["self"]["pos"])
        at = st.get("at")
        if at is None:
            at = _xy(s.get("at"))
            if at is None and v.get("sites"):
                at = tuple(min(v["sites"], key=lambda x: (x["distance"], x["pos"]))["pos"])
            st["at"] = at = at or pos
        if mind.grid.distance(pos, tuple(at)) > 1:
            step = self._step_toward(obs, mind, tuple(at), reason="going to found a village")
            return ("act", step) if step else ("fail", "you can't find a way there")
        st["sent"] = True
        there = next((x for x in v["villages"] if mind.grid.distance(pos, tuple(x["pos"])) <= 2 and not x["mine"]), None)
        if there is not None:                              # someone was here first: live there
            return "act", Action("move_to", {"village": there["id"]})
        return "act", Action("found_village", {**({"name": str(s["name"])[:30]} if s.get("name") else {})})

    def _do_move_to(self, s, obs, mind, st):               # daughter villages
        if st.get("sent"):
            return "done", None
        v = obs["self"].get("villages") or {"villages": []}
        ref = str(s.get("village") or "").strip().lower()
        x = next((x for x in v["villages"] if ref in (x["id"], x["name"].lower())), None)
        if ref == "home":
            st["sent"] = True
            return "act", Action("move_to", {"village": "home"})
        if x is None:
            return "fail", "no village of your people by that name"
        if x["mine"]:
            return "done", None
        if x["distance"] > 1:
            step = self._step_toward(obs, mind, tuple(x["pos"]), reason=f"going to live in {x['name']}")
            return ("act", step) if step else ("fail", f"you can't find a way to {x['name']}")
        st["sent"] = True
        return "act", Action("move_to", {"village": x["id"]})

    def _do_post(self, s, obs, mind, st):                  # B3
        if st.get("sent"):
            return "done", None
        if obs["self"].get("board") is None:
            return "fail", "there's no board here: go to a settlement"
        text = str(s.get("text") or "").strip()
        if not text:
            return "fail", "say what the notice says"
        st["sent"] = True
        return "act", Action("post", {"text": text[:160], **({"replies_to": s["replies_to"]} if s.get("replies_to") else {})})

    def _do_rest(self, s, obs, mind, st):
        me = obs["self"]
        until = max(1, min(s.get("until") or me["max_energy"], me["max_energy"]))
        if me["energy"] >= until or st["turns"] > 10:
            return "done", None
        return "act", Action("rest")

    def _make(self, obs, mind, name, st, material=None):
        """Craft or build `name`. Missing materials become gather (and, if never seen, explore) steps
        inserted before this one, once; after that a shortfall is reported back to the model."""
        recipes = obs["catalog"]["recipes"]
        name = self._canon(name, obs)
        if not name:
            return "fail", "nothing named to make"
        if name not in recipes:
            return "fail", f"you don't know how to make a {name} (you know: {', '.join(recipes) or 'nothing'})"
        r = recipes[name]
        inv = obs["self"]["inventory"]
        cost, slot = dict(r["cost"]), r.get("material_slot")
        material = str(material).strip().lower() if material else None
        if material and r["kind"] == "building":
            if material not in (r.get("materials") or []):
                opts = ", ".join(r.get("materials") or []) or "only what the recipe says"
                return "fail", f"a {name} can't be made of {material} (it can be made of: {opts})"
            if material != slot:
                n = cost.pop(slot, 0)
                cost[material] = cost.get(material, 0) + n
        else:
            material = None
        lacking = {k: v - inv.get(k, 0) for k, v in cost.items() if inv.get(k, 0) < v}
        if lacking:
            if st.get("fetched") or any(k not in obs["catalog"]["resources"] for k in lacking):
                return "fail", "you still need " + ", ".join(f"{v} {k}" for k, v in sorted(lacking.items()))
            extra = []
            for res, n in sorted(lacking.items()):
                if not self.nav._resource_tiles(mind, res):
                    extra.append({"do": "explore", "looking_for": res, "turns": 12})
                extra.append({"do": "gather", "resource": res, "amount": n})
            p = self.plan
            p.steps[p.i:p.i] = extra
            p.state = {}
            p.fetch_for = (p.i + len(extra), name)     # the make step, now further down
            return "done_insert", None
        if r.get("station") and r["kind"] == "item":
            st = r["station"]
            names = ("fire", "hearth") if st == "fire" else (st,)
            pos = tuple(obs["self"]["pos"])
            close = any(_dist(obs, pos, tuple(t["pos"])) <= 2 and ((t.get("building") or {}).get("type") in names or any(
                s.startswith("centre@") and v.split(" ")[-1] in names for s, v in (t.get("parts") or {}).items()))
                for t in obs["visible_tiles"])
            if not close:
                return "fail", (f"a {name} is made at a {st} within 2 tiles, and there's none here: go to one, or "
                                f"make one (shape {st}, then place it in the centre slot)")
        if r["kind"] == "item" and inv.get(name) and r.get("makes", 1) == 1 and not any(
                s["do"] in ("give", "offer_trade") and name in str(s) for s in self.plan.remaining()[1:]):
            self.stats["skipped_duplicates"] += 1
            return "done", None                        # already have one, and no plan to pass it on
        if r["kind"] == "building":
            here = self._here(obs)
            gap = r.get("spacing", 0)
            crowded = gap and any((t.get("building") or {}).get("type") == name
                                  and _dist(obs, tuple(obs["self"]["pos"]), p) <= gap for p, t in mind.seen.items())
            if here.get("building") or not here.get("buildable", True) or crowded:
                pos = tuple(obs["self"]["pos"])
                gap = r.get("spacing", 0)
                same = [p for p, t in mind.seen.items() if (t.get("building") or {}).get("type") == name]
                spots = [p for p, t in mind.seen.items() if t.get("buildable") and not t.get("building")
                         and p not in mind.blocked and not any(_dist(obs, p, q) <= gap for q in same)]
                if not spots:
                    return "fail", "you know of nowhere to build (it needs open ground with nothing on it)"
                goal = min(spots, key=lambda t: (_dist(obs, pos, t), t))
                step = self._step_toward(obs, mind, goal, reason=f"looking for a spot for the {name}")
                return ("act", step) if step else ("fail", "you can't reach open ground to build on")
            return "act", Action("build", {"type": name, **({"material": material} if material and material != slot else {})})
        return "act", Action("craft", {"item": name})

    def _do_craft(self, s, obs, mind, st):
        return self._make(obs, mind, s.get("item"), st)

    def _do_build(self, s, obs, mind, st):
        return self._make(obs, mind, s.get("building"), st, s.get("material"))

    def _do_shape(self, s, obs, mind, st):
        shape = str(s.get("shape") or "").strip().lower()
        material = self._canon(s.get("material"), obs)
        shapes = obs["catalog"].get("shapes") or {}
        if shape not in shapes:
            return "fail", f"there is no shape '{shape}'" + (f" (shapes: {', '.join(shapes)})" if shapes else "")
        if not material:
            material = next((m for m, n in shapes[shape]["from"].items()
                             if obs["self"]["inventory"].get(m, 0) >= n), None)
            if not material:
                return "fail", f"you don't carry enough of anything a {shape} is made from"
        return "act", Action("shape", {"shape": shape, "material": material})

    def _part_place(self, s):
        where = str(s.get("where") or "here").strip().lower()
        slot = str(s.get("slot") or "").strip().lower().replace(" ", "_").replace("-", "")
        return slot, where

    def _do_place(self, s, obs, mind, st):
        part = self._canon(s.get("part"), obs)
        slot, where = self._part_place(s)
        if not part or obs["self"]["inventory"].get(part, 0) < 1:
            return "fail", f"you aren't carrying a {str(s.get('part')).replace('_', ' ')}"
        params = {"part": part, "slot": slot, "where": where}
        if isinstance(s.get("level"), int) and not isinstance(s.get("level"), bool):
            params["level"] = s["level"]
        return "act", Action("place", params)

    def _do_take(self, s, obs, mind, st):
        slot, where = self._part_place(s)
        params = {"slot": slot, "where": where}
        if isinstance(s.get("level"), int) and not isinstance(s.get("level"), bool):
            params["level"] = s["level"]
        return "act", Action("take", params)

    def _do_douse(self, s, obs, mind, st):
        pos = tuple(obs["self"]["pos"])
        want = self._canon(s.get("target"), obs) if s.get("target") else None
        fires = sorted((_dist(obs, pos, tuple(t["pos"])), tuple(t["pos"])) for t in obs["visible_tiles"]
                       if (t.get("building") or {}).get("burning")
                       and (not want or t["building"]["type"] == want))
        if not fires:
            return "fail", "you see nothing burning" + (f" (no burning {want})" if want else "")
        dist, where = fires[0]
        if dist <= 1:
            return "act", Action("douse")
        step = self._step_toward(obs, mind, where, reason="running to the fire")
        return ("act", step) if step else ("fail", "you can't reach the fire")

    def _do_talk(self, s, obs, mind, st):
        pid = s.get("to")
        if not pid:
            return "fail", "no one to talk to"
        kind, value = self._walk_to_person(obs, mind, pid, TALK_RANGE, st)
        if kind != "done":
            return kind, value
        params = {"to": pid, "message": s.get("message", "")}
        teach = self._canon(s.get("teach"), obs)
        if not teach and re.search(r"\b(teach|show you|learn|how to make)\b", params["message"], re.I):
            said = params["message"].lower().replace(" ", "_")
            teach = next((r for r in obs["self"]["known_recipes"] if r in said or r.replace("_", " ") in
                          params["message"].lower()), None)
        ask = s.get("ask")
        if ask:
            params["request"] = {self._canon(k, obs): v for k, v in ask.items()}
        if s.get("promise"):
            params["promise"] = s["promise"][:200]
        if teach:
            if teach not in obs["self"]["known_recipes"]:
                return "fail", f"you can't teach {teach}; you don't know it"
            params["topic"] = teach
        share = s.get("share")
        if share:
            res = self._canon(share, obs)
            pos = tuple(obs["self"]["pos"])
            tiles = [t for t, d in mind.seen.items() if d.get("resources", {}).get(res, 0) > 0 and not d.get("hearsay")]
            if tiles:
                spot = min(tiles, key=lambda t: (_dist(obs, pos, t), t))
                params["share"] = {"resource": res, "pos": list(spot)}
                mind.shared.add((pid, res))
        return "act", Action("talk", params)

    def _do_offer_trade(self, s, obs, mind, st):
        pid, give, want = s.get("to"), s.get("give"), s.get("want")
        if not pid or not give or not want:
            return "fail", "a trade needs who, what you give and what you want"
        give = {self._canon(k, obs): v for k, v in give.items()}
        want = {self._canon(k, obs): v for k, v in want.items()}
        inv = obs["self"]["inventory"]
        short = {k: v for k, v in give.items() if inv.get(k, 0) < v}
        if short:
            return "fail", "you don't have " + ", ".join(f"{v} {k}" for k, v in short.items())
        kind, value = self._walk_to_person(obs, mind, pid, OFFER_RANGE, st)
        if kind != "done":
            return kind, value
        return "act", Action("offer_trade", {"to": pid, "give": give, "want": want})

    def _do_give(self, s, obs, mind, st):
        pid, items = s.get("to"), s.get("items")
        if not pid or not items:
            return "fail", "a gift needs who and what"
        items = {self._canon(k, obs): v for k, v in items.items()}
        inv = obs["self"]["inventory"]
        short = {k: v for k, v in items.items() if inv.get(k, 0) < v}
        if short:
            return "fail", "you don't have " + ", ".join(f"{v} {k}" for k, v in short.items())
        kind, value = self._walk_to_person(obs, mind, pid, TALK_RANGE, st)
        if kind != "done":
            return kind, value
        return "act", Action("give", {"to": pid, "items": items})

    def _do_hunt(self, s, obs, mind, st):
        species = (s.get("animal") or "").lower().rstrip("s") if s.get("animal") else None
        me = obs["self"]
        st.setdefault("meat", me["inventory"].get("meat", 0))
        if me["inventory"].get("meat", 0) - st["meat"] >= max(1, min(s.get("amount") or 1, 5)) * 1:
            return "done", None
        seen = [a for a in obs.get("animals_nearby", []) if species is None or a["species"].rstrip("s") == species]
        if seen:
            target = seen[0]
            if target["distance"] <= 1:
                from civsim.mind.backends.rule_bot import RuleBackend
                return "act", RuleBackend.armed(obs) or Action("hunt", {"animal": target["id"]})
            step = self._step_toward(obs, mind, tuple(target["pos"]), reason=f"stalking a {target['species']}")
            return ("act", step) if step else ("fail", f"you can't reach the {target['species']}")
        known = [(sp, v) for sp, v in mind.animals_seen.items() if species is None or sp.rstrip("s") == species]
        if not known:
            return "fail", f"you haven't seen any {species or 'animals'} lately; explore to find some"
        sp, (pos, turn) = max(known, key=lambda kv: kv[1][1])
        if tuple(me["pos"]) == pos or obs["turn"] - turn > 40:
            mind.animals_seen.pop(sp, None)
            return "fail", f"the {sp} has moved on"
        step = self._step_toward(obs, mind, pos, reason=f"tracking a {sp}")
        return ("act", step) if step else ("fail", f"you can't get to where you saw the {sp}")

    def _do_cast(self, s, obs, mind, st):
        spell = self._canon(s.get("spell"), obs)
        r = obs["catalog"]["recipes"].get(spell)
        if not r or r["kind"] != "spell":
            spells = [n for n, x in obs["catalog"]["recipes"].items() if x["kind"] == "spell"]
            return "fail", f"you don't know a spell called '{s.get('spell')}'" + (f" (you know: {', '.join(spells)})" if spells else "")
        inv = obs["self"]["inventory"]
        short = {k: v - inv.get(k, 0) for k, v in r["cost"].items() if inv.get(k, 0) < v}
        if short:
            return "fail", "the spell needs " + ", ".join(f"{v} {k}" for k, v in short.items())
        params = {"spell": spell}
        if s.get("target") and s["target"] != obs["self"]["id"]:
            kind, value = self._walk_to_person(obs, mind, s["target"], TALK_RANGE, st)
            if kind != "done":
                return kind, value
            params["target"] = s["target"]
        return "act", Action("cast", params)

    def _do_invent(self, s, obs, mind, st):
        mats = s.get("materials")
        if not mats:
            return "fail", "nothing named to combine"
        mats = {self._canon(k, obs): v for k, v in mats.items()}
        inv = obs["self"]["inventory"]
        short = {k: v for k, v in mats.items() if inv.get(k, 0) < v}
        if short:
            return "fail", "you don't have " + ", ".join(f"{v} {k}" for k, v in short.items())
        params = {"materials": mats}
        if s.get("name"):
            params["name"] = s["name"][:40]
        return "act", Action("invent", params)

    def _do_descend(self, s, obs, mind, st):
        pos = tuple(obs["self"]["pos"])
        mouths = sorted(p for p, t in mind.seen.items() if t.get("cave_mouth"))
        if not mouths:
            return "fail", "you don't know of a cave mouth"
        m = min(mouths, key=lambda q: (_dist(obs, pos, q), q))
        if m == pos:
            return "act", Action("descend")
        step = self._step_toward(obs, mind, m, reason="going to the cave mouth")
        return ("act", step) if step else ("fail", "you can't find a way to the cave mouth")

    def _to_stronghold(self, s, obs, mind, st, kind=None):
        holds = [h for h in obs["self"].get("strongholds") or [] if kind is None or h["kind"] == kind]
        if not holds:
            return None, ("fail", f"you know of no {kind or 'stronghold'}")
        h = next((x for x in holds if x["id"] == s.get("stronghold")), None) or min(holds, key=lambda x: (x["distance"], x["id"]))
        if _dist(obs, tuple(obs["self"]["pos"]), tuple(h["pos"])) <= 1:
            return h, None
        st["turns"] = st.get("turns", 0) + 1
        if st["turns"] > 120:
            return None, ("fail", f"{h['name']} is too far")
        step = self._step_toward(obs, mind, tuple(h["pos"]), reason=f"going to {h['name']}")
        return None, (("act", step) if step else ("fail", f"you can't find a way to {h['name']}"))

    def _do_build_from(self, s, obs, mind, st):            # M32: a house from a plan, with the rule bot's hands
        from civsim.mind.backends.rule_bot import PLANS
        b = mind.__dict__.get("building")
        if b is None:
            if not obs["catalog"].get("levels") or "home" not in obs["self"]:
                return "fail", "there's no building grid here, or no home to build near"
            plan = s.get("plan") if s.get("plan") in PLANS else "hut"
            home = tuple(obs["self"]["home"])
            sites = [p for p, t in mind.seen.items() if mind.grid.distance(p, home) <= 4 and t.get("walkable", True)
                     and not t.get("building_id") and not t.get("parts") and t.get("terrain") not in ("river", "lake", "ocean")]
            if not sites:
                return "fail", "there's no free ground near home"
            b = mind.__dict__["building"] = {"plan": plan, "at": min(sites, key=lambda p: (mind.grid.distance(p, home), p)),
                                             "since": obs["turn"]}
        mind.__dict__.pop("building_end", None)
        act = self.fallback._build_step(obs, mind, b)
        if act is None:
            end = mind.__dict__.pop("building_end", "done")
            return ("done", None) if end == "done" else ("fail", f"the {b['plan']} wasn't built: {end}")
        return "act", act

    def _do_claim(self, s, obs, mind, st):                 # strongholds of an older age
        h, out = self._to_stronghold(s, obs, mind, st)
        if out:
            return out
        return ("done", None) if h["ours"] else ("act", Action("claim", {"stronghold": h["id"]}))

    def _do_delve(self, s, obs, mind, st):
        h, out = self._to_stronghold(s, obs, mind, st, kind="dungeon")
        if out:
            return out
        st["delves"] = st.get("delves", 0) + 1
        if not h.get("rooms_left") or st["delves"] > 6 or obs["self"]["energy"] < 4:
            return "done", None
        from civsim.mind.backends.rule_bot import RuleBackend
        return "act", RuleBackend.armed(obs) or Action("delve", {"stronghold": h["id"]})

    def _do_name(self, s, obs, mind, st):
        lid, name = s.get("landmark"), str(s.get("name") or "").strip()[:30]
        places = obs["self"].get("places") or {}
        if lid not in places:
            lid = next((k for k, p in places.items() if p["seen"] and not p["name"]), None)
        if not lid or not name:
            return "fail", "name which place, and what?"
        if not places[lid]["seen"]:
            return "fail", "you haven't seen that place yet"
        return "act", Action("name_place", {"landmark": lid, "name": name})

    def _do_design(self, s, obs, mind, st):
        """K1: their own invention, in their own words; the world decides what it can really do."""
        mats = s.get("materials")
        if not mats:
            return "fail", "name what it's made of"
        mats = {self._canon(k, obs): v for k, v in mats.items()}
        inv = obs["self"]["inventory"]
        short = {k: v for k, v in mats.items() if inv.get(k, 0) < v}
        if short:
            return "fail", "you don't have " + ", ".join(f"{v} {k}" for k, v in short.items())
        form = str(s.get("form") or "tool").strip().lower()
        params = {"materials": mats, "form": form, "name": str(s.get("name") or "a new thing")[:40]}
        for key in ("description", "why", "base"):
            if s.get(key):
                params[key] = s[key] if key != "description" else str(s[key])[:200]
        traits = s.get("traits")
        if isinstance(traits, dict):
            params["traits"] = {str(k).strip().lower().replace(" ", "_"): (int(v) if isinstance(v, (int, float)) else 1)
                                for k, v in traits.items()}
        return "act", Action("design", params)

    def _do_found(self, s, obs, mind, st):
        params = {"blueprint": str(s.get("blueprint") or "statue").strip().lower().replace(" ", "_")}
        for k in ("dedication", "inscription", "material"):
            if s.get(k):
                params[k] = str(s[k])[:80]
        return "act", Action("found", params)

    def _do_contribute(self, s, obs, mind, st):
        sites = obs["self"].get("sites") or []
        site = next((x for x in sites if x["site"] == s.get("site")), sites[0] if sites else None)
        if site is None:
            return "fail", "your band has no site being built"
        if not site["needs"]:
            return "done", None
        pos = tuple(obs["self"]["pos"])
        if _dist(obs, pos, tuple(site["pos"])) > 2:
            step = self._step_toward(obs, mind, tuple(site["pos"]), reason="going to the site")
            return ("act", step) if step else ("fail", "you can't find a way to the site")
        inv = obs["self"]["inventory"]
        items = {self._canon(k, obs): v for k, v in (s.get("items") or {}).items()}
        items = {k: min(v, inv.get(k, 0), site["needs"].get(k, 0)) for k, v in items.items()}
        items = {k: v for k, v in items.items() if v > 0} or {k: min(v, inv[k]) for k, v in site["needs"].items()
                                                               if k != "labour" and inv.get(k)}
        st["turns"] = st.get("turns", 0) + 1
        if st["turns"] > 6:
            return "done", None
        return "act", Action("contribute", {"site": site["site"], "items": items})

    def _do_write(self, s, obs, mind, st):                 # writing and libraries
        kind = str(s.get("kind") or "journal").strip().lower()
        params = {"title": str(s.get("title") or "Untitled")[:60], "text": str(s.get("text") or s.get("title") or "...")[:400],
                  "kind": kind if kind in ("journal", "history", "poem", "manual") else "journal"}
        if s.get("teaches") and params["kind"] == "manual":
            params["teaches"] = self._canon(str(s["teaches"]), obs)
        return "act", Action("write", params)

    def _do_propose_custom(self, s, obs, mind, st):     # L5
        text = str(s.get("text") or "").strip()[:120]
        if not text:
            return "fail", "say what the custom is"
        if s.get("resource") and s.get("per_day"):         # B2: a limit on a commons
            res = self._canon(s["resource"], obs) or s["resource"]
            return "act", Action("propose_custom", {"text": text, "limit": {"resource": res,
                                                                           "per_day": max(1, min(int(s["per_day"]), 50))}})
        return "act", Action("propose_custom", {"text": text})

    def _do_support_custom(self, s, obs, mind, st):
        waiting = ((obs["self"].get("society") or {}).get("proposals") or {})
        cid = s.get("custom") if s.get("custom") in waiting else next((k for k, v in waiting.items() if not v["mine"]), None)
        if cid is None:
            return "fail", "no custom is waiting for your support"
        return "act", Action("support_custom", {"custom": cid})

    def _do_read(self, s, obs, mind, st):
        bk = obs["self"].get("books") or {}
        here = {**bk.get("carried", {}), **bk.get("library", {})}
        if st.get("read"):
            return "done", None
        bid = s.get("book") if s.get("book") in here else next(iter(here), None)
        if bid is None:
            return "fail", "there's no book to read here: carry one or stand by a library"
        st["read"] = True
        return "act", Action("read", {"book": bid})

    def _do_shelve(self, s, obs, mind, st):
        carried = (obs["self"].get("books") or {}).get("carried", {})
        bid = s.get("book") if s.get("book") in carried else next(iter(carried), None)
        if bid is None:
            return "fail", "you carry no book"
        return "act", Action("shelve", {"book": bid})

    def _do_climb(self, s, obs, mind, st):
        places = obs["self"].get("places") or {}
        pos = tuple(obs["self"]["pos"])
        peaks = {lid: p for lid, p in places.items() if p["kind"] == "peak"}
        if not peaks:
            return "fail", "you know of no peak"
        lid = s.get("peak") if s.get("peak") in peaks else min(
            peaks, key=lambda k: (peaks[k].get("visited", False), _dist(obs, pos, tuple(peaks[k]["pos"])), k))
        target = tuple(peaks[lid]["pos"])
        if pos == target:
            return "done", None
        st["turns"] = st.get("turns", 0) + 1
        if st["turns"] > 120:
            return "fail", "the peak is too far"
        step = self._step_toward(obs, mind, target, reason="climbing toward the summit")
        return ("act", step) if step else ("fail", "you can't find a way up")

    def _do_attune(self, s, obs, mind, st):                # A1-A5: magic
        return "act", Action("attune", {"lode": str(s.get("lode") or "").strip().lower()})

    def _do_burn(self, s, obs, mind, st):
        on = s.get("on", True)
        on = on if isinstance(on, bool) else str(on).strip().lower() not in ("false", "no", "off", "0")
        return "act", Action("burn", {"lode": str(s.get("lode") or "").strip().lower(), "on": on})

    def _at_node(self, obs, mind, st, what):
        nodes = (obs["self"].get("arcana") or {}).get("nodes") or []
        if not nodes:
            return "fail", "you know of no place of power"
        node = nodes[0]
        if node["dist"] > 1:
            st["walk"] = st.get("walk", 0) + 1
            if st["walk"] > 60:
                return "fail", f"the {node['kind']} is too far"
            step = self._step_toward(obs, mind, tuple(node["pos"]), reason=f"going to the {node['kind']} for {what}")
            return ("act", step) if step else ("fail", f"you can't find a way to the {node['kind']}")
        return None

    def _do_ritual(self, s, obs, mind, st):
        kind = str(s.get("kind") or "bless").strip().lower()
        open_ = [r for r in (obs["self"].get("arcana") or {}).get("rituals", []) if r["kind"] == kind]
        if open_ and not st.get("target"):
            st["target"] = open_[0]["pos"]
        if st.get("target") and _dist(obs, tuple(obs["self"]["pos"]), tuple(st["target"])) > 1:
            step = self._step_toward(obs, mind, tuple(st["target"]), reason=f"going to the {kind}")
            return ("act", step) if step else ("fail", "you can't reach the ritual")
        if not st.get("target"):
            walk = self._at_node(obs, mind, st, f"a {kind}")
            if walk:
                return walk
        if st.get("joined"):
            return "done", None
        st["joined"] = True
        return "act", Action("ritual", {"kind": kind})

    def _do_enchant(self, s, obs, mind, st):
        walk = self._at_node(obs, mind, st, "the binding")
        if walk:
            return walk
        if st.get("tried"):
            return "done", None
        st["tried"] = True
        params = {"item": str(s.get("item") or ""), "lode": str(s.get("lode") or "").strip().lower()}
        if s.get("name"):
            params["name"] = str(s["name"])[:40]
        return "act", Action("enchant", params)

    def _do_shape_land(self, s, obs, mind, st):
        work = str(s.get("work") or "").strip().lower()
        d = str(s.get("dir") or obs["world"]["directions"][0]).strip().lower()
        if d not in obs["world"]["directions"]:
            d = obs["world"]["directions"][0]
        return "act", Action("shape_land", {"work": work, "dir": d})

    def _do_art(self, s, obs, mind, st):
        params = {"kind": str(s.get("kind") or "song").strip().lower(), "title": str(s.get("title") or "Untitled")[:120],
                  "about": str(s.get("about") or s.get("title") or "this life")[:120]}
        if s.get("belief"):
            params["belief"] = str(s["belief"])[:80]
        if s.get("value") in ("survival", "kin", "fairness", "generosity", "knowledge", "freedom", "tradition", "comfort"):
            params["value"] = s["value"]                     # P6: arguing for a value
        motifs = (obs["self"].get("art") or {}).get("motifs") or []
        if s.get("motif") in motifs:
            params["motif"] = s["motif"]
        if s.get("materials"):
            params["materials"] = {self._canon(k, obs): v for k, v in s["materials"].items()}
        return "act", Action("art", params)

    def _do_perform(self, s, obs, mind, st):
        works = (obs["self"].get("art") or {}).get("works") or {}
        wid = s.get("work") if s.get("work") in works else next((k for k, w in works.items() if w["kind"] in ("song", "story")), None)
        if not wid:
            return "fail", "you know no song or story yet"
        return "act", Action("perform", {"work": wid})

    def _do_make(self, s, obs, mind, st):
        did = str(s.get("design") or "")
        designs = obs["self"].get("designs") or {}
        if did not in designs:
            did = next((k for k, d in designs.items() if d["name"].lower() == did.lower()), did)
        if did not in designs:
            return "fail", "you don't know that design"
        return "act", Action("make", {"design": did})

    def _do_drop(self, s, obs, mind, st):
        items = s.get("items")
        if not items:
            return "fail", "nothing named to put down"
        items = {self._canon(k, obs): v for k, v in items.items()}
        inv = obs["self"]["inventory"]
        items = {k: min(v, inv.get(k, 0)) for k, v in items.items() if inv.get(k, 0)}
        if not items:
            return "fail", "you aren't carrying that"
        return "act", Action("drop", {"items": items})

    def _do_respond_trade(self, s, obs, mind, st):
        offers = obs["offers_to_me"]
        if not offers:
            return "fail", "no one has offered you a trade"
        oid = s.get("offer_id")
        if oid not in {o["id"] for o in offers}:
            if len(offers) > 1:
                return "fail", f"no offer '{oid}'; open offers are {', '.join(o['id'] for o in offers)}"
            oid = offers[0]["id"]
        return "act", Action("respond_trade", {"offer_id": oid, "accept": bool(s.get("accept", False))})

    def _do_start_family(self, s, obs, mind, st):
        pid = s.get("with")
        if not pid:
            return "fail", "no one named"
        kind, value = self._walk_to_person(obs, mind, pid, 1, st)
        if kind != "done":
            return kind, value
        return "act", Action("start_family", {"with": pid})

    def _do_wait(self, s, obs, mind, st):
        if st["turns"] > max(1, min(s.get("turns") or 1, 10)):
            return "done", None
        return "act", Action("wait")


def _dist(obs, a, b) -> int:
    return grid_of(obs).path_distance(a, b)


LINE_TOKENS = 200          # C1: one line of a conversation
TALK_PATIENCE = 4          # turns a person waits for their own line before giving up on it
OPEN_COOLDOWN = 40         # townsfolk don't start a new conversation with the same person sooner than this

# Request priorities for a scheduling pool (S3; the numbers civsim.sim.scheduler uses): who waits for whom.
URGENT, ROUTINE, REFLECT, STORY = 0, 1, 2, 3
UNVOICED_JOURNAL_DAYS = 7

# Replans the main model keeps when a small one is set (S4): a first plan, being spoken to (the reply is in their own
# words), gifts, attacks, trades, family and inventions; and problems to solve (hunger, a failed step, a rejected
# action), since on the pair qwen2.5:3b's plans for those forgot food and failed at once (13 fallbacks in 134 calls
# against 0-3 for the 7B). What's left is routine: a plan finished, a new morning, a plan grown old, exhaustion.
BIG_MOMENTS = frozenset({"whisper", "start", "spoken_to", "gift", "attacked", "trade", "family", "invention", "landmark",
                         "hungry", "step_failed", "rejected"})


def _reason_kind(reason: str) -> str:
    for key, kind in (("about to finish", "finished"), ("You had a dream", "whisper"), ("You saw an omen", "whisper"), ("You heard a rumour", "whisper"),
                      ("bearings", "start"), ("new day", "morning"), ("gave you", "gift"), ("invent", "invention"), ("attacked you", "attacked"), ("failed:", "rejected"), ("finished", "finished"), ("couldn't be done", "step_failed"),
                      ("taking too long", "step_failed"), ("spoke to you", "spoken_to"), ("trade", "trade"),
                      ("family", "family"), ("hungry", "hungry"), ("remarkable", "landmark"),
                      ("exhausted", "exhausted"), ("while", "age")):
        if key in reason:
            return kind
    return "other"


def _xy(v):
    """A position from "x,y", [x, y] or {"x":.., "y":..}; None if it isn't one."""
    import re
    if isinstance(v, (list, tuple)) and len(v) == 2:
        try:
            return int(v[0]), int(v[1])
        except (TypeError, ValueError):
            return None
    if isinstance(v, dict) and "x" in v and "y" in v:
        return _xy([v["x"], v["y"]])
    m = re.match(r"\s*\(?\s*(-?\d+)\s*[, ]\s*(-?\d+)", str(v or ""))
    return (int(m.group(1)), int(m.group(2))) if m else None
