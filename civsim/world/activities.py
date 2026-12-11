"""Activities that last (C3 of docs/day-plan.md): one decision, many turns.

In a world with a `clock`, an action may carry `hours` (or `until`, an hour of the day): "gather berries for 2 hours",
"study bronze working until 12". The world takes the action as usual, and then carries it on by itself, turn after
turn, validating it each time like any other action, until the time is up or something stops it:

- **done**: the time is up (or, for `travel`, they've arrived; for `sleep`, morning came);
- **failed**: the action stopped validating (out of materials, nothing left to gather...);
- **interrupted**: someone spoke to them, made them an offer or a proposal, or attacked them;
- **hungry** or **tired**: satiety 2 or less (where hunger is on), or no energy left (except asleep).

While someone is busy their mind isn't asked (the runner skips them), so a working day costs a few decisions, not
dozens. What happened while busy is kept and shown to them when they're next asked (`backlog`), and the end of an
activity is an event, `activity_ended`, with why.

Two actions exist only for this: `travel {to}` walks to a tile, a step a turn, around what's in the way; and
`sleep {until}` sleeps (until morning by default), restoring energy (C4).

The activity is plain data on the person (`person.activity`), so checkpoints keep it.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from civsim.protocol.actions import Action

if TYPE_CHECKING:
    from civsim.world.world import World

MAX_HOURS = 16
INTERRUPTS = {"talked", "offer_made", "family_proposed", "attacked", "gave", "told_places"}
# actions that can be carried on (anything that makes sense to repeat); sleep and travel always last
LASTING = {"gather", "craft", "study", "read", "rest", "hunt", "fish", "travel", "sleep", "contribute", "shape_land",
           "practise", "work", "pray", "perform", "art", "delve", "tend", "lesson", "project", "watch", "forage"}
BACKLOG = 40


def enabled(world: "World") -> bool:
    return bool(world.spec.get("clock"))


def current(person) -> dict | None:
    return person.__dict__.get("activity")


def busy(world: "World", pid: str) -> bool:
    p = world.people.get(pid)
    return p is not None and p.alive and current(p) is not None


def wanted_hours(world: "World", action: Action) -> float | None:
    """How long an action asks to go on, in hours (None: just this turn)."""
    from civsim.world import clock
    if action.type not in LASTING:
        return None
    p = action.params
    if action.type == "sleep":
        return None                                    # sleep works out its own end (start())
    if isinstance(p.get("hours"), (int, float)) and not isinstance(p.get("hours"), bool) and p["hours"] > 0:
        return min(MAX_HOURS, float(p["hours"]))
    if isinstance(p.get("until"), (int, float)) and not isinstance(p.get("until"), bool):
        hours = (float(p["until"]) - clock.hour(world)) % 24
        return min(MAX_HOURS, hours) if hours > 0 else None
    if action.type == "travel":
        return MAX_HOURS
    return None


def start(world: "World", person, action: Action) -> None:
    """Called after a lasting action was applied this turn."""
    from civsim.world import clock
    params = {k: v for k, v in action.params.items() if k not in ("hours", "until")}
    if action.type == "sleep":
        wake = action.params.get("until")
        now = clock.hour(world)
        if not isinstance(wake, (int, float)) or isinstance(wake, bool):
            from civsim.world import routine
            usual = routine.wake_hour(person) if routine.enabled(world) else 6
            wake = usual if (now >= 19 or now < 5) else (now + 1) % 24
        hours = max(clock.hours_per_turn(world), (float(wake) - now) % 24)
    else:
        hours = wanted_hours(world, action)
        if not hours:
            return
    until = world.turn + clock.turns(world, hours)
    if until <= world.turn + 1 and action.type not in ("sleep", "travel"):
        return                                         # a single turn's worth: nothing to carry on
    person.__dict__["activity"] = {"action": action.type, "params": params, "started": world.turn, "until": until,
                                   "turns": 1, "reason": action.reason}
    world.emit("activity_started", person.id, {"action": action.type, "params": params,
                                               "hours": round(hours, 2), "until": clock.hhmm(clock.hour(world, until))})


def end(world: "World", person, why: str, detail: str = "") -> None:
    a = person.__dict__.pop("activity", None)
    if a is None:
        return
    from civsim.world import clock
    world.emit("activity_ended", person.id, {"action": a["action"], "params": a["params"], "why": why,
                                             "hours": round(a["turns"] * clock.hours_per_turn(world), 2),
                                             **({"detail": detail} if detail else {})})


def next_action(world: "World", person) -> Action | None:
    """This turn's action for someone busy, or None if the activity stopped (ended here, with why)."""
    a = current(person)
    if a is None:
        return None
    action = Action(a["action"], dict(a["params"]), reason=a.get("reason", ""))
    err = world.validate(person, action)
    if err:
        end(world, person, "failed", err)
        return None
    a["turns"] += 1
    return action


def tick(world: "World") -> None:
    """End of turn: stop what's finished or interrupted; keep what the busy saw."""
    if not world.living_ids():
        return
    from civsim.body.person import MAX_ENERGY
    from civsim.world import clock
    events = [e for e in world._events if e.turn == world.turn]
    hit: dict[str, str] = {}
    for e in events:
        if e.kind in INTERRUPTS:
            for pid in e.involves:
                if pid != e.actor and pid not in hit:
                    hit[pid] = e.kind
    for pid in world.living_ids():
        p = world.people[pid]
        a = current(p)
        if a is None:
            continue
        why = None
        if a["action"] == "sleep":
            if p.energy >= MAX_ENERGY and 5 <= clock.hour(world) < 11:
                why = "done"                            # woke rested in the morning
            elif hit.get(pid) == "attacked":
                why = "interrupted"
        elif pid in hit:
            why = "interrupted"
        elif world.body.hunger and p.satiety <= 2:
            why = "hungry"
        elif p.energy <= 0:
            why = "tired"
        elif a["action"] == "travel" and tuple(a["params"].get("to", ())) == tuple(p.pos):
            why = "done"
        elif a["action"] in ("craft", "build") and any(e.actor == pid and e.kind in ("crafted", "built") for e in events):
            why = "done"                                # made it (M1: one thing, not a pile of them)
        if why is None and world.turn + 1 >= a["until"]:
            why = "done"
        if why:
            end(world, p, why, hit.get(pid, ""))
    for pid in world.living_ids():                     # what the busy saw, for when they're next asked
        p = world.people[pid]
        if current(p) is not None:
            mine = [e.to_dict() for e in events if e.actor == pid or pid in e.involves]
            if mine:
                log = p.__dict__.setdefault("backlog", [])
                log.extend(mine)
                del log[:-BACKLOG]


def take_backlog(person) -> list[dict]:
    return person.__dict__.pop("backlog", None) or []


# ---------------------------------------------------------------- travel and sleep

def validate_travel(world: "World", person, params) -> str | None:
    if not enabled(world):
        return "travel needs a world with a clock (use move)"
    to = params.get("to")
    if not (isinstance(to, (list, tuple)) and len(to) == 2 and all(isinstance(v, int) and not isinstance(v, bool)
                                                                    for v in to)):
        return "to must be [x, y]"
    to = tuple(to)
    if not world.in_bounds(to):
        return "that is beyond the edge of the world"
    if to == tuple(person.pos):
        return "you're already there"
    if _next_dir(world, person, to) is None:
        return "no way on from here"
    return None


def _next_dir(world: "World", person, to) -> str | None:
    from civsim.protocol.actions import validate_move
    a = current(person) or {}
    seen = set(map(tuple, a.get("trail", ())))
    best = None
    for d in world.grid.dirs:
        q = world.grid.step(person.pos, d)
        if q in seen or validate_move(world, person, {"dir": d}):
            continue
        key = (world.distance(q, to), d)
        if best is None or key < best[0]:
            best = (key, d)
    return best[1] if best else None


def apply_travel(world: "World", person, params) -> None:
    from civsim.protocol.actions import apply_move
    to = tuple(params["to"])
    d = _next_dir(world, person, to)
    if d is None:
        return
    a = current(person)
    if a is not None:                                  # remember the way, so it doesn't pace back and forth
        trail = a.setdefault("trail", [])
        trail.append(list(person.pos))
        del trail[:-12]
    apply_move(world, person, {"dir": d})


def validate_sleep(world: "World", person, params) -> str | None:
    if not enabled(world):
        return "sleep needs a world with a clock (use rest)"
    from civsim.body.person import MAX_ENERGY
    from civsim.world import clock
    h = clock.hour(world)
    if current(person) is None and person.energy >= MAX_ENERGY - 1 and 7 <= h < 19:
        return "you're not tired"
    return None


def sleep_comfort(world: "World", person) -> float:
    """How well you sleep here: a warm room or a hut ×1.3, out in a cold night ×0.75."""
    if world.buildings_near(person.pos, "rest_bonus"):
        return 1.3
    if world.placed:
        from civsim.world import rooms
        room = rooms.room_at(world, person.pos)
        if room is not None:
            return 1.2 + 0.05 * min(4, room.comfort)
    if world.spec.get("climate"):
        from civsim.protocol.observation import _cold_night
        if _cold_night(world):
            return 0.95 if person.count("clothes") else 0.75      # K4: clothes keep the cold off
    return 1.0


def apply_sleep(world: "World", person, params) -> None:
    from civsim.world import body_clock
    k = sleep_comfort(world, person) * person.genome.get("metabolism", 1.0) ** 0.5
    body_clock.restore(world, person, body_clock.rates(world)["sleep_per_hour"] * k)
