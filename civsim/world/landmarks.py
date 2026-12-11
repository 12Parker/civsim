"""T6 of docs/terrain-plan.md: landmarks, awe, naming, telling.

Geography alone doesn't make people explore; seeing something new does. When a geo world is made, its
remarkable places are picked by measurable extremes (`pick`): the highest peaks, the biggest lakes, the
tallest waterfalls, the mouth of the greatest river, the largest old forest and glacier, hot springs, standing
stones. Each gets a wonder score, 0..1.

- **Seeing:** every turn, a landmark within someone's sight (which grows with height, T4) that they haven't seen
  is seen: `landmark_seen`, with whether anyone had seen it before. Minds feel awe in proportion to its wonder.
- **Naming:** whoever has seen a landmark their band has no name for may name it (`name_place`). Rule minds
  use a name in their band's style; planners write their own. Names belong to bands, so one lake can end up
  with several names.
- **Telling:** when people talk, the speaker passes on up to two named places the listener has no name for, with
  where they are. A place you've heard of but not seen draws you to go and look (the rule bot's curiosity).

Everything here is opt-in: worlds without a "landmarks" section never see any of it.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from civsim.world.world import World

TELL_PER_TALK = 2
# how much further than ordinary sight each kind can be seen from: a high peak shows over the horizon
VISIBLE = {"peak": 14, "glacier": 9, "waterfall": 5, "lake": 5, "river mouth": 4, "great forest": 4,
           "hot springs": 2, "standing stones": 3, "cave mouth": 6, "settlement": 7, "ruins": 5, "stronghold": 8}
MAX_NAME = 30
KIND_WORDS = {"peak": "peak", "lake": "lake", "waterfall": "waterfall", "river mouth": "great river's mouth",
              "great forest": "great forest", "glacier": "glacier", "hot springs": "hot springs",
              "standing stones": "standing stones", "crystal cavern": "crystal cavern",
              "glowworm grotto": "glowworm grotto", "great chamber": "great chamber", "cave mouth": "cave mouth",
              "ruins": "ruins"}


# ---------------------------------------------------------------- picking them (at generation)

def pick(p: dict, rows: list[str], grid) -> list[dict]:
    """Remarkable places of a geo world, from its stored geography and terrain."""
    from civsim.world import geo
    w, h = p["width"], p["height"]
    out = []

    def comps(symbols: str):
        cells = {(x, y) for y in range(h) for x in range(w) if rows[y][x] in symbols}
        seen, groups = set(), []
        for start in sorted(cells):
            if start in seen:
                continue
            group, stack = [], [start]
            seen.add(start)
            while stack:
                pos = stack.pop()
                group.append(pos)
                for nb in grid.neighbors(pos):
                    if nb in cells and nb not in seen:
                        seen.add(nb)
                        stack.append(nb)
            groups.append(group)
        return sorted(groups, key=lambda g: (-len(g), g[0]))

    def middle(group):
        cx, cy = sum(x for x, _ in group) / len(group), sum(y for _, y in group) / len(group)
        return min(group, key=lambda q: ((q[0] - cx) ** 2 + (q[1] - cy) ** 2, q))

    land = [(geo.height_m(p, x, y), (x, y)) for y in range(h) for x in range(w) if rows[y][x] in "PKHCA"]
    land.sort(reverse=True)
    peaks = []
    for m, pos in land:
        if all(grid.distance(pos, q) > 20 for _, q in peaks):
            peaks.append((m, pos))
        if len(peaks) == 2:
            break
    for m, pos in peaks:
        out.append({"kind": "peak", "pos": list(pos), "size": round(m), "wonder": min(1.0, m / geo.MAX_M)})
    for group in comps("l")[:2]:
        if len(group) >= 12:
            out.append({"kind": "lake", "pos": list(middle(group)), "size": len(group),
                        "wonder": min(1.0, 0.4 + len(group) / 600)})
    f = geo.field(p)
    falls = []
    for group in comps("W"):
        x, y = group[0]
        reach = f.river(x, y)
        falls.append(((reach[1] if reach else 0), group))
    for drop, group in sorted(falls, key=lambda t: (-t[0], t[1][0]))[:2]:
        out.append({"kind": "waterfall", "pos": list(group[0]), "size": round(drop),
                    "wonder": min(1.0, 0.5 + drop / 800)})
    if f.mouths:
        c = max(f.mouths, key=lambda c: (f.flow[c], -c))
        mx, my = f.pos(c)
        near = min(((x, y) for y in range(max(0, my - 3), min(h, my + 4)) for x in range(max(0, mx - 3), min(w, mx + 4))
                    if rows[y][x] in "r=M"), key=lambda q: ((q[0] - mx) ** 2 + (q[1] - my) ** 2, q), default=None)
        if near:
            out.append({"kind": "river mouth", "pos": list(near), "size": round(f.flow[c]), "wonder": 0.55})
    for sym, kind, base in (("O", "great forest", 0.35), ("K", "glacier", 0.45)):
        groups = comps(sym)
        if groups and len(groups[0]) >= 30:
            out.append({"kind": kind, "pos": list(middle(groups[0])), "size": len(groups[0]),
                        "wonder": min(1.0, base + len(groups[0]) / 3000)})
    for group in comps("V")[:3]:
        out.append({"kind": "hot springs", "pos": list(group[0]), "size": len(group), "wonder": 0.6})
    for group in comps("L")[:2]:
        out.append({"kind": "standing stones", "pos": list(group[0]), "size": len(group), "wonder": 0.7})
    for k, lm in enumerate(out, 1):
        lm["id"] = f"lm{k}"
        lm["wonder"] = round(lm["wonder"], 2)
    return out


# ---------------------------------------------------------------- the rules

def enabled(world: "World") -> bool:
    return bool(world.spec.get("landmarks"))


def by_id(world: "World") -> dict:
    cache = world.__dict__.get("_landmarks")
    if cache is None:
        cache = world.__dict__["_landmarks"] = {lm["id"]: lm for lm in world.spec.get("landmarks", [])}
    return cache


def names(world: "World") -> dict:
    """{landmark id: {band: name}}."""
    return world.__dict__.setdefault("place_names", {})


def band(world: "World", pid: str) -> int:
    bands = world.__dict__.get("_bands")
    if bands is None:                                  # (R1: built once, not on every call)
        bands = world.__dict__["_bands"] = {p["id"]: p.get("band", 0) for p in world.spec.get("people", [])}
    if pid not in bands:
        parents = list(getattr(world.people.get(pid), "parents", None) or [])
        bands[pid] = next((bands[q] for q in parents if q in bands), 0)
    return bands[pid]


def places(person) -> dict:
    return person.__dict__.setdefault("places", {})


def describe(lm: dict) -> str:
    word = KIND_WORDS.get(lm["kind"], lm["kind"])
    if lm["kind"] == "peak":
        return f"a {word} {lm['size']} m high"
    if lm["kind"] in ("lake", "great forest", "glacier"):
        return f"a {'huge ' if lm['size'] > 80 else ''}{word}"
    if lm["kind"] == "waterfall":
        return f"a {word} dropping {lm['size']} m"
    if lm["kind"] == "settlement":                          # R5: another people's home
        return f"{lm.get('about', 'a settlement')}, home of {lm.get('people') or 'another band'}"
    if lm["kind"] == "stronghold":                          # an older age's castle, keep, watchtower or dungeon
        return f"{lm.get('about', 'a stronghold')}: {lm.get('lore', '')}".rstrip(": ")
    if lm["kind"] == "ruins" and lm.get("lore"):            # R3: what is left of an older age
        still = " (they say something still lies there)" if lm.get("hoard") and not lm["hoard"].get("taken") else ""
        return f"{lm.get('about', 'ruins')}: {lm['lore']}{still}"
    return f"the {word}" if lm["kind"] == "river mouth" else word


def sight(world: "World", person) -> int:
    from civsim.evo import genome as G
    from civsim.protocol.observation import VISION_RADIUS
    from civsim.world import height
    if person.__dict__.get("depth", 0):
        from civsim.world import caves
        return caves.sight(person, world)
    r = G.vision(person.genome) if person.genome else VISION_RADIUS
    if height.enabled(world):
        r += height.sight_bonus(world, person.pos)
    if world.spec.get("works"):
        from civsim.world import works
        r += works.sight_bonus(world, person.pos)
    return r


def tick(world: "World") -> None:
    """Who saw a landmark this turn (from afar, for big ones), and who reached one."""
    lms = by_id(world)
    seen_by = world.__dict__.setdefault("landmark_seen_by", {})
    for pid in world.living_ids():
        p = world.people[pid]
        mine, r = places(p), sight(world, p)
        below = bool(p.__dict__.get("depth", 0))
        for lid, lm in lms.items():
            if bool(lm.get("underground")) != below:              # T7: cave wonders are seen only below
                continue
            d = world.distance(p.pos, tuple(lm["pos"]))
            entry = mine.get(lid)
            if d <= 1 and entry is not None and not entry.get("visited"):
                entry["visited"] = True
                world.emit("landmark_visited", pid, {"landmark": lid, "kind": lm["kind"], "about": describe(lm),
                                                     "wonder": lm["wonder"], "name": entry.get("name"),
                                                     "pos": list(lm["pos"])})
            if (entry or {}).get("seen") or d > r + VISIBLE.get(lm["kind"], 0):
                continue
            first = lid not in seen_by
            seen_by.setdefault(lid, world.turn)
            entry = mine.setdefault(lid, {"name": None, "from": None})
            entry["seen"] = True
            entry["name"] = entry["name"] or names(world).get(lid, {}).get(band(world, pid))
            world.emit("landmark_seen", pid, {"landmark": lid, "kind": lm["kind"], "about": describe(lm),
                                              "wonder": lm["wonder"], "name": entry["name"], "first": first,
                                              "pos": list(lm["pos"])})


def validate_name(world: "World", person, params) -> str | None:
    lid, name = params.get("landmark"), params.get("name")
    if lid not in by_id(world):
        return f"no such landmark '{lid}'"
    if not places(person).get(lid, {}).get("seen"):
        return "you haven't seen that place"
    if not isinstance(name, str) or not name.strip() or len(name.strip()) > MAX_NAME:
        return f"a name must be 1-{MAX_NAME} characters"
    return None


def apply_name(world: "World", person, params) -> None:
    lid, name = params["landmark"], params["name"].strip()
    places(person)[lid]["name"] = name
    b = band(world, person.id)
    book = names(world).setdefault(lid, {})
    fresh = b not in book
    book.setdefault(b, name)
    world.emit("named_place", person.id, {"landmark": lid, "name": name, "kind": by_id(world)[lid]["kind"],
                                          "band": b, "adopted": fresh})


def tell(world: "World", speaker, listener) -> list[dict]:
    """In talk: up to TELL_PER_TALK named places the speaker knows and the listener has no name for."""
    told = []
    theirs = places(listener)
    for lid, entry in sorted(places(speaker).items()):
        if not entry.get("name") or theirs.get(lid, {}).get("name"):
            continue
        t = theirs.setdefault(lid, {"seen": False, "from": speaker.id, "name": None})
        t["name"] = entry["name"]
        t["from"] = t.get("from") or speaker.id
        lm = by_id(world)[lid]
        told.append({"landmark": lid, "name": entry["name"], "kind": lm["kind"], "pos": list(lm["pos"])})
        if len(told) >= TELL_PER_TALK:
            break
    return told


def view(world: "World", person) -> dict:
    """For the observation: the places this person knows of, seen or heard about."""
    out = {}
    for lid, entry in sorted(places(person).items()):
        lm = by_id(world)[lid]
        out[lid] = {"kind": lm["kind"], "about": describe(lm), "pos": list(lm["pos"]), "seen": bool(entry.get("seen")),
                    "visited": bool(entry.get("visited")), "name": entry.get("name"), "heard_from": entry.get("from"),
                    **({"built_by": lm["built_by"]} if "built_by" in lm else {})}
    return out
