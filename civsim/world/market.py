"""B1 of docs/research-ideas.md: prices at market (spec `day.market_pool`, on with `gen --day`; needs `day.markets`).

After AIvilization's markets: each market place keeps a pool for every good sold there, and prices come from the
pool's stock, as a constant product (`stock × reserve = k`): buying from it raises the price, selling lowers it.
Nobody needs to be at market at the same moment as a partner: the pool is the other side.

- **Tallies.** What the pool pays out is kept as tallies (notched sticks, market credit) on the person
  (`person.tallies`), spent only at market. They aren't an item: they can't be carried off, given or stolen.
- **A new good.** The first time a good is sold at a market, its pool opens with POOL_OPEN of it in stock and a
  reserve worth POOL_OPEN × its base value: 1 for raw goods, 1.5 for food, and for things made, the value of
  what goes into them plus a fifth for the work.
- `market {sell: {item: n}}` or `market {buy: {item: n}}`: on market day within MARKET_RANGE of a market place.
  A sale gets `reserve − k / (stock + n)` tallies; a purchase costs `k / (stock − n) − reserve` (rounded to a
  tenth). `market_sold` / `market_bought` carry the price; `prices` are in the observation that day.
- Pools keep their stock between market days. Each market day dawn, every pool's price relaxes a quarter of the
  way back toward the good's base value (traders from beyond), so prices don't stay stuck.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from civsim.world.world import World

POOL_OPEN = 4
RAW, FOOD, WORK = 1.0, 1.5, 1.2
RELAX = 0.25
MAX_LOT = 10


def enabled(world: "World") -> bool:
    day = world.spec.get("day") or {}
    return bool(day.get("markets") and day.get("market_pool"))


def pools(world: "World") -> dict:
    """market key "x,y" -> good -> {"stock": n, "reserve": r}."""
    return world.__dict__.setdefault("market_pools", {})


def value(world: "World", good: str, _seen: frozenset = frozenset()) -> float:
    cache = world.__dict__.setdefault("_market_values", {})
    if good in cache:
        return cache[good]
    r = world.recipes.get(good)
    if r is not None and r.kind == "item" and r.cost and good not in _seen:
        v = round(WORK * sum(value(world, k, _seen | {good}) * n for k, n in r.cost.items()) / max(1, r.makes), 2)
    elif _food(world, good):
        v = FOOD
    else:
        v = RAW
    cache[good] = max(0.5, v)
    return cache[good]


def _food(world, good) -> bool:
    r = world.resource_types.get(good)
    return bool(r is not None and r.food)


def _key(pos) -> str:
    return f"{pos[0]},{pos[1]}"


def _place(world, person):
    from civsim.world import work
    if not work.market_day(world):
        return None
    m = work.market_near(world, person.pos)
    return m[0] if m else None


def price(pool: dict) -> float:
    return pool["reserve"] / max(1, pool["stock"])


def quote(pool: dict, n: int, buy: bool) -> float:
    k = pool["stock"] * pool["reserve"]
    if buy:
        return round(k / (pool["stock"] - n) - pool["reserve"], 1)
    return round(pool["reserve"] - k / (pool["stock"] + n), 1)


def _lot(params) -> tuple[str, str, int] | None:
    for side in ("sell", "buy"):
        lot = params.get(side)
        if isinstance(lot, dict) and len(lot) == 1:
            (good, n), = lot.items()
            try:
                n = int(n)
            except (TypeError, ValueError):
                return None
            return side, str(good), n
    return None


def validate(world: "World", person, params) -> str | None:
    if not enabled(world):
        return "there are no market prices in this world"
    pos = _place(world, person)
    if pos is None:
        return "you aren't at a market on market day"
    lot = _lot(params)
    if lot is None:
        return 'say what to sell or buy, e.g. {"sell": {"wood": 3}}'
    side, good, n = lot
    if not 1 <= n <= MAX_LOT:
        return f"trade 1 to {MAX_LOT} at a time"
    pool = pools(world).get(_key(pos), {}).get(good)
    if side == "sell":
        if person.count(good) < n:
            return f"you have only {person.count(good)} {good}"
        return None
    if pool is None or pool["stock"] - n < 1:
        have = pool["stock"] - 1 if pool else 0
        return f"the market has {max(0, have)} {good} to sell"
    cost = quote(pool, n, buy=True)
    if person.__dict__.get("tallies", 0.0) < cost:
        return f"{n} {good} costs {cost:g} tallies; you have {person.__dict__.get('tallies', 0.0):g}"
    if person.space() < n:
        return "you have no room to carry it"
    return None


def apply(world: "World", person, params) -> None:
    side, good, n = _lot(params)
    pos = _place(world, person)
    here = pools(world).setdefault(_key(pos), {})
    if side == "sell":
        pool = here.setdefault(good, {"stock": POOL_OPEN, "reserve": round(POOL_OPEN * value(world, good), 2)})
        got = quote(pool, n, buy=False)
        person.remove(good, n)
        pool["stock"] += n
        pool["reserve"] = round(pool["reserve"] - got, 3)
        person.tallies = round(person.__dict__.get("tallies", 0.0) + got, 1)
        world.emit("market_sold", person.id, {"item": good, "count": n, "tallies": got,
                                              "price": round(price(pool), 2), "pos": list(pos)})
    else:
        pool = here[good]
        cost = quote(pool, n, buy=True)
        person.add(good, n)
        pool["stock"] -= n
        pool["reserve"] = round(pool["reserve"] + cost, 3)
        person.tallies = round(person.__dict__.get("tallies", 0.0) - cost, 1)
        world.emit("market_bought", person.id, {"item": good, "count": n, "tallies": cost,
                                                "price": round(price(pool), 2), "pos": list(pos)})


def dawn(world: "World") -> None:
    """Market day dawn: prices relax toward each good's base value (traders from beyond)."""
    for here in pools(world).values():
        for good, pool in here.items():
            target = value(world, good) * pool["stock"]
            pool["reserve"] = round(pool["reserve"] + RELAX * (target - pool["reserve"]), 3)


def view(world: "World", person) -> dict | None:
    """For the observation on market day at a market: prices, stock and my tallies."""
    if not enabled(world):
        return None
    from civsim.world import work
    if not work.market_day(world):
        return None
    pos = _place(world, person)
    tallies = person.__dict__.get("tallies", 0.0)
    if pos is None:
        return {"tallies": tallies, "prices": None}             # market day, but not at a market
    here = pools(world).get(_key(pos), {})
    return {"tallies": tallies,
            "prices": {g: {"price": round(price(p), 2), "stock": p["stock"] - 1,
                           "sell_1": quote(p, 1, buy=False),
                           **{f"buy_{n}": quote(p, n, buy=True) for n in (1, 2) if p["stock"] - n >= 1}}
                       for g, p in sorted(here.items())},
            "new_good_price": "a good not yet sold here opens near its worth"}


def snapshot(world: "World") -> dict:
    return {k: {g: round(price(p), 2) for g, p in v.items()} for k, v in pools(world).items()}
