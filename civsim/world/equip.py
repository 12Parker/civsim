"""B2 of docs/next-plan.md: holding things (spec section `equip`, off by default).

Two hands. What you hold in your main hand counts for more than what is only carried: a held weapon's hunting
bonus is HELD times its usual, which also helps against the dangers below (delving). In the off hand, an item that
`guards` (a shield) takes that much off each wound from a beast. Holding is an action (`equip`, 0 energy); what
you no longer carry drops out of your hand. Without the section, everything works as before (carried is enough).

    "equip": true
"""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from civsim.world.world import World

HANDS = ("main", "off")
HELD = 1.5                # a held weapon's hunting bonus, times its carried one


def enabled(world: "World") -> bool:
    return bool(world.spec.get("equip"))


def held(person) -> dict:
    """{hand: item}, without what the person no longer carries."""
    h = person.__dict__.get("held") or {}
    gone = [hand for hand, item in h.items() if person.count(item) <= 0]
    for hand in gone:
        del h[hand]
    if not h and "held" in person.__dict__:
        del person.__dict__["held"]
    return dict(h)


def validate_equip(world: "World", person, params) -> str | None:
    if not enabled(world):
        return "nobody holds things ready in this world"
    hand = params.get("hand", "main")
    if hand not in HANDS:
        return f"hand must be one of {', '.join(HANDS)}"
    item = params.get("item") or ""
    if item and person.count(item) <= 0:
        return f"you don't carry a {item}"
    if item and held(person).get(hand) == item:
        return f"you already hold the {item} in your {hand} hand"
    if not item and hand not in held(person):
        return f"your {hand} hand is already empty"
    return None


def apply_equip(world: "World", person, params) -> None:
    hand, item = params.get("hand", "main"), params.get("item") or ""
    h = held(person)
    if item:
        for other, it in list(h.items()):             # one thing can't be in both hands (unless you carry two)
            if it == item and other != hand and person.count(item) < 2:
                del h[other]
        h[hand] = item
    else:
        h.pop(hand, None)
    if h:
        person.__dict__["held"] = h
    else:
        person.__dict__.pop("held", None)
    world.emit("equipped", person.id, {"item": item or None, "hand": hand})


def held_hunt_bonus(world: "World", person) -> float:
    item = held(person).get("main")
    it = world.items.get(item) if item else None
    return it.hunt_bonus * HELD if it is not None else 0.0


def guard(world: "World", person) -> int:
    item = held(person).get("off")
    it = world.items.get(item) if item else None
    return int(getattr(it, "guards", 0) or 0) if it is not None else 0


def best_weapon(world: "World", person) -> str | None:
    """The carried item with the best hunting bonus (rule minds take it in hand before a hunt or a delve)."""
    best = max(((world.items[n].hunt_bonus, n) for n in person.inventory if person.count(n) > 0 and n in world.items
                and world.items[n].hunt_bonus > 0), default=None)
    return best[1] if best else None
