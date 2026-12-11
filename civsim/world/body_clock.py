"""Bodies on the clock (C2, C4 of docs/day-plan.md): hunger, healing and energy per hour of world time.

In a world with a `clock`, the body's per-turn rules (`hunger_every`, `heal_every`, an action's energy cost, rest's
3 energy) would make a 15-minute world starve and tire six times faster than a 90-minute one. Here they're hours:

- **Hunger:** `hunger_per_hour` satiety while awake (0.4: about 8 a day, three meals), half that asleep.
- **Healing:** `heal_per_hour` health while fed (satiety at least `heal_min_satiety`); starving costs
  `starve_per_hour`.
- **Energy is the day's fatigue:** every action costs its energy cost × `fatigue_per_hour` per hour spent on it;
  being awake costs `awake_fatigue` an hour on top; `rest` gives `rest_per_hour`; sleep gives `sleep_per_hour`
  (7-8 hours to full), more in a warm room or a hut, less out in the cold.

Energy stays a whole number on the person (minds and older code read it so); the fraction is kept beside it.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from civsim.body.person import MAX_ENERGY
from civsim.evo import genome as G

if TYPE_CHECKING:
    from civsim.world.world import World

RATES = {"hunger_per_hour": 0.4, "heal_per_hour": 0.25, "starve_per_hour": 1.0, "fatigue_per_hour": 0.45,
         "awake_fatigue": 0.12, "rest_per_hour": 2.0, "sleep_per_hour": 1.5, "asleep_hunger": 0.5}


def rates(world: "World") -> dict:
    return {**RATES, **{k: v for k, v in (world.spec.get("body") or {}).items() if k in RATES}}


def energy_of(person) -> float:
    return person.energy + person.__dict__.get("_energy_frac", 0.0)


def _set_energy(person, value: float) -> None:
    value = max(0.0, min(float(MAX_ENERGY), value))
    whole = int(value + 1e-9)
    person.energy = whole
    person.__dict__["_energy_frac"] = round(value - whole, 6)


def spend(world: "World", person, cost: float) -> None:
    """An action's energy cost, for one turn of it."""
    if cost:
        from civsim.world import clock
        _set_energy(person, energy_of(person) - cost * rates(world)["fatigue_per_hour"] * clock.hours_per_turn(world))


def restore(world: "World", person, per_hour: float) -> float:
    """Energy back over one turn at `per_hour`; returns what was gained."""
    from civsim.world import clock
    before = energy_of(person)
    _set_energy(person, before + per_hour * clock.hours_per_turn(world))
    return energy_of(person) - before


def asleep(person) -> bool:
    a = person.__dict__.get("activity")
    return bool(a) and a.get("action") == "sleep"


def tick(world: "World") -> None:
    from civsim.world import clock
    R, rules, h = rates(world), world.body, clock.hours_per_turn(world)
    for pid in world.living_ids():
        p = world.people[pid]
        sleeping = asleep(p)
        if not sleeping:                                      # E1: the diligent burn brighter
            _set_energy(p, energy_of(p) - R["awake_fatigue"] * h * p.genome.get("diligence", 1.0))
        d = p.__dict__
        if not rules.hunger:                                  # K0: hunger paused
            p.satiety = max(p.satiety, rules.heal_min_satiety)
        else:
            p.hunger_acc += G.hunger_rate(p.genome) * R["hunger_per_hour"] * h * (R["asleep_hunger"] if sleeping else 1)
            while p.hunger_acc >= 1 - 1e-9:
                p.hunger_acc -= 1
                if p.satiety > 0:
                    p.satiety -= 1
                    if p.satiety == 0:
                        world.emit("hungry", pid, {"satiety": 0})
            if p.satiety == 0:
                d["_starve_acc"] = d.get("_starve_acc", 0.0) + R["starve_per_hour"] * h
                if d["_starve_acc"] >= 1:
                    d["_starve_acc"] -= 1
                    p.health -= rules.starve_damage
                    world.emit("starving", pid, {"health": max(p.health, 0)})
                if p.health <= 0:
                    p.health = 0
                    world.kill(pid, "starvation")
                continue
        if p.satiety >= rules.heal_min_satiety and p.health < rules.max_health:
            d["_heal_acc"] = d.get("_heal_acc", 0.0) + R["heal_per_hour"] * h * (1.5 if sleeping else 1)
            if d["_heal_acc"] >= 1:
                d["_heal_acc"] -= 1
                p.health += 1
                if rules.hunger:
                    world.emit("healed", pid, {"health": p.health})
