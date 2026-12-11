"""B2 of docs/research-ideas.md: a commons that can collapse (after GovSim, "Cooperate or Collapse").

Spec `commons` (default off; `gen --commons`), e.g.
    "commons": {"resources": ["fish", "wood"], "min_tiles": 3, "max_tiles": 80, "growth": 0.3, "collapse": 0.2}

- **What a commons is.** Each connected patch of tiles that can hold one of the listed resources (a lake's fish, a
  wood's trees), from `min_tiles` to `max_tiles` tiles, within `reach` (16) of where people are when the world
  first ticks. Its tiles stop growing
  one by one (ecology skips them); the commons grows as a whole at dawn instead.
- **Growth.** Logistic on the whole stock: `S += growth × S × (1 − S/C)` a day (at least 1 while S > 0), spread
  over the tiles with the most room, in a fixed order (no random draws).
- **Collapse.** Below `collapse × C` the stock no longer renews itself: growth falls to a tenth (`commons_failing`
  once). Taken to nothing, it's gone (`commons_collapsed`) and comes back only from the edges, a unit a week.
  This is GovSim's lake: whatever is left after the day's taking grows back, and taking too much at once means
  there is never enough left to grow.
- **Limits by custom.** `propose_custom {text, limit: {resource, per_day}}`: when a people adopts it, it is a limit
  on what each of them takes from each commons in their land (within LIMIT_REACH of where they live) a day. The
  world doesn't stop anyone: taking more is `limit_broken`, seen by those of the people nearby, and costs standing
  (`society.DEEDS`). Minds see each commons near them: its stock, its health, what they took today and the limit.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from civsim.world.world import World

GROWTH, COLLAPSE, FAILING_RATE = 0.3, 0.2, 0.1
MIN_TILES, MAX_TILES = 3, 80
SEE, LIMIT_REACH, REACH = 8, 12, 16
RECOVER_DAYS = 7
HEALTH = ((0.7, "thriving"), (0.4, "thinning"), (COLLAPSE, "low"), (0.0, "failing"))


def enabled(world: "World") -> bool:
    return bool(world.spec.get("commons"))


def cfg(world: "World") -> dict:
    return world.spec.get("commons") or {}


def state(world: "World") -> dict:
    st = world.__dict__.get("commons_state")
    if st is None:
        st = world.__dict__["commons_state"] = {"list": _find(world), "taken": {}, "day": -1}
        world.__dict__["commons_tiles"] = {(tuple(p), c["resource"]) for c in st["list"] for p in c["tiles"]}
    return st


def tiles(world: "World") -> set:
    """(pos, resource) pairs ecology leaves to the commons."""
    if not enabled(world):
        return set()
    state(world)
    return world.__dict__["commons_tiles"]


def _find(world: "World") -> list[dict]:
    c = cfg(world)
    lo, hi = int(c.get("min_tiles", MIN_TILES)), int(c.get("max_tiles", MAX_TILES))
    found, seen = [], set()
    near = set()                                   # where people live: big worlds build tiles only on demand
    for pid in world.living_ids():
        near.update(world.grid.within(world.people[pid].pos, int(c.get("reach", REACH)), world.width, world.height))
    for res in c.get("resources", []):
        holds = {pos for pos in near if world.tiles[pos].max_resources.get(res, 0) > 0}
        for start in sorted(holds):
            if (start, res) in seen:
                continue
            comp, todo = [], [start]
            seen.add((start, res))
            while todo:
                p = todo.pop()
                comp.append(p)
                for q in world.neighbor_cache[p]:
                    if q in holds and (q, res) not in seen:
                        seen.add((q, res))
                        todo.append(q)
            if lo <= len(comp) <= hi:
                comp.sort()
                cx = sum(p[0] for p in comp) // len(comp)
                cy = sum(p[1] for p in comp) // len(comp)
                found.append({"id": f"k{len(found)}", "resource": res, "tiles": [list(p) for p in comp],
                              "centre": [cx, cy], "cap": sum(world.tiles[p].max_resources[res] for p in comp),
                              "name": f"the {res} at {cx},{cy}", "status": "ok", "gone_days": 0})
    return found


def stock(world: "World", c: dict) -> int:
    return sum(world.tiles[tuple(p)].resources.get(c["resource"], 0) for p in c["tiles"])


def health(world: "World", c: dict) -> str:
    if c["status"] == "collapsed":
        return "collapsed"
    f = stock(world, c) / max(1, c["cap"])
    return next(name for edge, name in HEALTH if f >= edge)


def _grow(world: "World", c: dict, n: int) -> None:
    res = c["resource"]
    ts = [world.tiles[tuple(p)] for p in c["tiles"]]
    for _ in range(n):
        room = [t for t in ts if t.resources.get(res, 0) < t.max_resources[res]]
        if not room:
            return
        t = min(room, key=lambda t: (t.resources.get(res, 0) / t.max_resources[res], t.pos))
        t.resources[res] = t.resources.get(res, 0) + 1


def tick(world: "World") -> None:
    """Every turn: count what was taken from each commons, and limits broken. At dawn: each commons grows."""
    st = state(world)
    by_tile = {(tuple(p), c["resource"]): c for c in st["list"] for p in c["tiles"]}
    day = world.turn // world.day_length
    if st["day"] != day:
        st["day"], st["taken"] = day, {}
    for e in list(world._events):
        if e.kind != "gathered" or not e.data.get("tile"):
            continue
        c = by_tile.get((tuple(e.data["tile"]), e.data["resource"]))
        if c is None:
            continue
        key = f'{c["id"]}:{e.actor}'
        before = st["taken"].get(key, 0)
        st["taken"][key] = before + e.data["amount"]
        lim = limit_for(world, e.actor, c)
        if lim is not None and before <= lim < st["taken"][key]:
            p = world.people[e.actor]
            from civsim.world import society
            b = society.band(world, e.actor)
            seen = [q for q in world.living_ids() if q != e.actor and society.band(world, q) == b
                    and world.distance(world.people[q].pos, p.pos) <= SEE]
            world.emit("limit_broken", e.actor, {"commons": c["name"], "resource": c["resource"], "limit": lim,
                                                 "taken": st["taken"][key], "seen": bool(seen)}, seen)
    if world.turn % world.day_length:
        return
    rate = float(cfg(world).get("growth", GROWTH))
    edge = float(cfg(world).get("collapse", COLLAPSE))
    for c in st["list"]:
        s, cap = stock(world, c), c["cap"]
        if c["status"] == "collapsed":
            c["gone_days"] += 1
            if s > 0 or c["gone_days"] % RECOVER_DAYS == 0:
                _grow(world, c, 1)
                if stock(world, c) >= edge * cap:
                    c["status"] = "ok"
                    world.emit("commons_recovered", None, {"commons": c["name"], "resource": c["resource"]})
            continue
        if s <= 0:
            c["status"], c["gone_days"] = "collapsed", 0
            world.emit("commons_collapsed", None, {"commons": c["name"], "resource": c["resource"],
                                                   "pos": c["centre"]})
            continue
        r = rate if s >= edge * cap else rate * FAILING_RATE
        if s < edge * cap and c["status"] != "failing":
            c["status"] = "failing"
            world.emit("commons_failing", None, {"commons": c["name"], "resource": c["resource"], "pos": c["centre"]})
        elif s >= edge * cap:
            c["status"] = "ok"
        grow = r * s * (1 - s / cap)
        _grow(world, c, max(1 if r == rate else 0, round(grow)))


def limit_for(world: "World", pid: str, c: dict) -> int | None:
    """The daily limit pid's people set on taking this resource, if the commons is in their land."""
    from civsim.world import society
    if not society.enabled(world, "customs"):
        return None
    b = society.band(world, pid)
    lims = [x["limit"]["per_day"] for x in society.state(world)["customs"].get(b, [])
            if (x.get("limit") or {}).get("resource") == c["resource"]]
    if not lims:
        return None
    home = society_home(world, b)
    if home is not None and world.distance(home, tuple(c["centre"])) > LIMIT_REACH:
        return None
    return min(lims)


def society_home(world: "World", b: int):
    from civsim.world import society
    h = (society.state(world).get("homes") or {}).get(b)
    if h:
        return tuple(h)
    members = [world.people[q].pos for q in world.living_ids() if society.band(world, q) == b]
    if not members:
        return None
    return (sum(p[0] for p in members) // len(members), sum(p[1] for p in members) // len(members))


def view(world: "World", person) -> list[dict]:
    st = state(world)
    out = []
    for c in st["list"]:
        d = min(world.distance(person.pos, tuple(p)) for p in c["tiles"][:: max(1, len(c["tiles"]) // 12)])
        if d > SEE:
            continue
        lim = limit_for(world, person.id, c)
        out.append({"id": c["id"], "name": c["name"], "resource": c["resource"], "stock": stock(world, c),
                    "cap": c["cap"], "health": health(world, c), "distance": d,
                    "took_today": st["taken"].get(f'{c["id"]}:{person.id}', 0),
                    **({"limit": lim} if lim is not None else {}),
                    **({"spare": c["tiles"]} if lim is not None and st["taken"].get(f'{c["id"]}:{person.id}', 0) >= lim
                       else {}),                         # (the tiles to leave alone today: the limit is reached)
                    "regrows": round(float(cfg(world).get("growth", GROWTH)) * stock(world, c)
                                     * (1 - stock(world, c) / max(1, c["cap"])), 1)})
    return out


def snapshot(world: "World") -> list[dict]:
    return [{"name": c["name"], "resource": c["resource"], "stock": stock(world, c), "cap": c["cap"],
             "status": c["status"]} for c in state(world)["list"]]
