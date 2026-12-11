"""The clock (C1-C2 of docs/day-plan.md): turns as minutes of a real day.

A world with a `clock` section has turns of `minutes_per_turn` (15 by default: 96 a day), and its day starts at
`day_start` o'clock (6: turn 0 of each day is dawn, as in every older world, where phase 0 is dawn). Worlds
without the section are untouched: `day_length` stays what the file says and every system ticks every turn.

Rates per hour, not per turn. Most systems were written per turn: growth, fire, weather, animals, magic, warmth.
Rather than rewrite each, they tick on the clock's *legacy cadence*: once every `legacy_minutes` (60) of world time,
so a 15-minute world runs them every 4th turn and a 30-minute world every 2nd, and both run them 24 times a day.
Things that must see every turn (events for standing and news, sight, bodies, offers, births) tick every turn;
bodies convert their own rates per hour. `LEGACY` and `EVERY_TURN` list each system, and a test checks that
worlds with different turn lengths agree per hour.

    "clock": {"minutes_per_turn": 15, "day_start": 6, "legacy_minutes": 60}
"""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from civsim.world.world import World

DEFAULTS = {"minutes_per_turn": 15, "day_start": 6, "legacy_minutes": 60}

# systems run on the legacy cadence (written per turn, now per `legacy_minutes`)
LEGACY = ("elements (fire, weather)", "rooms (warmth, smoke, cold)", "height (cold up high)", "caves (torches)",
          "arcana (burn, mastery, reserves)", "strongholds (tending)", "animals", "ecology and regrowth")
# systems that run every turn (they read this turn's events or positions, or count in days already)
EVERY_TURN = ("offers", "bodies (per hour)", "landmarks (sight)", "works (camps)", "art (seen)", "lifecycle (days)",
              "dormancy", "society (events, dawn)", "party log", "tech (dawn)", "news (events)", "activities")

PARTS = ((0, "night"), (5, "dawn"), (7, "morning"), (11, "noon"), (14, "afternoon"), (18, "evening"), (22, "night"))


def spec(world: "World") -> dict | None:
    c = world.spec.get("clock")
    return {**DEFAULTS, **c} if c else None


def enabled(world: "World") -> bool:
    return bool(world.spec.get("clock"))


def day_length(clock_spec: dict) -> int:
    m = int({**DEFAULTS, **clock_spec}["minutes_per_turn"])
    if 1440 % m:
        raise ValueError(f"minutes_per_turn must divide a day (1440): {m}")
    return 1440 // m


def minutes(world: "World") -> int:
    c = spec(world)
    return int(c["minutes_per_turn"]) if c else 1440 // world.day_length


def hours_per_turn(world: "World") -> float:
    return minutes(world) / 60


def turns(world: "World", hours: float) -> int:
    """Hours of world time as a whole number of turns (at least 1)."""
    return max(1, round(hours * 60 / minutes(world)))


def legacy_every(world: "World") -> int:
    """Turns between ticks of the systems written per turn (1 without a clock)."""
    c = spec(world)
    if not c:
        return 1
    return max(1, round(int(c["legacy_minutes"]) / int(c["minutes_per_turn"])))


def legacy_tick(world: "World", turn: int | None = None) -> bool:
    n = legacy_every(world)
    return n == 1 or (world.turn if turn is None else turn) % n == 0


def time_of(world: "World", turn: int | None = None) -> tuple[int, int, int]:
    """(day, hour, minute) of a turn."""
    t = world.turn if turn is None else turn
    c = spec(world) or {**DEFAULTS, "minutes_per_turn": 1440 // world.day_length}
    total = int(c["day_start"]) * 60 + (t % world.day_length) * int(c["minutes_per_turn"])
    return t // world.day_length, (total // 60) % 24, total % 60


def hour(world: "World", turn: int | None = None) -> float:
    _, h, m = time_of(world, turn)
    return h + m / 60


def part(h: float) -> str:
    name = "night"
    for start, n in PARTS:
        if h >= start:
            name = n
    return name


def hhmm(h: float) -> str:
    h %= 24
    return f"{int(h):02d}:{int(round((h % 1) * 60)) % 60:02d}"


def turn_at(world: "World", day: int, h: float) -> int:
    """The turn on `day` (counting from 0) when the clock reads `h` o'clock (hours before dawn belong to the day's end)."""
    c = spec(world) or {**DEFAULTS, "minutes_per_turn": 1440 // world.day_length}
    since = (h - int(c["day_start"])) % 24
    return day * world.day_length + int(since * 60 // int(c["minutes_per_turn"]))


def view(world: "World") -> dict:
    """For observations and frames."""
    d, h, m = time_of(world)
    return {"day": d, "hour": h, "minute": m, "clock": f"{h:02d}:{m:02d}", "part": part(h + m / 60),
            "minutes_per_turn": minutes(world)}
