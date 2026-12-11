"""S5 of docs/llm-scale-plan.md: give the model to the people the story is about.

Everyone with a planner mind reflects every night. Only `k` of them, the protagonists, also plan in their own
words by day; the rest are townsfolk, living by a rule bot steered by what they wrote (goal_bot.py). Every
`every` turns the director scores each person's salience and voices the top k:

- **raised by** being followed in the viewer or played, what just happened to them (talk, gifts, trades,
  attacks, sickness, births, deaths nearby, inventions, buildings), strong feelings, and being new to the story;
- **lowered by** quiet days: the score from events halves every `every` turns.

- (M5 of docs/day-plan.md, worlds with real days) **raised by** the day's activity: starting something they
  haven't done in the last days, social work (lessons, apprentices, orders, helping with a project), skill levels,
  projects; **lowered by** a settled routine: a day spent only on what they did the two days before runs on rules.

A protagonist keeps the voice for at least `hold` turns, so the cast doesn't flicker. Promotion keeps
everything they wrote as townsfolk; it only adds a voice by day.
"""
from __future__ import annotations

EVENT_WEIGHT = {"talked": 1.0, "gave": 1.5, "offer_made": 1.0, "trade_completed": 1.5, "attacked": 4.0,
                "sickened": 3.0, "starving": 2.0, "born": 3.0, "died": 4.0, "invented": 3.0, "discovered": 1.0,
                "built": 1.0, "crafted": 0.3, "hunted": 1.0, "family_proposed": 3.0, "spell_cast": 2.0,
                "ignited": 2.0, "burned": 2.0, "collapsed": 2.0, "learned_recipe": 0.5,
                "god_bless": 2.0, "god_food": 2.0, "god_move": 2.0,
                "designed": 2.0, "improved": 2.5, "made": 1.0, "learned_design": 1.0,
                "site_founded": 3.0, "contributed": 0.5, "monument_finished": 4.0,
                "art_made": 2.5, "performed": 2.0, "art_seen": 1.0, "land_changed": 1.0,
                "attuned": 1.5, "mastery": 2.0, "ritual_joined": 2.0, "ritual_done": 4.0, "enchanted": 4.0,
                "heirloom_grip": 2.0, "heirloom_passed": 3.0, "hoard_found": 4.0, "wild_magic_felt": 2.0,
                "wrote": 2.5, "read": 1.0, "shelved": 1.5, "summit": 3.5}
DAY_EVENT_WEIGHT = {"skill_up": 2.0, "project_started": 2.0, "project_stage": 1.0, "project_done": 4.0, "lesson": 1.5,
                    "took_apprentice": 2.5, "apprentice_rose": 1.5, "apprenticeship_done": 2.0, "order_posted": 1.0,
                    "order_filled": 1.5, "habits_copied": 1.0, "field_grew": 0.5}
SOCIAL = {"talk", "lesson", "apprentice", "order", "fill", "offer_trade", "perform", "start_family"}
NOVEL_WEIGHT, SOCIAL_WEIGHT, SETTLED_PENALTY = 2.0, 1.0, 1.5
ROUTINE_DAYS = 2                 # a day of nothing but what the last two days held is a settled routine
FOLLOWED = 100.0
NEW_TURNS, NEW_BONUS = 30, 2.0
PROTAGONIST_BONUS = 1.0          # the voice sticks a little
FEELING_WEIGHT = 3.0


class Attention:
    PERSIST_DEFAULTS = {"days": dict, "settled": set}       # M5 (checkpoints from before it)

    def __init__(self, k: int, every: int = 5, hold: int = 20):
        self.k, self.every, self.hold = max(0, int(k)), max(1, int(every)), max(0, int(hold))
        self.heat: dict[str, float] = {}           # person -> salience from recent events
        self.since: dict[str, int] = {}            # protagonist -> turn they were voiced
        self.first_seen: dict[str, int] = {}
        self.follow: set[str] = set()              # followed in the viewer, or played
        self.cast_changes = 0
        self.days: dict[str, dict] = {}            # M5: what each person took up today and the days before
        self.settled: set[str] = set()             # M5: people whose day is their routine

    # ------------------------------------------------------------ every turn

    def feed(self, events: list[dict], turn: int, day_length: int = 0) -> None:
        for e in events:
            w = EVENT_WEIGHT.get(e.get("kind"), 0.0) or (DAY_EVENT_WEIGHT.get(e.get("kind"), 0.0) if day_length else 0.0)
            if day_length and e.get("kind") == "activity_started" and e.get("actor"):
                w = self._activity(e, turn // day_length)
            if not w:
                continue
            for pid in {e.get("actor"), *(e.get("involves") or [])} - {None}:
                self.heat[pid] = self.heat.get(pid, 0.0) + w

    def _activity(self, e: dict, day: int) -> float:
        """M5: how much starting this activity says about someone today (new or social: more; routine: nothing)."""
        pid, d = e["actor"], e.get("data") or {}
        p = d.get("params") or {}
        what = d.get("action", "")
        key = f'{what}:{p.get("item") or p.get("resource") or p.get("name") or p.get("idea") or p.get("topic") or ""}'
        rec = self.days.setdefault(pid, {"day": day, "today": [], "before": []})
        if day != rec["day"]:                              # a new day: was yesterday all routine?
            seen = {k for ks in rec["before"] for k in ks}
            if len(rec["before"]) >= ROUTINE_DAYS and rec["today"] and set(rec["today"]) <= seen:
                self.settled.add(pid)
            else:
                self.settled.discard(pid)
            rec["before"] = (rec["before"] + [rec["today"]])[-ROUTINE_DAYS:]
            rec["day"], rec["today"] = day, []
        seen = {k for ks in rec["before"] for k in ks}
        w = 0.0
        if key not in seen and key not in rec["today"] and rec["before"]:
            w += NOVEL_WEIGHT
            self.settled.discard(pid)
        if what in SOCIAL or p.get("with"):
            w += SOCIAL_WEIGHT
        if key not in rec["today"]:
            rec["today"].append(key)
        return w

    def salience(self, pid: str, mind, turn: int) -> float:
        s = self.heat.get(pid, 0.0)
        if pid in self.follow:
            s += FOLLOWED
        feelings = getattr(mind, "feelings", None)
        if feelings is not None and feelings.active:
            s += FEELING_WEIGHT * max(e.intensity for e in feelings.active)
        if turn - self.first_seen.setdefault(pid, turn) < NEW_TURNS:
            s += NEW_BONUS
        if pid in self.since:
            s += PROTAGONIST_BONUS
        if pid in self.settled:                           # M5: a settled routine runs on rules
            s -= SETTLED_PENALTY
        return s

    def update(self, world, minds) -> None:
        """Every `every` turns: voice the k most salient people with a voice to give, quiet the rest."""
        turn = world.turn
        if turn % self.every:
            return
        cast = {pid: m for pid, m in minds.items() if hasattr(m.backend, "voice") and world.people[pid].alive}
        for pid in list(self.since):
            if pid not in cast:
                del self.since[pid]
        ranked = sorted(cast, key=lambda pid: (-self.salience(pid, cast[pid], turn), pid))
        keep = {pid for pid in self.since if turn - self.since[pid] < self.hold}   # too soon to drop
        chosen = set(list(keep) + [pid for pid in ranked if pid not in keep][:max(0, self.k - len(keep))])
        for pid in self.follow & set(cast):               # who you follow or play always has a voice
            chosen.add(pid)
        if world.__dict__.get("party"):                   # H1: so do the heroes of a party
            from civsim.world import party
            chosen |= set(party.members(world)) & set(cast)
        for pid, m in cast.items():
            on = pid in chosen
            if on != m.backend.voiced:
                self.cast_changes += 1
            m.backend.voice(on)
            if on:
                self.since.setdefault(pid, turn)
            else:
                self.since.pop(pid, None)
        for pid in list(self.heat):                       # quiet days cool a person down
            self.heat[pid] *= 0.5
            if self.heat[pid] < 0.05:
                del self.heat[pid]

    def protagonists(self) -> list[str]:
        return sorted(self.since)

    def to_dict(self, names: dict | None = None) -> dict:
        names = names or {}
        return {"k": self.k, "protagonists": [names.get(p, p) for p in self.protagonists()],
                "cast_changes": self.cast_changes}
