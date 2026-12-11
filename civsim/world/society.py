"""L5 of docs/longrun-plan.md: inheritance, standing and leaders, customs (spec section "society", off by default).

    "society": {"inherit": true, "leaders": true, "customs": true}

- **Inheritance:** when someone dies, what they carry and the buildings they own pass to their living children
  (shared out in turn), or else to the nearest living member of their band; wealth no longer vanishes at a death.
- **Standing:** deeds earn standing in your band, worked out by the world from what happens (teaching, giving,
  building, finishing a monument, making art, naming a place, writing); it fades a little each day.
- **Leaders:** at dawn each band's leader is its adult with the most standing (and at least some). A change is an
  event everyone in the band hears.
- **Customs:** `propose_custom {text}` puts a custom to your band; `support_custom {custom}` backs one. With enough
  support (half the band's adults, at least 3; the leader's counts double) it becomes the band's custom,
  which every member sees from then on. Proposals lapse after 3 days; a band keeps its 12 newest customs. The
  world doesn't enforce what a custom says: people choose to keep it (or not).

- **Peoples and their dealings** ("relations"): every pair of peoples has a standing with each other that gifts,
  trades, talk and teaching across the line raise (a gift to the other people's leader counts three times: the way
  to make peace) and that settlements crowding each other's land lower; each day it drifts back towards nothing.
  Past +20 the two become allies, past -15 they fall into a feud (they leave it once back above -5, and an
  alliance ends below +10); everyone of both peoples hears of it and sees where their people stand.

- **What things are worth** ("market"): every completed trade says what one thing fetched in another; the world
  keeps a running estimate of each good's worth from them, measured in the good that changes hands most often
  (which in effect becomes the currency), and people see it.

All of it is deterministic (no randomness), so it can be turned on without changing anything else.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from civsim.world.world import World

DEEDS = {"talked": 0.0, "gave": 1.0, "built": 1.5, "monument_finished": 4.0, "art_made": 1.0, "named_place": 1.0,
         "wrote": 1.5, "taught": 2.0, "contributed": 0.5, "settlement_founded": 3.0, "read": 0.2,
         "stronghold_claimed": 3.0, "dungeon_cleared": 3.0,
         "took_apprentice": 1.0, "apprentice_rose": 1.0, "order_filled": 0.5, "lesson": 0.2,
         "project_stage": 0.3, "project_done": 2.0,
         "guild_joined": 1.0,   # day worlds (W3, W5, R3)
         "limit_broken": -1.5}  # B2: taking more than your people's limit from a commons, seen
FADE = 0.97                    # per day
TIES = {"gave": 2.0, "trade_completed": 2.0, "talked": 0.3}         # between members of different peoples
ALLY, UNALLY, FEUD, UNFEUD, DRIFT, CROWD_TILES, CROWD = 20.0, 10.0, -15.0, -5.0, 0.95, 20, 1.0
MAX_CUSTOMS, PROPOSAL_DAYS, MAX_TEXT = 12, 3, 120


def cfg(world: "World") -> dict:
    return world.spec.get("society") or {}


def enabled(world: "World", part: str | None = None) -> bool:
    c = cfg(world)
    return bool(c) and (part is None or bool(c.get(part, True)))


def state(world: "World") -> dict:
    st = world.__dict__.setdefault("society", {"standing": {}, "leaders": {}, "customs": {}, "proposals": {}, "next": 1})
    st.setdefault("ties", {})                          # "a-b" (a < b) -> {"score", "stance"}
    st.setdefault("worth", {})                         # good -> log worth (relative)
    st.setdefault("traded", {})                        # good -> times it changed hands
    return st


LEARN = 0.25


def _learn_worth(st: dict, give: dict, want: dict) -> None:
    """One trade: sum(give) fetched sum(want). Nudge the log-worths so the two sides come closer to equal."""
    import math
    gv = sum(n * math.exp(st["worth"].get(g, 0.0)) for g, n in give.items())
    wv = sum(n * math.exp(st["worth"].get(g, 0.0)) for g, n in want.items())
    if gv <= 0 or wv <= 0:
        return
    err = math.log(gv) - math.log(wv)                  # > 0: the given side is valued too high
    for g in give:
        st["worth"][g] = round(st["worth"].get(g, 0.0) - LEARN * err / 2, 4)
        st["traded"][g] = st["traded"].get(g, 0) + 1
    for g in want:
        st["worth"][g] = round(st["worth"].get(g, 0.0) + LEARN * err / 2, 4)
        st["traded"][g] = st["traded"].get(g, 0) + 1


def worth(world: "World", top: int = 10) -> dict:
    """{"in": the most traded good, "values": {good: worth in that good}} for the most traded goods."""
    import math
    st = state(world)
    if not st["traded"]:
        return {}
    money = max(st["traded"], key=lambda g: (st["traded"][g], g))
    base = st["worth"].get(money, 0.0)
    goods = sorted(st["traded"], key=lambda g: (-st["traded"][g], g))[:top]
    return {"in": money, "values": {g: round(math.exp(st["worth"].get(g, 0.0) - base), 1) for g in goods}}


def _pair(a: int, b: int) -> str:
    return f"{min(a, b)}-{max(a, b)}"


def band(world: "World", pid: str) -> int:
    from civsim.world import landmarks
    return landmarks.band(world, pid)


# ---------------------------------------------------------------- inheritance

def inherit(world: "World", pid: str) -> None:
    """The dead person's things and buildings go to their heirs (called as they die)."""
    if not enabled(world, "inherit"):
        return
    dead = world.people[pid]
    living = [world.people[q] for q in world.living_ids() if q != pid]
    heirs = sorted((p for p in living if pid in (p.parents or ())), key=lambda p: p.id)
    if not heirs:
        mine = band(world, pid)
        kin = [p for p in living if band(world, p.id) == mine]
        heirs = sorted(kin, key=lambda p: (world.distance(p.pos, dead.pos), p.id))[:1]
    if not heirs:
        return
    shares: dict[str, dict] = {h.id: {} for h in heirs}
    k = 0
    for item in sorted(dead.inventory):
        for _ in range(dead.inventory[item]):
            h = heirs[k % len(heirs)]
            k += 1
            h.inventory[item] = h.inventory.get(item, 0) + 1          # heirs may carry more than they could pick up
            shares[h.id][item] = shares[h.id].get(item, 0) + 1
    dead.inventory.clear()
    homes = sorted(b.id for b in world.buildings.values() if b.owner_id == pid)
    for i, bid in enumerate(homes):
        world.buildings[bid].owner_id = heirs[i % len(heirs)].id
    for h in heirs:
        got = shares[h.id]
        owned = [bid for i, bid in enumerate(homes) if heirs[i % len(heirs)].id == h.id]
        if got or owned:
            world.emit("inherited", h.id, {"from": pid, "items": got, "buildings": owned}, [h.id])


# ---------------------------------------------------------------- standing, leaders, proposals (end of turn)

def tick(world: "World", events) -> None:
    st = state(world)
    standing = st["standing"]
    for e in events:
        w = DEEDS.get(e.kind)
        if e.kind == "limit_broken" and not e.data.get("seen"):         # B2: only when someone saw it
            w = None
        if e.kind == "talked" and e.data.get("topic"):                 # teaching is talk with a recipe
            w = DEEDS["taught"]
        if w and e.actor in world.people:
            standing[e.actor] = round(standing.get(e.actor, 0.0) + w, 3)
        if e.kind == "guild_formed":                                   # a guild's founders each gain standing
            for q in e.data.get("members", ()):
                if q in world.people:
                    standing[q] = round(standing.get(q, 0.0) + 1.5, 3)
        if e.kind == "project_done":                                   # K6: every maker shares in it
            for q in e.data.get("makers", ()):
                if q != e.actor and q in world.people:
                    standing[q] = round(standing.get(q, 0.0) + DEEDS["project_done"], 3)
        if e.kind == "trade_completed" and enabled(world, "market"):
            _learn_worth(st, e.data.get("give") or {}, e.data.get("want") or {})
        if enabled(world, "relations") and e.kind in TIES and e.actor in world.people:
            other = e.data.get("to") if e.kind != "trade_completed" else (
                e.data.get("from") if e.data.get("from") != e.actor else e.data.get("to"))
            if other in world.people:
                a, b = band(world, e.actor), band(world, other)
                if a != b:
                    w2 = TIES[e.kind] * (3 if e.kind == "gave" and st["leaders"].get(b) == other else 1)
                    if e.kind == "talked" and e.data.get("topic"):
                        w2 = 1.0                                       # teaching across the line
                    tie = st["ties"].setdefault(_pair(a, b), {"score": 0.0, "stance": None})
                    tie["score"] = round(tie["score"] + w2, 3)
    _landfalls(world, st)
    if enabled(world, "apprentices"):
        _watching(world, events)
    if enabled(world, "festivals") and world.turn % world.day_length == world.day_length // 2:
        _festivals(world, st)
    if world.turn % world.day_length:
        return
    for pid in list(standing):                                        # a new day: standing fades; the dead's goes
        p = world.people.get(pid)
        if p is None or not p.alive:
            del standing[pid]
        else:
            standing[pid] = round(standing[pid] * FADE, 3)
    if enabled(world, "leaders"):
        _choose_leaders(world, st)
    if enabled(world, "relations"):
        _dealings(world, st)
    day = world.turn // world.day_length
    for cid, pr in list(st["proposals"].items()):
        if day - pr["day"] >= PROPOSAL_DAYS:
            del st["proposals"][cid]
            world.emit("custom_lapsed", pr["by"], {"custom": cid, "text": pr["text"]}, [pr["by"]])


# ---------------------------------------------------------------- learning by watching

WATCH_RANGE, WATCH_TIMES = 3, 2            # within sight of the work (1 tile fired 0 times in 800 realms turns)


def _watching(world: "World", events) -> None:
    """Knowledge that outlives its makers: someone of the same people next to a maker, who sees the same thing made
    twice, learns to make it (deterministic; counts kept until learned)."""
    seen = world.__dict__.setdefault("_watched", {})
    for e in events:
        if e.kind not in ("crafted", "built") or e.actor not in world.people:
            continue
        recipe = e.data.get("item") or e.data.get("type")
        if recipe not in world.recipes:
            continue
        maker = world.people[e.actor]
        b = band(world, maker.id)
        for q in world.living_ids():
            p = world.people[q]
            if q == maker.id or recipe in p.known_recipes or band(world, q) != b \
                    or world.distance(p.pos, maker.pos) > WATCH_RANGE or p.__dict__.get("depth", 0) != maker.__dict__.get("depth", 0):
                continue
            key = f"{q}|{recipe}"
            seen[key] = seen.get(key, 0) + 1
            if seen[key] >= WATCH_TIMES:
                del seen[key]
                p.known_recipes.add(recipe)
                world.emit("learned_recipe", q, {"recipe": recipe, "from": maker.id, "watching": True}, [maker.id])
    if len(seen) > 20000:                                # (long runs: half-seen things are forgotten)
        seen.clear()


# ---------------------------------------------------------------- festivals (at each season's start)

FESTIVAL_NEAR, FESTIVAL_MIN = 3, 3
FESTIVAL_SEASONS = ("spring", "autumn")   # twice a year (every season swamped the chronicle in the live realms)
LEAD_MARGIN = 1.25                       # a challenger needs this much the leader's standing (+1) to take over


def festival_place(world: "World", b: int):
    """Where a people gathers: its seat (a held castle or keep), else a monument it built, else its settlement."""
    if world.spec.get("strongholds"):
        from civsim.world import strongholds
        seat = strongholds.seats(world).get(b)
        if seat is not None:
            s = next((x for x in strongholds.sites(world).values() if tuple(x["pos"]) == seat), None)
            return tuple(seat), (s or {}).get("name", "their seat")
    for lm in reversed(world.spec.get("landmarks", [])):
        if lm.get("built_by") == b and lm.get("kind") != "settlement":
            return tuple(lm["pos"]), f"the {lm['kind']}"
    s = (world.__dict__.get("settlements") or {}).get(str(b))
    return (tuple(s["pos"]), s["name"]) if s else (None, None)


def festival_day(world: "World") -> bool:
    from civsim.world import ecology
    n = ecology._season_length(world)
    return bool(n) and world.turn % n < world.day_length and ecology.season(world)[0] in FESTIVAL_SEASONS


def _festivals(world: "World", st: dict) -> None:
    """At noon on the first day of each season, a people that has come together at its place holds a festival."""
    if not festival_day(world):
        return
    from civsim.world import ecology, lifecycle
    season = ecology.season(world)[0]
    by_band: dict = {}
    for pid in world.living_ids():
        if lifecycle.is_adult(world, world.people[pid]):
            by_band.setdefault(band(world, pid), []).append(pid)
    for b, members in sorted(by_band.items()):
        pos, name = festival_place(world, b)
        if pos is None:
            continue
        came = sorted(q for q in members if world.distance(world.people[q].pos, pos) <= FESTIVAL_NEAR)
        if len(came) < FESTIVAL_MIN:
            continue
        for q in came:
            st["standing"][q] = round(st["standing"].get(q, 0.0) + 1.0, 3)
        harvest = {}
        if season == "autumn" and (world.spec.get("day") or {}).get("calendar"):   # the harvest home
            harvest = (world.__dict__.get("harvest") or {}).pop(str(b), {})
            for q in sorted(harvest):
                if q in world.people:
                    st["standing"][q] = round(st["standing"].get(q, 0.0) + 1.0, 3)
        world.emit("festival", came[0], {"band": b, "pos": list(pos), "place": name, "season": season,
                                         "came": len(came), "attendees": came,
                                         **({"harvest": sum(harvest.values()), "farmers": sorted(harvest)}
                                            if harvest else {})}, came)


def _choose_leaders(world: "World", st: dict) -> None:
    from civsim.world import lifecycle
    by_band: dict[int, list] = {}
    for pid in world.living_ids():
        p = world.people[pid]
        if lifecycle.is_adult(world, p) and st["standing"].get(pid, 0) > 0:
            by_band.setdefault(band(world, pid), []).append(pid)
    for b in sorted(set(by_band) | set(st["leaders"])):
        cands = by_band.get(b, [])
        new = max(cands, key=lambda q: (st["standing"][q], q)) if cands else None
        old = st["leaders"].get(b)
        if old in cands and new != old and st["standing"][new] < st["standing"][old] * LEAD_MARGIN + 1:
            new = old                                    # a leader keeps the place until someone clearly passes them
        if new == old:
            continue
        if new is None:
            del st["leaders"][b]
        else:
            st["leaders"][b] = new
        members = [q for q in world.living_ids() if band(world, q) == b]
        world.emit("leader_changed", new or old, {"band": b, "leader": new, "was": old,
                                                  "standing": st["standing"].get(new, 0) if new else 0}, members)


def _dealings(world: "World", st: dict) -> None:
    """A new day: crowding lowers ties between peoples, ties drift back, and stances change past their marks."""
    from civsim.world import works
    towns = sorted(works.settlements(world).values(), key=lambda t: str(t.get("pos")))
    for i, t in enumerate(towns):
        for u in towns[i + 1:]:
            if t.get("band") is None or u.get("band") is None or t["band"] == u["band"]:
                continue
            if world.distance(tuple(t["pos"]), tuple(u["pos"])) <= CROWD_TILES:
                tie = st["ties"].setdefault(_pair(t["band"], u["band"]), {"score": 0.0, "stance": None})
                tie["score"] = round(tie["score"] - CROWD, 3)
    _visits(world, st, towns)
    for key in sorted(st["ties"]):
        tie = st["ties"][key]
        tie["score"] = round(tie["score"] * DRIFT, 3)
        was, s = tie["stance"], tie["score"]
        now = ("allies" if s >= ALLY or (was == "allies" and s >= UNALLY) else
               "feud" if s <= FEUD or (was == "feud" and s <= UNFEUD) else None)
        if now == was:
            continue
        tie["stance"] = now
        a, b = (int(x) for x in key.split("-"))
        members = [q for q in world.living_ids() if band(world, q) in (a, b)]
        kind = {"allies": "alliance_made", "feud": "feud_began"}.get(now) or {"allies": "alliance_ended", "feud": "feud_ended"}[was]
        world.emit(kind, st["leaders"].get(a) or st["leaders"].get(b), {"peoples": [a, b], "score": s}, members)


VISIT_TILES, VISIT_TIES, VISIT_AGAIN_DAYS = 3, 2.0, 5
SEA_TURNS, FAR_SHORE = 8, 25


def _landfalls(world: "World", st: dict) -> None:
    """L7: someone coming ashore after SEA_TURNS or more on the water, more than FAR_SHORE tiles from any of their
    people's settlements, has made landfall on a far shore (an event; the newest 50 are kept)."""
    from civsim.world import works
    sea = st.setdefault("at_sea", {})
    towns = list(works.settlements(world).values())
    for pid in world.living_ids():
        p = world.people[pid]
        if not world.walkable(p.pos):
            sea[pid] = sea.get(pid, 0) + 1
            continue
        n = sea.pop(pid, 0)
        if n < SEA_TURNS:
            continue
        mine = band(world, pid)
        homes = [t for t in towns if t.get("band") == mine]
        if not homes or any(world.distance(p.pos, tuple(t["pos"])) <= FAR_SHORE for t in homes):
            continue                                     # (a people with no settlement has no home to be far from)
        falls = st.setdefault("landfalls", [])
        falls.append({"by": pid, "pos": list(p.pos), "turn": world.turn, "band": mine})
        del falls[:-50]
        world.emit("landfall", pid, {"pos": list(p.pos), "band": mine, "turns_at_sea": n}, [pid])
    for pid in [q for q in sea if not world.people[q].alive]:
        del sea[pid]


def _visits(world: "World", st: dict, towns: list) -> None:
    """L7: someone standing in another people's settlement at dawn is visiting: the two peoples' ties grow, and
    the hosts hear the visitor's people's customs (news from afar). The same visitor counts once in 5 days."""
    seen = st.setdefault("visits", {})                 # "person@settlement" -> day
    day = world.turn // world.day_length
    for pid in world.living_ids():
        p, mine = world.people[pid], band(world, pid)
        for t in towns:
            if t.get("band") in (None, mine) or world.distance(p.pos, tuple(t["pos"])) > VISIT_TILES:
                continue
            key = f"{pid}@{t.get('name')}"
            if day - seen.get(key, -99) < VISIT_AGAIN_DAYS:
                continue
            seen[key] = day
            tie = st["ties"].setdefault(_pair(mine, t["band"]), {"score": 0.0, "stance": None})
            tie["score"] = round(tie["score"] + VISIT_TIES, 3)
            news = [c["text"] for c in st["customs"].get(mine, [])][-3:]
            heard = st.setdefault("news", {}).setdefault(t["band"], {})
            heard[mine] = {"day": day, "by": pid, "customs": news}
            hosts = [q for q in world.living_ids() if band(world, q) == t["band"]
                     and world.distance(world.people[q].pos, tuple(t["pos"])) <= 6]
            world.emit("visited", pid, {"settlement": t.get("name"), "hosts": t["band"], "from": mine,
                                        "news": news}, hosts)
    for key in [k for k, d in seen.items() if day - d > VISIT_AGAIN_DAYS]:
        del seen[key]


def stance(world: "World", a: int, b: int) -> str | None:
    return (state(world)["ties"].get(_pair(a, b)) or {}).get("stance")


def leader(world: "World", pid: str) -> str | None:
    return state(world)["leaders"].get(band(world, pid))


# ---------------------------------------------------------------- customs (actions)

def _adults_in(world: "World", b: int) -> int:
    from civsim.world import lifecycle
    return sum(1 for q in world.living_ids() if band(world, q) == b and lifecycle.is_adult(world, world.people[q]))


def needed(world: "World", b: int) -> int:
    return max(3, -(-_adults_in(world, b) // 2))        # half the band's adults (a third was too easy: the live realms
                                                         # adopted all 14 customs put to them in 230 turns)


def validate_propose(world, person, params) -> str | None:
    if not enabled(world, "customs"):
        return "there are no customs in this world"
    text = params.get("text")
    if not isinstance(text, str) or not text.strip() or len(text) > MAX_TEXT:
        return f"text must be 1-{MAX_TEXT} characters"
    lim = params.get("limit")
    if lim is not None:                                   # B2: a limit on taking from a commons
        from civsim.world import commons
        if not commons.enabled(world):
            return "there are no commons to limit in this world"
        if not isinstance(lim, dict) or lim.get("resource") not in world.resource_types \
                or not isinstance(lim.get("per_day"), int) or not 1 <= lim["per_day"] <= 50:
            return 'a limit is {"resource": R, "per_day": 1-50}'
    b = band(world, person.id)
    if any(pr["band"] == b and pr["text"].lower() == text.strip().lower() for pr in state(world)["proposals"].values()):
        return "that's already been put to your people"
    if sum(1 for pr in state(world)["proposals"].values() if pr["by"] == person.id) >= 2:
        return "you already have two customs waiting for support"
    return None


def apply_propose(world, person, params) -> None:
    st = state(world)
    cid = f"c:{st['next']}"
    st["next"] += 1
    b = band(world, person.id)
    lim = params.get("limit")
    st["proposals"][cid] = {"id": cid, "by": person.id, "band": b, "text": params["text"].strip(),
                            "supporters": [person.id], "day": world.turn // world.day_length,
                            **({"limit": dict(lim)} if lim else {})}
    members = [q for q in world.living_ids() if band(world, q) == b and q != person.id]
    world.emit("custom_proposed", person.id, {"custom": cid, "text": params["text"].strip(), "band": b,
                                              **({"limit": dict(lim)} if lim else {})}, members)
    _maybe_adopt(world, cid)


def validate_support(world, person, params) -> str | None:
    if not enabled(world, "customs"):
        return "there are no customs in this world"
    pr = state(world)["proposals"].get(params.get("custom"))
    if pr is None:
        return "no such custom is waiting for support"
    if pr["band"] != band(world, person.id):
        return "that custom was put to another people"
    if person.id in pr["supporters"]:
        return "you already support it"
    return None


def apply_support(world, person, params) -> None:
    cid = params["custom"]
    pr = state(world)["proposals"][cid]
    pr["supporters"].append(person.id)
    world.emit("custom_supported", person.id, {"custom": cid, "text": pr["text"]}, [pr["by"]])
    _maybe_adopt(world, cid)


def _maybe_adopt(world: "World", cid: str) -> None:
    st = state(world)
    pr = st["proposals"][cid]
    lead = st["leaders"].get(pr["band"])
    votes = len(pr["supporters"]) + (1 if lead in pr["supporters"] else 0)
    if votes < needed(world, pr["band"]):
        return
    del st["proposals"][cid]
    customs = st["customs"].setdefault(pr["band"], [])
    customs.append({"id": cid, "text": pr["text"], "by": pr["by"], "day": world.turn // world.day_length,
                    "supporters": len(pr["supporters"]), **({"limit": pr["limit"]} if pr.get("limit") else {})})
    forgotten = customs[:-MAX_CUSTOMS]
    del customs[:-MAX_CUSTOMS]
    members = [q for q in world.living_ids() if band(world, q) == pr["band"]]
    world.emit("custom_adopted", pr["by"], {"custom": cid, "text": pr["text"], "band": pr["band"],
                                            "forgotten": [c["text"] for c in forgotten]}, members)


# ---------------------------------------------------------------- for minds and viewers

def view(world: "World", person) -> dict:
    st, b = state(world), band(world, person.id)
    lead = st["leaders"].get(b)
    fest = None
    if enabled(world, "festivals") and festival_day(world) and world.turn % world.day_length <= world.day_length // 2:
        pos, name = festival_place(world, b)
        if pos is not None:
            fest = {"pos": list(pos), "place": name}
    return {**({"festival_today": fest} if fest else {}),
            "leader": ({"id": lead, "name": world.people[lead].name} if lead else None),
            "my_standing": round(st["standing"].get(person.id, 0.0), 1),
            **({"worth": worth(world)} if enabled(world, "market") and st["traded"] else {}),
            **({"news": {(world.spec.get("peoples") or {}).get(str(o), {}).get("name", f"band {o}"): n["customs"]
                         for o, n in sorted((st.get("news") or {}).get(b, {}).items()) if n["customs"]}}
               if (st.get("news") or {}).get(b) else {}),
            "customs": [c["text"] for c in st["customs"].get(b, [])],
            **({"peoples": {o: {**t, "name": (world.spec.get("peoples") or {}).get(str(o), {}).get("name", f"band {o}")}
                            for o, t in _ties_of(st, b).items()}} if enabled(world, "relations") else {}),
            "proposals": {cid: {"text": pr["text"], "by": world.people[pr["by"]].name, "support": len(pr["supporters"]),
                                "needed": needed(world, b), "mine": person.id in pr["supporters"],
                                **({"limit": pr["limit"]} if pr.get("limit") else {})}
                          for cid, pr in sorted(st["proposals"].items()) if pr["band"] == b}}


def _ties_of(st: dict, b: int) -> dict:
    """{other people: {"stance", "ties"}} for band b."""
    out = {}
    for key, tie in sorted(st["ties"].items()):
        x, y = (int(v) for v in key.split("-"))
        if b in (x, y):
            out[y if x == b else x] = {"stance": tie["stance"], "ties": round(tie["score"], 1)}
    return out


def snapshot(world: "World") -> dict:
    st = state(world)
    return {"society": {"leaders": {str(k): v for k, v in sorted(st["leaders"].items())},
                        "customs": {str(k): list(v) for k, v in sorted(st["customs"].items())},
                        "proposals": {k: dict(v) for k, v in sorted(st["proposals"].items())},
                        "standing": {k: v for k, v in sorted(st["standing"].items()) if v >= 1},
                        "ties": {k: dict(v) for k, v in sorted(st["ties"].items())},
                        **({"worth": worth(world, 20)} if st["traded"] else {})}}
