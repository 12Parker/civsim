"""A1-A5 of docs/realms-plan.md: arcana, magic with hard rules and old legends (an "arcana" section in the world).

**Lodes.** Seven materials each hold one power. You need the talent for a lode (most people have none; a few have
one; very rare people have all seven). `attune {lode}` takes one unit of it into your reserve (3 points, at most 9).
`burn {lode, on}` turns its power on or off; while it burns it costs 1 point every BURN_EVERY turns (half as often
on a leyline, nothing at a node of power). When the reserve runs out, the power goes out.

| lode | power | while it burns |
|---|---|---|
| tin | keen | see further; below, see as if by torchlight |
| copper | hush | animals don't notice you: they won't attack you |
| iron | heft | carry more; work on a monument counts double |
| silver | mending | heal, and heal someone next to you |
| gold | far-speaking | talk to anyone of your band, however far |
| moonstone | far sight | see much further |
| ember | kindling | warm in any cold |

**Mastery.** Every turn a power burns is practice; at 20, 60 and 150 turns it grows a level (stronger, cheaper).

**Places of power.** Remarkable places (standing stones, peaks, hot springs, crystal caverns, waterfalls, glaciers)
are nodes; leylines join each node to its nearest two. Three or more people with a talent can hold a `ritual` at a
node: **ward** (animals keep away from there for a long while) or **bless** (the land around springs back to full).

**Heirlooms.** A master (level 2) at a node can `enchant` something they made (a design item) with a lode, using 2
of it: whoever carries the heirloom has that power without talent or reserve. Heirlooms are rare (a few per world),
remembered by name with every holder, and they grip whoever carries them (a pull that grows and is felt).

Talent is decided per person from the world's seed and their id (not `world.rng`), and children may inherit a
parent's talent. Nothing here runs unless the world has an `arcana` section.
"""
from __future__ import annotations

import random
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from civsim.world.world import World

WHERE = {"tin": "hills and caves", "copper": "copper hills (as copper ore)", "iron": "peaks, hills and caves",
         "silver": "deep in caves", "gold": "deep in caves", "moonstone": "copper hills", "ember": "hot springs"}
LODES = {
    "tin": {"power": "keen", "does": "see 3 tiles further (more with mastery); below ground, see as if by torchlight",
            "colour": "#cfe3ee"},
    "copper": {"power": "hush", "does": "animals don't notice you: they won't attack you", "colour": "#e0873a",
               "item": "copper_ore"},
    "iron": {"power": "heft", "does": "carry 4 more things per level; your work on a monument counts double",
             "colour": "#9aa3ad"},
    "silver": {"power": "mending", "does": "heal 1 every few turns, and heal someone next to you", "colour": "#e8eef5"},
    "gold": {"power": "far-speaking", "does": "talk to anyone of your band, however far away", "colour": "#f2c84b"},
    "moonstone": {"power": "far sight", "does": "see 5 tiles further (more with mastery)", "colour": "#b9c6ff"},
    "ember": {"power": "kindling", "does": "warm in any cold, the fire within", "colour": "#ff6a3d"},
}
RESOURCES = {                                  # what each lode is, as a resource (tin, copper ore, moonstone may exist)
    "tin": {"regen_every": 0, "properties": ["metal", "heavy"]},
    "iron": {"regen_every": 0, "properties": ["metal", "heavy", "hard"]},
    "silver": {"regen_every": 0, "properties": ["metal", "glassy"]},
    "gold": {"regen_every": 0, "properties": ["metal", "heavy"]},
    "moonstone": {"regen_every": 0, "properties": ["arcane", "hard", "glassy"]},
    "ember": {"regen_every": 0, "properties": ["warm"]},
}
TALENT = {"one": 0.15, "all": 0.015, "inherit": 0.3}
UNIT, MAX_RESERVE, BURN_EVERY = 3, 9, 4
MASTERY = (20, 60, 150)
NODE_KINDS = ("standing stones", "peak", "hot springs", "crystal cavern", "waterfall", "glacier", "glowworm grotto")
NODE_RANGE = 1                                 # how close to a node counts as "at" it
RITUALS = {"ward": {"radius": 6, "turns": 400, "does": "animals keep away from this place for a long while"},
           "bless": {"radius": 4, "does": "the land around springs back to full"}}
RITUAL_PEOPLE, RITUAL_WAIT = 3, 60
MAX_HEIRLOOMS = 6
ENCHANT_COST = 2
GRIP_FELT = (60, 200, 500)                     # turns carried when the pull is first felt, grows, and possesses
WAKE_AFTER, WAKE_CHECK, WILD_RADIUS = 300, 25, 5   # A6: a place of power left alone this long wakes
WAKE_SPREAD, MAX_AWAKE = 600, 3                    # each place its own extra wait; never more than 3 awake at once


def enabled(world: "World") -> bool:
    return bool(world.spec.get("arcana"))


def lodes(world) -> dict:
    return world.spec["arcana"].get("lodes") or LODES


def item_of(world, lode) -> str:
    """What you carry to attune a lode (copper is mined as copper ore)."""
    return lodes(world)[lode].get("item", lode)


# ---------------------------------------------------------------- talent, reserves, mastery

def talent(world, person) -> list:
    t = person.__dict__.get("talent")
    if t is None:
        t = person.__dict__["talent"] = _born_with(world, person)
    return t


def _born_with(world, person) -> list:
    rates = {**TALENT, **(world.spec["arcana"].get("talent") or {})}
    rng = random.Random(f"arcana:{world.seed}:{person.id}")
    names = sorted(lodes(world))
    parents = [world.people[p] for p in (getattr(person, "parents", None) or ()) if p in world.people]
    inherited = sorted({l for p in parents for l in p.__dict__.get("talent", [])})
    if inherited and rng.random() < rates["inherit"]:
        return [rng.choice(inherited)]
    homeland = world.spec["arcana"].get("leaning", {}).get(str(_band(world, person.id)))    # R2: a people's lode
    r = rng.random()
    if r < rates["all"]:
        return names
    if r < rates["all"] + rates["one"]:
        return [homeland if homeland in names and rng.random() < 0.5 else rng.choice(names)]
    return []


def _band(world, pid) -> int:
    from civsim.world import landmarks
    return landmarks.band(world, pid)


def reserves(person) -> dict:
    return person.__dict__.setdefault("reserves", {})


def burning(person) -> list:
    return person.__dict__.setdefault("burning", [])


def practice(person) -> dict:
    return person.__dict__.setdefault("practice", {})


def mastery(person, lode) -> int:
    n = practice(person).get(lode, 0)
    return sum(1 for m in MASTERY if n >= m)


def level(world, person, lode) -> int:
    """How strong a power is in this person right now: 0 (off), 1-4."""
    if not enabled(world):
        return 0
    lv = 1 + mastery(person, lode) if lode in person.__dict__.get("burning", ()) else 0
    if any(heirlooms(world).get(item, {}).get("lode") == lode for item, n in person.inventory.items()
           if n and item.startswith("h:")):
        lv = max(lv, 1)
    return lv


# ---------------------------------------------------------------- places of power

def nodes(world) -> list:
    return world.spec["arcana"].get("nodes", [])


def ley(world) -> set:
    """Tiles on a leyline: each node joined to its nearest two, drawn straight across the map."""
    s = world.__dict__.get("_ley")
    if s is None:
        s = world.__dict__["_ley"] = ley_tiles(nodes(world))
    return s


def ley_tiles(node_list: list) -> set:
    out, pts = set(), [tuple(n["pos"]) for n in node_list]
    for a in pts:
        near = sorted((p for p in pts if p != a), key=lambda p: ((p[0] - a[0]) ** 2 + (p[1] - a[1]) ** 2, p))[:2]
        for b in near:
            steps = max(abs(b[0] - a[0]), abs(b[1] - a[1])) * 2 or 1
            for i in range(steps + 1):
                out.add((round(a[0] + (b[0] - a[0]) * i / steps), round(a[1] + (b[1] - a[1]) * i / steps)))
    return out


def node_at(world, pos):
    n = next((n for n in nodes(world) if world.distance(tuple(n["pos"]), tuple(pos)) <= NODE_RANGE), None)
    if n is None and world.spec.get("works"):                # G2: a temple, or a mage tower, is a place of power
        b = next(iter(world.buildings_near(tuple(pos), "power_place")), None)
        if b is not None:
            n = {"pos": list(b.pos), "kind": b.type.replace("_", " ")}
    return n


def place_of_power(world, pos) -> str | None:
    if node_at(world, pos):
        return "node"
    return "ley" if tuple(pos) in ley(world) else None


def pick_nodes(landmarks: list, magic_stones: list) -> list:
    """For world-gen: the places of power among the world's landmarks (and the standing stones of --magic)."""
    out = [{"pos": list(lm["pos"]), "kind": lm["kind"], "landmark": lm["id"]} for lm in landmarks
           if lm.get("kind") in NODE_KINDS]
    seen = {tuple(n["pos"]) for n in out}
    for p in magic_stones:
        if tuple(p) not in seen:
            out.append({"pos": list(p), "kind": "standing stones"})
    return out


# ---------------------------------------------------------------- actions

def validate_attune(world, person, params) -> str | None:
    if not enabled(world):
        return "there is no magic in this world"
    lode = params.get("lode")
    if lode not in lodes(world):
        return f"lode must be one of {', '.join(lodes(world))}"
    if lode not in talent(world, person):
        return f"you have no talent for {lode}"
    if person.count(item_of(world, lode)) < 1:
        return f"you need {item_of(world, lode)} to attune"
    if reserves(person).get(lode, 0) + UNIT > MAX_RESERVE:
        return f"your {lode} reserve is full"
    return None


def apply_attune(world, person, params) -> None:
    lode = params["lode"]
    person.remove(item_of(world, lode), 1)
    r = reserves(person)
    first = lode not in r
    r[lode] = r.get(lode, 0) + UNIT
    world.emit("attuned", person.id, {"lode": lode, "reserve": r[lode], "first": first,
                                      "power": lodes(world)[lode]["power"]})


def validate_burn(world, person, params) -> str | None:
    if not enabled(world):
        return "there is no magic in this world"
    lode, on = params.get("lode"), params.get("on", True)
    if lode not in lodes(world):
        return f"lode must be one of {', '.join(lodes(world))}"
    if lode not in talent(world, person):
        return f"you have no talent for {lode}"
    if on and lode in burning(person):
        return f"{lode} is already burning"
    if not on and lode not in burning(person):
        return f"{lode} isn't burning"
    if on and reserves(person).get(lode, 0) <= 0:
        return f"no {lode} in you: attune some first"
    return None


def apply_burn(world, person, params) -> None:
    lode, on = params["lode"], params.get("on", True)
    if on:
        burning(person).append(lode)
        person.__dict__.setdefault("burn_since", {})[lode] = world.turn
    else:
        burning(person).remove(lode)
    world.emit("burning" if on else "stopped_burning", person.id,
               {"lode": lode, "power": lodes(world)[lode]["power"], "reserve": reserves(person).get(lode, 0)})


def rituals(world) -> dict:
    return world.__dict__.setdefault("rituals", {})


def validate_ritual(world, person, params) -> str | None:
    if not enabled(world):
        return "there is no magic in this world"
    kind = params.get("kind")
    if kind not in RITUALS:
        return f"kind must be one of {', '.join(RITUALS)}"
    if not talent(world, person):
        return "only someone with a talent can take part in a ritual"
    n = node_at(world, person.pos)
    if n is None:
        return "rituals are held at a place of power"
    open_ = rituals(world).get(_key(n["pos"]))
    if open_ and open_["kind"] != kind:
        return f"a {open_['kind']} ritual is under way here; join it"
    if open_ and person.id in open_["people"]:
        return "you're already part of this ritual"
    return None


def apply_ritual(world, person, params) -> None:
    n = node_at(world, person.pos)
    key, kind = _key(n["pos"]), params["kind"]
    r = rituals(world).setdefault(key, {"kind": kind, "pos": list(n["pos"]), "started": world.turn, "people": []})
    r["people"].append(person.id)
    world.emit("ritual_joined", person.id, {"kind": kind, "pos": r["pos"], "people": len(r["people"]),
                                            "needs": RITUAL_PEOPLE}, [p for p in r["people"] if p != person.id])
    if len(r["people"]) >= RITUAL_PEOPLE:
        _ritual_done(world, key, r)


def _ritual_done(world, key, r) -> None:
    rule, pos = RITUALS[r["kind"]], tuple(r["pos"])
    if r["kind"] == "ward":
        world.__dict__.setdefault("wards", []).append({"pos": list(pos), "radius": rule["radius"],
                                                        "until": world.turn + rule["turns"], "kind": "ward"})
    elif r["kind"] == "bless":
        for t in world.tiles_within(pos, rule["radius"]):
            for res, mx in t.max_resources.items():
                t.resources[res] = mx
    del rituals(world)[key]
    soothe(world, pos)                                            # A6: a ritual quiets a place that had woken
    world.__dict__.setdefault("rituals_done", []).append({"kind": r["kind"], "pos": list(pos), "turn": world.turn,
                                                          "people": list(r["people"])})
    world.emit("ritual_done", r["people"][0], {"kind": r["kind"], "pos": list(pos), "people": list(r["people"]),
                                               "does": rule["does"]}, r["people"][1:])


def warded(world, pos) -> bool:
    return any(w["until"] > world.turn and world.distance(tuple(w["pos"]), tuple(pos)) <= w["radius"]
               for w in world.__dict__.get("wards", ()))


def heirlooms(world) -> dict:
    return world.__dict__.setdefault("heirlooms", {})


def validate_enchant(world, person, params) -> str | None:
    if not enabled(world):
        return "there is no magic in this world"
    lode, item = params.get("lode"), params.get("item")
    if lode not in talent(world, person):
        return f"you have no talent for {lode}"
    if mastery(person, lode) < 2:
        return f"only a master of {lode} can bind it into something (practice more)"
    if not isinstance(item, str) or not item.startswith("d:") or person.count(item) < 1:
        return "enchant something you carry that was made from a design (d:...)"
    if person.count(item_of(world, lode)) < ENCHANT_COST:
        return f"you need {ENCHANT_COST} {item_of(world, lode)}"
    if node_at(world, person.pos) is None:
        return "things are bound at a place of power"
    if len(heirlooms(world)) >= MAX_HEIRLOOMS:
        return "the world will hold no more such things"
    name = params.get("name")
    if name is not None and (not isinstance(name, str) or not name.strip() or len(name) > 40):
        return "name must be 1-40 characters"
    return None


def apply_enchant(world, person, params) -> None:
    lode, item = params["lode"], params["item"]
    person.remove(item, 1)
    person.remove(item_of(world, lode), ENCHANT_COST)
    hid = f"h:{len(heirlooms(world)) + 1}"
    base = (world.__dict__.get("designs") or {}).get(item, {})
    name = (params.get("name") or "").strip() or f"the {lodes(world)[lode]['power']} {base.get('form', 'thing')}"
    h = {"id": hid, "name": name, "lode": lode, "power": lodes(world)[lode]["power"], "base": item,
         "maker": person.id, "made": world.turn, "pos": list(person.pos), "holders": [[person.id, world.turn]]}
    heirlooms(world)[hid] = h
    person.add(hid, 1)
    world.emit("enchanted", person.id, {k: h[k] for k in ("id", "name", "lode", "power", "base")})


def _key(pos) -> str:
    return f"{pos[0]},{pos[1]}"


# ---------------------------------------------------------------- each turn

def tick(world: "World") -> None:
    """Powers burn their reserves down and grow with practice; mending heals; heft lets you carry more;
    heirlooms grip their holders; rituals left half-done fade; wards wear off."""
    for pid in world.living_ids():
        p = world.people[pid]
        talent(world, p)
        here = place_of_power(world, p.pos)
        for lode in list(p.__dict__.get("burning", ())):
            pr = practice(p)
            before = mastery(p, lode)
            pr[lode] = pr.get(lode, 0) + 1
            if mastery(p, lode) > before:
                if mastery(p, lode) >= 2:
                    p.__dict__["magus"] = True                 # A3: a master: drawn as a mage
                world.emit("mastery", pid, {"lode": lode, "level": mastery(p, lode), "power": lodes(world)[lode]["power"]})
            every = BURN_EVERY * (2 if here == "ley" else 1) + mastery(p, lode)
            if here != "node" and (world.turn - p.__dict__.get("burn_since", {}).get(lode, 0)) % every == every - 1:
                r = reserves(p)
                r[lode] = r.get(lode, 0) - 1
                if r[lode] <= 0:
                    r[lode] = 0
                    burning(p).remove(lode)
                    world.emit("burned_out", pid, {"lode": lode, "power": lodes(world)[lode]["power"]})
        heft = 4 * level(world, p, "iron")
        if p.__dict__.get("heft", 0) != heft:
            p.__dict__["heft"] = heft
        mend = level(world, p, "silver")
        if mend and world.turn % max(1, 4 - mend) == 0:
            if p.health < world.body.max_health:
                p.health += 1
            for q in world.living_ids():
                o = world.people[q]
                if q != pid and o.health < world.body.max_health and world.distance(o.pos, p.pos) <= 1:
                    o.health += 1
                    world.emit("mended", pid, {"who": q, "health": o.health}, [q])
                    break
    if world.turn % 5 == 0:
        _hoards(world)
    _heirloom_tick(world)
    for key, r in list(rituals(world).items()):
        if world.turn - r["started"] > RITUAL_WAIT:
            del rituals(world)[key]
            world.emit("ritual_faded", r["people"][0], {"kind": r["kind"], "pos": r["pos"], "people": len(r["people"])},
                       r["people"][1:])
    if world.__dict__.get("wards"):
        world.__dict__["wards"] = [w for w in world.__dict__["wards"] if w["until"] > world.turn]
    if world.turn % WAKE_CHECK == 0:
        _wild(world)


def awake(world) -> dict:
    return world.__dict__.setdefault("awake_nodes", {})


def _wild(world) -> None:
    for key in sorted(awake(world), key=lambda k: (awake(world)[k]["since"], k))[MAX_AWAKE:]:
        soothe(world, awake(world)[key]["pos"])            # (a world that woke too many before the cap)
    _wake(world)


def _wake(world) -> None:
    """A6, wild magic: a place of power nobody has come near for WAKE_AFTER turns wakes. Glowcaps spring up round it,
    animals near it turn bold (twice as likely to attack), and whoever comes near feels it. A ritual there, or
    people staying near, puts it back to sleep."""
    visits = world.__dict__.setdefault("node_visits", {})
    people = [world.people[q] for q in world.living_ids()]
    for n in nodes(world):
        key, pos = _key(n["pos"]), tuple(n["pos"])
        near = [p for p in people if world.distance(p.pos, pos) <= 8]
        if near:
            visits[key] = world.turn
            if key in awake(world):
                for p in near:                                   # felt by whoever comes close
                    felt = p.__dict__.setdefault("wild_felt", set())
                    if key not in felt:
                        felt.add(key)
                        world.emit("wild_magic_felt", p.id, {"kind": n["kind"], "pos": list(pos)})
            continue
        import zlib
        wait = WAKE_AFTER + zlib.crc32(f"{world.seed}:{key}".encode()) % WAKE_SPREAD
        if key in awake(world) or world.turn - visits.setdefault(key, world.turn) < wait or len(awake(world)) >= MAX_AWAKE:
            continue
        awake(world)[key] = {"pos": list(pos), "kind": n["kind"], "since": world.turn}
        if "glowcaps" in world.resource_types:
            for t in world.tiles_within(pos, 2):
                if world.terrain_by_name[t.terrain].walkable:
                    t.max_resources["glowcaps"] = max(t.max_resources.get("glowcaps", 0), 2)
                    t.resources["glowcaps"] = t.max_resources["glowcaps"]
        for a in world.animals.values():
            if a.alive and world.distance(a.pos, pos) <= WILD_RADIUS:
                a.__dict__["touched"] = True
        world.emit("node_woke", None, {"kind": n["kind"], "pos": list(pos)})


def soothe(world, pos) -> None:
    """A ritual at an awake place of power puts it back to sleep."""
    key = _key(pos)
    if awake(world).pop(key, None) is not None:
        for a in world.animals.values():
            if world.distance(a.pos, tuple(pos)) <= WILD_RADIUS + 3:
                a.__dict__.pop("touched", None)
        world.__dict__.setdefault("node_visits", {})[key] = world.turn
        world.emit("node_soothed", None, {"pos": list(pos)})


def _hoards(world) -> None:
    """A barrow's hoard goes to the first person who stands at it (R3)."""
    for lm in world.spec.get("landmarks", []):
        h = lm.get("hoard")
        if not h or h.get("taken"):
            continue
        for pid in world.living_ids():
            p = world.people[pid]
            if world.distance(p.pos, tuple(lm["pos"])) <= 1 and not p.__dict__.get("depth"):
                hid = f"h:{len(heirlooms(world)) + 1}"
                heirlooms(world)[hid] = {"id": hid, "name": h["name"], "lode": h["lode"],
                                         "power": lodes(world)[h["lode"]]["power"], "base": "barrow", "maker": None,
                                         "made": None, "pos": list(lm["pos"]), "holders": [[pid, world.turn]]}
                p.add(hid, 1)
                h["taken"] = world.turn
                world.emit("hoard_found", pid, {"id": hid, "name": h["name"], "lode": h["lode"],
                                                "power": heirlooms(world)[hid]["power"], "barrow": lm["id"]})
                break


def _heirloom_tick(world) -> None:
    hs = heirlooms(world)
    if not hs:
        return
    for pid in world.living_ids():
        p = world.people[pid]
        for item, n in p.inventory.items():
            if not n or not item.startswith("h:") or item not in hs:
                continue
            h = hs[item]
            if h["holders"][-1][0] != pid:
                h["holders"].append([pid, world.turn])
                world.emit("heirloom_passed", pid, {"id": item, "name": h["name"], "from": h["holders"][-2][0]})
            grip = p.__dict__.setdefault("grip", {})
            grip[item] = grip.get(item, 0) + 1
            if grip[item] in GRIP_FELT:
                world.emit("heirloom_grip", pid, {"id": item, "name": h["name"], "power": h["power"],
                                                  "strength": GRIP_FELT.index(grip[item]) + 1})


# ---------------------------------------------------------------- hooks for the rest of the world

def sight_bonus(world, person) -> int:
    t, m = level(world, person, "tin"), level(world, person, "moonstone")
    return (2 + t if t else 0) + (3 + 2 * m if m else 0)


def keen_below(world, person) -> bool:
    return level(world, person, "tin") > 0


def hushed(world, person) -> bool:
    return level(world, person, "copper") > 0


def far_speaker(world, person, other) -> bool:
    return level(world, person, "gold") > 0 and _band(world, person.id) == _band(world, other.id)


def kindled(world, person) -> bool:
    return level(world, person, "ember") > 0


def labour_bonus(world, person) -> int:
    return 1 if level(world, person, "iron") else 0


def view(world, person) -> dict:
    """What a person knows of their own magic, and of the places of power near them."""
    t = talent(world, person)
    out = {"talent": list(t), "reserves": {k: v for k, v in sorted(reserves(person).items()) if v},
           "burning": list(burning(person)), "mastery": {l: mastery(person, l) for l in t if practice(person).get(l)},
           "here": place_of_power(world, person.pos)}
    near = sorted(nodes(world), key=lambda n: world.distance(tuple(n["pos"]), person.pos))[:3]
    out["nodes"] = [{"pos": n["pos"], "kind": n["kind"], "dist": world.distance(tuple(n["pos"]), person.pos)} for n in near]
    out["rituals"] = [{"kind": r["kind"], "pos": r["pos"], "people": len(r["people"]), "needs": RITUAL_PEOPLE}
                      for r in rituals(world).values() if world.distance(tuple(r["pos"]), person.pos) <= 40]
    held = [hid for hid, n in person.inventory.items() if n and hid.startswith("h:") and hid in heirlooms(world)]
    if held:
        out["heirlooms"] = {h: {k: heirlooms(world)[h][k] for k in ("name", "power", "lode")} for h in held}
    return out


def snapshot(world) -> dict:
    return {"heirlooms": {k: dict(v, holders=[list(x) for x in v["holders"]]) for k, v in sorted(heirlooms(world).items())},
            "rituals": [dict(r, people=list(r["people"])) for _, r in sorted(rituals(world).items())],
            "wards": [dict(w) for w in world.__dict__.get("wards", [])],
            "rituals_done": [dict(r) for r in world.__dict__.get("rituals_done", [])][-20:],
            "awake": [dict(v) for _, v in sorted(awake(world).items())]}
