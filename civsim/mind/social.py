"""Relationships, goals and how much things are worth to me.

- Relations: trust and familiarity per person, moved by how they've treated me.
- pick_goal: the cheapest known recipe I haven't made yet (shared by bots and valuation).
- value_of: what one unit of an item is worth to me right now; drives offers and replies.
"""
from __future__ import annotations

from dataclasses import dataclass, field

TRUST_START = 0.5
TRUST_DELTA = {
    "traded_with_me": 0.12,      # a trade between us completed
    "taught_me": 0.15,
    "told_me_where": 0.06,
    "talked_to_me": 0.02,
    "gave_me": 0.15,
    "kept_promise": 0.12,
    "broke_promise": -0.15,
    "asked_me_family": 0.05,
    "declined_my_offer": -0.06,
    "ignored_my_offer": -0.04,
}


@dataclass
class Relation:
    trust: float = TRUST_START
    familiarity: int = 0
    last_declined: int = -999

    def to_dict(self) -> dict:
        return {"trust": round(self.trust, 2), "familiarity": self.familiarity}


REVERSAL_WINDOW = 30   # turns during which I won't trade an item back the other way


@dataclass
class Relations:
    people: dict[str, Relation] = field(default_factory=dict)
    ledger: list = field(default_factory=list)   # (turn, partner, gave, got)

    def recently_traded(self, item: str, direction: str, now: int) -> bool:
        """direction='gave': I gave `item` away recently. 'got': I received it recently."""
        for t, _, gave, got in reversed(self.ledger):
            if now - t > REVERSAL_WINDOW:
                break
            if item in (gave if direction == "gave" else got):
                return True
        return False

    def get(self, pid: str) -> Relation:
        return self.people.setdefault(pid, Relation())

    def update(self, events: list[dict], me: str, now: int) -> None:
        for e in events:
            k, d, actor = e["kind"], e["data"], e["actor"]
            if k == "trade_completed" and me in (d["from"], d["to"]):
                partner = d["to"] if d["from"] == me else d["from"]
                self._bump(partner, "traded_with_me")
                gave, got = (d["give"], d["want"]) if d["from"] == me else (d["want"], d["give"])
                self.ledger.append((now, partner, dict(gave), dict(got)))
                self.ledger = self.ledger[-50:]
            elif k == "trade_declined" and d.get("from") == me:
                self._bump(d["to"], "declined_my_offer")
                self.get(d["to"]).last_declined = now
            elif k == "offer_expired" and d.get("from") == me:
                self._bump(d["to"], "ignored_my_offer")
            elif k == "family_proposed" and d.get("to") == me:
                self._bump(actor, "asked_me_family")
            elif k == "born" and me in d["parents"]:
                self._bump([p for p in d["parents"] if p != me][0], "traded_with_me")
            elif k == "learned_recipe" and actor == me:
                self._bump(d["from"], "taught_me")
            elif k == "gave" and d.get("to") == me:
                self._bump(actor, "gave_me")
                if any(str(item).startswith("a:") for item in d.get("items", {})):    # K3: a gift of art
                    self._bump(actor, "gave_me")
                self.ledger.append((now, actor, {}, dict(d["items"])))
                self.ledger = self.ledger[-50:]
            elif k == "talked" and d.get("to") == me:
                self._bump(actor, "told_me_where" if d.get("shared") else "talked_to_me")

    def _bump(self, pid: str, why: str) -> None:
        r = self.get(pid)
        r.trust = max(0.0, min(1.0, r.trust + TRUST_DELTA[why]))
        r.familiarity += 1

    def describe(self, pid: str) -> str | None:
        r = self.people.get(pid)
        if r is None or r.familiarity == 0:
            return "a stranger to you"
        if r.trust >= 0.75:
            return "someone you trust"
        if r.trust <= 0.3:
            return "someone you don't trust"
        return None

    def to_dict(self) -> dict:
        return {pid: r.to_dict() for pid, r in sorted(self.people.items())}


# ------------------------------------------------------------------ goals & value

def pick_goal(obs: dict, made: set, current: str | None = None) -> tuple[str, dict, dict] | None:
    """The goal recipe: (name, recipe, missing materials).

    Sticky: keeps `current` while it is still makeable and unmade, so what a person values
    doesn't flip back and forth as their inventory changes. Otherwise the cheapest known recipe.
    """
    inv = obs["self"]["inventory"]
    recipes = obs["catalog"]["recipes"]
    if current in recipes and current not in made and inv.get(current, 0) == 0 \
            and all(dep in obs["self"]["known_recipes"] for dep in recipes[current]["requires_known"]):
        r = recipes[current]
        return current, r, {k: v - inv.get(k, 0) for k, v in r["cost"].items() if inv.get(k, 0) < v}
    best = None
    for name, r in sorted(recipes.items()):
        if name in made or inv.get(name, 0) > 0:
            continue
        if any(dep not in obs["self"]["known_recipes"] for dep in r["requires_known"]):
            continue
        missing = {k: v - inv.get(k, 0) for k, v in r["cost"].items() if inv.get(k, 0) < v}
        score = sum(missing.values())
        if best is None or score < best[0]:
            best = (score, name, r, missing)
    return None if best is None else best[1:]


FOOD_KEEP = 3          # food units a person likes to hold back


def value_of(item: str, obs: dict, mind, delta: int = 0, have: int | None = None) -> float:
    """Worth of one more (delta=+1) or one fewer (delta=-1) unit of `item` to this person.

    Roughly: things I need for my current goal are precious, food is precious when hungry or
    scarce, tools I hold are precious, and anything beyond what I need is cheap.
    """
    inv = obs["self"]["inventory"]
    have = inv.get(item, 0) if have is None else have    # `have` lets a bundle be valued unit by unit
    after = have + delta
    food = obs["catalog"]["food"]
    resources = set(obs["catalog"]["resources"])
    hunger = mind.drives.values.get("hunger", 0.0)

    if item not in resources:                         # a tool or made item
        return 4.0 if (delta < 0 and have <= 1) or (delta > 0 and have == 0) else 0.5

    goal = mind.goal(obs) if hasattr(mind, "goal") else pick_goal(obs, mind.made)
    need = goal[1]["cost"].get(item, 0) if goal else 0
    if item in food:
        need = max(need, FOOD_KEEP)
    unit = 2.5 if (goal and item in goal[2]) else 1.0
    if item in food:
        unit = max(unit, 1.0 + 2.0 * hunger)
    # Below what I need, units are worth a lot; above it, little.
    if delta > 0:
        return unit * (1.5 if have < need else 0.4)
    return unit * (1.5 if after < need else 0.4)


def bundle_value(qty: dict[str, int], obs: dict, mind, sign: int) -> float:
    """Value of gaining (sign=+1) or giving up (sign=-1) a bundle, each unit at its own marginal level."""
    inv = obs["self"]["inventory"]
    total = 0.0
    for item, n in qty.items():
        for i in range(n):
            total += value_of(item, obs, mind, sign, have=inv.get(item, 0) + sign * i)
    return total
