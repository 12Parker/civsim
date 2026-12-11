"""Work between people (W3, W5 of docs/day-plan.md) and more to make (K4-K5); worlds with real days.

**Apprenticeship (W3).** `apprentice {master}`: ask someone within 3 tiles who is a journeyman or better at their
trade to take you on (they must not have two apprentices already). From then, the apprentice learns the master's
trade at the "beside someone more skilled" rate (×2) whenever within 2 tiles of them, whatever each is doing; the
master gains standing for taking them on (`took_apprentice`) and for each level the apprentice reaches
(`apprentice_rose`). An apprenticeship ends when the apprentice reaches journeyman (`apprenticeship_done`) or
either dies. Children who come of age in a family follow a parent's trade as a novice (the upbringing, L5).

**Work orders (W5).** `order {item, count, pay}`: commission something, putting up the pay (any bundle you carry:
"3 berries") as a promise; it stands for 3 days. `fill {order}`: someone within 3 tiles of whoever ordered it,
carrying the items, hands them over and takes the pay (`order_filled`, standing for the maker). Unfilled orders
lapse and the pay goes back. Minds see open orders within 20 tiles (`obs.self.orders`).

**Market days** (`day.markets`): every seventh day (the fourth of the week) is market day. Settlements and market
buildings are market places; that day, an order may be filled by anyone at the same market place as whoever
posted it (within MARKET_RANGE), not only beside them, and people come in to trade (`market_day` at dawn).

**Guilds** (`day.guilds`): when a people has two or more experts (or masters) at a trade, they form a guild
(`guild_formed`; standing for each); others join as they reach expert (`guild_joined`). A guild member may take
three apprentices instead of two.

**More to make (K4-K5).** Clothes (cloth: warmth on a cold night, sleep ×0.95 instead of ×0.75 out in it), a bed
(a piece of furniture: sleep ×1.3 like a hut), a sickle and a plough (grain ×2 and ×3), a net (fish ×2), a barrel
(carried, it halves spoilage), a lantern (crafting and building after dark go at full speed: without a lantern, a
torch or a fire near, they go at half).
"""
from __future__ import annotations

import copy
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from civsim.world.world import World

MAX_APPRENTICES = 2
ORDER_DAYS = 3
ORDER_SEE = 20
ORDER_REACH = 3
MARKET_EVERY, MARKET_ON, MARKET_RANGE = 7, 3, 3
GUILD_LEVEL, GUILD_MIN = 4, 2          # experts (or masters), two of them

ITEMS = {
    "clothes": {"properties": ["fibrous"]},
    "sickle": {"gather_bonus": {"grain": 2}},
    "plough": {"gather_bonus": {"grain": 3}},
    "net": {"gather_bonus": {"fish": 2}},
    "barrel": {},
    "lantern": {},
}
RECIPES = {
    "clothes": {"kind": "item", "cost": {"cloth": 2}, "hours": 3, "skill": "weaving",
                "description": "Clothes of woven cloth: warm on a cold night (you sleep better out in it).",
                "idea": "weaving", "discover": {"after": {"crafted:cloth": 1}}},
    "sickle": {"kind": "item", "cost": {"flint": 1, "wood": 1}, "hours": 1, "skill": "stonework",
               "description": "A flint sickle: brings in twice the grain.", "idea": "agriculture",
               "discover": {"after": {"gathered:grain": 8}}},
    "plough": {"kind": "item", "cost": {"planks": 3, "rope": 1}, "hours": 4, "skill": "woodwork", "station": "workbench",
               "description": "A plough: brings in three times the grain.", "idea": "the_wheel",
               "discover": {"after": {"crafted:sickle": 1, "gathered:grain": 30}}},
    "net": {"kind": "item", "cost": {"rope": 2}, "hours": 2, "skill": "weaving",
            "description": "A fishing net: twice the fish.", "idea": "weaving", "discover": {"after": {"gathered:fish": 10}}},
    "barrel": {"kind": "item", "cost": {"planks": 4}, "hours": 3, "skill": "woodwork", "station": "workbench",
               "description": "A barrel: food carried with it spoils half as fast.", "idea": "carpentry",
               "discover": {"after": {"crafted:planks": 2}}},
    "lantern": {"kind": "item", "cost": {"glass": 1, "copper": 1}, "hours": 2, "skill": "smithing",
                "description": "A lantern: light to work by after dark.", "idea": "glassmaking",
                "discover": {"after": {"crafted:glass": 1}}},
    "bed": {"kind": "building", "cost": {"planks": 3, "cloth": 1}, "hours": 3, "skill": "woodwork",
            "description": "A bed: sleep beside it as well as in a hut.", "effects": {"rest_bonus": 2, "radius": 0},
            "idea": "carpentry", "discover": {"after": {"crafted:planks": 2, "crafted:cloth": 1}}},
}


def add_work(spec: dict) -> None:
    """gen --day: the new things, where their materials (and, with technology, their ideas) exist."""
    tech = bool(spec.get("tech"))
    have = set(spec["resources"]) | set(spec["recipes"]) | set(RECIPES)
    for name, cfg in RECIPES.items():
        if name in spec["recipes"] or any(m not in have for m in cfg["cost"]):
            continue
        if cfg.get("station") and cfg["station"] not in spec["recipes"]:
            continue
        r = {k: copy.deepcopy(v) for k, v in cfg.items() if k != "idea"}
        if tech and cfg["idea"] in spec["recipes"]:
            r["requires_known"] = [cfg["idea"]]
            r["discover"] = {**r["discover"], "requires_known": [cfg["idea"]]}
        spec["recipes"][name] = r
        if name in ITEMS:
            spec.setdefault("items", {}).setdefault(name, copy.deepcopy(ITEMS[name]))
    spec.setdefault("day", {})["work"] = True


def enabled(world: "World") -> bool:
    return bool((world.spec.get("day") or {}).get("work"))


# ---------------------------------------------------------------- apprentices

def master_of(person) -> str | None:
    return person.__dict__.get("master")


def apprentices(world: "World", pid: str) -> list[str]:
    return sorted(q for q in world.living_ids() if master_of(world.people[q]) == pid)


def validate_apprentice(world: "World", person, params) -> str | None:
    if not enabled(world):
        return "there are no apprenticeships in this world"
    from civsim.world import lifecycle, skills
    mid = params.get("master")
    m = world.people.get(mid) if isinstance(mid, str) else None
    if m is None or not m.alive or mid == person.id:
        return "name someone living to learn from"
    if master_of(person):
        return "you're already someone's apprentice"
    if world.distance(m.pos, person.pos) > 3:
        return f"{m.name} isn't close enough to ask"
    trade = skills.trade_of(m)
    if not trade or skills.level(m, trade) < 3:
        return f"{m.name} isn't a journeyman at any trade yet"
    if skills.level(person, trade) >= 3:
        return f"you're already a journeyman at {trade}"
    if len(apprentices(world, mid)) >= MAX_APPRENTICES + (1 if guild_of(world, mid) else 0):
        return f"{m.name} has apprentices enough"
    if not lifecycle.is_adult(world, m):
        return f"{m.name} is still a child"
    return None


def apply_apprentice(world: "World", person, params) -> None:
    from civsim.world import skills
    m = world.people[params["master"]]
    person.__dict__["master"] = m.id
    person.__dict__["master_trade"] = skills.trade_of(m)
    world.emit("took_apprentice", m.id, {"apprentice": person.id, "trade": person.__dict__["master_trade"]}, [person.id])


def beside_master(world: "World", person, skill: str) -> bool:
    mid = master_of(person)
    if not mid or person.__dict__.get("master_trade") != skill:
        return False
    m = world.people.get(mid)
    return m is not None and m.alive and world.distance(m.pos, person.pos) <= 2


def tick(world: "World") -> None:
    """At dawn: apprenticeships that are done or broken end; orders lapse; market day; guilds."""
    if world.turn % world.day_length:
        return
    if market_day(world):
        from civsim.world import market               # B1: prices relax toward worth each market day
        if market.enabled(world):
            market.dawn(world)
        for pos, name in market_places(world):
            world.emit("market_day", None, {"pos": list(pos), "place": name,
                                            "orders": sum(1 for o in orders(world).values()
                                                          if world.distance(tuple(o["pos"]), pos) <= 20)})
    if (world.spec.get("day") or {}).get("guilds"):
        _guilds(world)
    from civsim.world import skills
    for pid in world.living_ids():
        p = world.people[pid]
        mid = master_of(p)
        if not mid:
            continue
        m = world.people.get(mid)
        trade = p.__dict__.get("master_trade")
        lv = skills.level(p, trade) if trade else 0
        if lv > p.__dict__.get("master_seen", 0):
            if p.__dict__.get("master_seen") is not None:
                world.emit("apprentice_rose", mid, {"apprentice": pid, "trade": trade, "level": skills.NAMES[lv]}, [pid])
            p.__dict__["master_seen"] = lv
        if m is None or not m.alive or lv >= 3:
            for k in ("master", "master_trade", "master_seen"):
                p.__dict__.pop(k, None)
            world.emit("apprenticeship_done", pid, {"master": mid, "trade": trade, "level": skills.NAMES[lv]},
                       [mid] if m is not None else [])
    _lapse(world)


# ---------------------------------------------------------------- orders

def orders(world: "World") -> dict:
    return world.__dict__.setdefault("orders", {})


def validate_order(world: "World", person, params) -> str | None:
    if not enabled(world):
        return "there are no work orders in this world"
    from civsim.protocol.actions import _qty_dict
    item, count = params.get("item"), params.get("count", 1)
    if not isinstance(item, str) or item not in world.recipes or world.recipes[item].kind != "item":
        return f"'{item}' isn't something people make"
    if not isinstance(count, int) or isinstance(count, bool) or not 1 <= count <= 5:
        return "count must be 1 to 5"
    pay = _qty_dict(params.get("pay"))
    if pay is None:
        return "pay must be what you'll give, e.g. {\"berries\": 3}"
    short = {k: v - person.count(k) for k, v in pay.items() if person.count(k) < v}
    if short:
        return f"you don't have the pay: {short}"
    if sum(1 for o in orders(world).values() if o["by"] == person.id) >= 3:
        return "you have three orders standing already"
    return None


def apply_order(world: "World", person, params) -> None:
    from civsim.protocol.actions import _qty_dict
    pay = _qty_dict(params["pay"])
    person.remove_all(pay)
    oid = world.next_id("o")
    orders(world)[oid] = {"id": oid, "by": person.id, "item": params["item"], "count": int(params.get("count", 1)),
                          "pay": pay, "until": world.turn + ORDER_DAYS * world.day_length, "pos": list(person.pos)}
    world.emit("order_posted", person.id, dict(orders(world)[oid]))


def validate_fill(world: "World", person, params) -> str | None:
    if not enabled(world):
        return "there are no work orders in this world"
    o = orders(world).get(params.get("order"))
    if o is None:
        return "no such order is standing"
    if o["by"] == person.id:
        return "that's your own order"
    by = world.people.get(o["by"])
    if by is None or not by.alive:
        return "whoever ordered it is gone"
    if world.distance(by.pos, person.pos) > ORDER_REACH and not same_market(world, by.pos, person.pos):
        return f"take it to {by.name} (within {ORDER_REACH} tiles" + (", or meet at the market" if market_day(world)
                                                                       else "") + ")"
    if person.count(o["item"]) < o["count"]:
        return f"you need {o['count']} {o['item']} to fill it"
    if by.space() < o["count"]:
        return f"{by.name} has no room for it"
    return None


def apply_fill(world: "World", person, params) -> None:
    o = orders(world).pop(params["order"])
    by = world.people[o["by"]]
    person.remove(o["item"], o["count"])
    by.add(o["item"], o["count"])
    room = person.space()
    for k, v in sorted(o["pay"].items()):
        n = min(v, room)
        if n:
            person.add(k, n)
            room -= n
        if v - n:
            by.add(k, v - n)                           # what the maker can't carry goes back
    world.emit("order_filled", person.id, {"order": o["id"], "for": by.id, "item": o["item"], "count": o["count"],
                                           "pay": o["pay"]}, [by.id])


# ---------------------------------------------------------------- market days and guilds

def market_day(world: "World") -> bool:
    return bool((world.spec.get("day") or {}).get("markets")) and \
        (world.turn // world.day_length) % MARKET_EVERY == MARKET_ON


def market_places(world: "World") -> list[tuple]:
    out = [(tuple(s["pos"]), s.get("name", "the settlement")) for _, s in sorted((world.__dict__.get("settlements")
                                                                                  or {}).items()) if s.get("pos")]
    out += [(b.pos, "the market") for _, b in sorted(world.buildings.items()) if b.type == "market"]
    return out


def market_near(world: "World", pos, reach: int = MARKET_RANGE):
    best = None
    for m, name in market_places(world):
        d = world.distance(m, pos)
        if d <= reach and (best is None or (d, m) < best[0]):
            best = ((d, m), m, name)
    return (best[1], best[2]) if best else None


def same_market(world: "World", a, b) -> bool:
    if not market_day(world):
        return False
    ma, mb = market_near(world, a), market_near(world, b)
    return ma is not None and mb is not None and ma[0] == mb[0]


def guilds(world: "World") -> dict:
    return world.__dict__.setdefault("guilds", {})


def guild_of(world: "World", pid: str) -> str | None:
    for key, g in sorted((world.__dict__.get("guilds") or {}).items()):
        if pid in g["members"]:
            return key
    return None


def _guilds(world: "World") -> None:
    from civsim.world import lifecycle, skills
    band_of = (lambda pid: __import__("civsim.world.society", fromlist=["band"]).band(world, pid)) \
        if world.spec.get("society") else (lambda pid: 0)
    experts: dict = {}
    for pid in world.living_ids():
        p = world.people[pid]
        if not lifecycle.is_adult(world, p):
            continue
        for sk in sorted(skills.hours(p)):
            if skills.level(p, sk) >= GUILD_LEVEL:
                experts.setdefault(f"{band_of(pid)}:{sk}", []).append(pid)
    for key, pids in sorted(experts.items()):
        g = guilds(world).get(key)
        if g is None and len(pids) >= GUILD_MIN:
            guilds(world)[key] = {"trade": key.split(":", 1)[1], "members": sorted(pids), "formed": world.turn}
            world.emit("guild_formed", pids[0], {"guild": key, "trade": key.split(":", 1)[1], "members": sorted(pids)},
                       pids[1:])
        elif g is not None:
            for pid in pids:
                if pid not in g["members"]:
                    g["members"].append(pid)
                    world.emit("guild_joined", pid, {"guild": key, "trade": g["trade"]})
    for key, g in sorted(guilds(world).items()):
        g["members"] = [q for q in g["members"] if q in world.people and world.people[q].alive]


def _lapse(world: "World") -> None:
    for oid in sorted(orders(world)):
        o = orders(world)[oid]
        by = world.people.get(o["by"])
        if world.turn >= o["until"] or by is None or not by.alive:
            del orders(world)[oid]
            if by is not None and by.alive:
                for k, v in o["pay"].items():
                    by.add(k, min(v, by.space()))
            world.emit("order_lapsed", o["by"], {"order": oid, "item": o["item"]})


def view(world: "World", person) -> list[dict]:
    out = []
    for oid, o in sorted(orders(world).items()):
        by = world.people.get(o["by"])
        if by is None or world.distance(by.pos, person.pos) > ORDER_SEE:
            continue
        out.append({"id": oid, "by": o["by"], "name": by.name, "item": o["item"], "count": o["count"], "pay": o["pay"],
                    "distance": world.distance(by.pos, person.pos), "mine": o["by"] == person.id})
    return out[:8]
