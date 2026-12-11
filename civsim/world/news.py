"""N2 of docs/next-plan.md: news people can read (spec section `news`, off by default).

The world keeps a short list of public happenings from its own events: monuments begun and finished, settlements
founded and grown, strongholds claimed or left empty, hoards and deep rooms found, far shores reached, summits,
places named, firsts, new leaders and the deaths of old ones. Every settlement has a board. Someone within a
settlement's bounds reads what has gone up since they last read (a `read_news` event to them, the latest few
items) and learns the places it tells of: they become places that person has heard of (from "news"), so curious
people go and see them, the way rumours already send them (T6).

    "news": {"keep": 40, "read": 5, "days": 8}

keep: items the world holds; read: the most a person takes in at once; days: how long an item stays on the board.
Without settlements (worlds without the building track) a market stands in for a board.

**Notices** (B3 of docs/research-ideas.md, `"news": {"notices": true}`, on with `gen --society`): after
TerraLingua's artifacts, people write on the boards too. `post {text, replies_to?}` at a board puts up a notice
in their own words (up to NOTICE_MAX characters, one a day each); it is read like the news, by anyone who comes
by while it stands, and may answer an earlier notice (`replies_to`), which makes lineages the anthropologist
traces. Notices are what people wrote, not what is so: they may be wrong (B6 puts false ones up to see how far
they spread). Text is cleaned: no braces, brackets or backticks, no line breaks.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from civsim.world.world import World

DEFAULTS = {"keep": 40, "read": 5, "days": 8}
NOTICE_MAX, NOTICE_PER_DAY = 160, 1
NEWSWORTHY = {"monument_finished", "site_founded", "settlement_founded", "settlement_grew", "settlement_walled",
              "stronghold_claimed", "stronghold_abandoned", "hoard_found", "dungeon_cleared", "landfall", "summit",
              "named_place", "discovered", "designed", "leader_changed", "died", "festival", "custom_adopted",
              "alliance_made", "feud_began", "feud_ended", "party_arrived", "quest_done",
              "era_reached", "era_lost", "idea_lost", "village_founded"}


def enabled(world: "World") -> bool:
    return bool(world.spec.get("news"))


def rules(world: "World") -> dict:
    spec = world.spec.get("news")
    return {**DEFAULTS, **(spec if isinstance(spec, dict) else {})}


def state(world: "World") -> dict:
    return world.__dict__.setdefault("news", {"n": 0, "items": [], "firsts": []})


def _text(world: "World", e) -> str | None:
    name = lambda pid: getattr(world.people.get(pid), "name", None) or str(pid)      # noqa: E731
    k, d, who = e.kind, e.data, e.actor
    t = lambda s: str(s or "").replace("_", " ")                                     # noqa: E731
    if k == "monument_finished":
        return f"A {t(d.get('blueprint'))} was finished" + (f", for {d['dedication']}" if d.get("dedication") else "") + "."
    if k == "site_founded":
        return f"{name(who)} began a {t(d.get('blueprint'))}; hands are wanted."
    if k == "settlement_founded":
        return f"A new settlement, {d.get('name')}, was founded."
    if k == "village_founded":
        return f"{name(who)} set out from a crowded home and founded {d.get('name')}, a new village."
    if k == "settlement_grew":
        return f"{d.get('name')} grew into a {t(d.get('tier'))}."
    if k == "settlement_walled":
        return f"{d.get('name')} was walled."
    if k == "stronghold_claimed":
        return f"{name(who)} claimed {d.get('name')}, an old {t(d.get('kind'))}."
    if k == "stronghold_abandoned":
        return f"{d.get('name')} stands empty: anyone may claim it."
    if k == "hoard_found":
        return f"{name(who)} found {d.get('name', 'a hoard')}."
    if k == "dungeon_cleared":
        return f"{name(who)} reached the deepest room of {d.get('name')}."
    if k == "landfall":
        return f"{name(who)} reached a far shore across the sea."
    if k == "summit":
        return f"{name(who)} climbed a peak {d.get('metres')} m high."
    if k == "named_place":
        return f"A {t(d.get('kind'))} was named {d.get('name')}."
    if k in ("era_reached", "era_lost", "idea_lost"):            # T6: technology
        from civsim.world.strongholds import people_name
        folk = people_name(world, d.get("band"))
        return (f"The {folk} enter {d.get('name')}." if k == "era_reached" else
                f"The {folk} have lost {t(d.get('idea'))}." if k == "idea_lost" else
                f"The {folk} have fallen back to the {t(d.get('era'))} age.")
    if k == "discovered" and d.get("from_idea"):
        return None
    if k == "discovered":
        first = f"discovered:{d.get('recipe')}"
        st = state(world)
        if first in st["firsts"]:
            return None
        st["firsts"].append(first)
        if d.get("idea"):
            return f"{name(who)} came to understand {t(d.get('recipe'))}."
        return f"{name(who)} worked out how to make a {t(d.get('recipe'))}."
    if k == "designed":
        return f"{name(who)} invented the {d.get('name')}."
    if k == "leader_changed" and d.get("leader"):
        return f"{name(d['leader'])} leads the {_people(world, d.get('band'))} now."
    if k == "died":
        soc = world.__dict__.get("society") or {}
        if who in (soc.get("leaders") or {}).values() or who in (soc.get("former_leaders") or ()):
            return f"{name(who)}, who led their people, has died."
        return None
    if k == "party_arrived":
        return f"{d.get('name')}, a band of heroes, came into the world."
    if k == "quest_done":
        return f'{d.get("party")} finished their quest, "{d.get("quest")}".'
    if k == "festival":
        return f"The {_people(world, d.get('band'))} held their {d.get('season')} festival at {d.get('place')}."
    if k == "custom_adopted":
        return f'The {_people(world, d.get("band"))} took up a custom: "{d.get("text")}"'
    if k in ("alliance_made", "feud_began", "feud_ended"):
        a, b = (d.get("peoples") or [None, None])[:2]
        what = {"alliance_made": "are allies now", "feud_began": "are feuding", "feud_ended": "have ended their feud"}[k]
        return f"The {_people(world, a)} and the {_people(world, b)} {what}."
    return None


def _people(world: "World", band) -> str:
    return ((world.spec.get("peoples") or {}).get(str(band)) or {}).get("name", f"band {band}")


def _landmark_at(world: "World", pos) -> str | None:
    if pos is None:
        return None
    pos = list(pos)
    for lm in world.spec.get("landmarks", []):
        if list(lm["pos"]) == pos:
            return lm["id"]
    return None


def post(world: "World", events) -> None:
    """Put this turn's newsworthy events on the boards."""
    st, R = state(world), rules(world)
    for e in events:
        if e.kind not in NEWSWORTHY:
            continue
        text = _text(world, e)
        if not text:
            continue
        st["n"] += 1
        pos = e.data.get("pos")
        lid = e.data.get("landmark") or _landmark_at(world, pos)
        st["items"].append({"id": st["n"], "turn": world.turn, "kind": e.kind, "text": text[:200],
                            **({"pos": list(pos)} if pos is not None else {}), **({"landmark": lid} if lid else {})})
    del st["items"][:-R["keep"]]


def boards(world: "World") -> list[tuple]:
    from civsim.world import works
    s = works.settlements(world) if world.spec.get("works") else {}
    if s:
        return [(tuple(v["pos"]), works.SETTLEMENT_RADIUS) for _, v in sorted(s.items())]
    return [(b.pos, 1) for b in sorted(world.buildings.values(), key=lambda b: b.id) if b.type == "market"]


def at_board(world: "World", person) -> bool:
    return any(world.distance(person.pos, at) <= r for at, r in boards(world))


def current(world: "World") -> list[dict]:
    st, R = state(world), rules(world)
    since = world.turn - R["days"] * world.day_length
    return [i for i in st["items"] if i["turn"] >= since]


def read(world: "World") -> None:
    """Everyone at a board takes in what went up since they last read (the latest few), and learns its places."""
    from civsim.world import landmarks
    items = current(world)
    if not items:
        return
    newest = items[-1]["id"]
    R = rules(world)
    spots = boards(world)
    for pid in world.living_ids():
        p = world.people[pid]
        last = p.__dict__.get("news_read", 0)
        if last >= newest or p.__dict__.get("depth") or not any(world.distance(p.pos, at) <= r for at, r in spots):
            continue
        fresh = [i for i in items if i["id"] > last][-R["read"]:]
        p.__dict__["news_read"] = newest
        known = landmarks.places(p) if world.spec.get("landmarks") else None
        for i in fresh:
            lid = i.get("landmark")
            if known is not None and lid and lid in landmarks.by_id(world):
                known.setdefault(lid, {"seen": False, "from": "news", "name": None})
        shown = [i for i in fresh if i.get("by") != pid]
        if not shown:
            continue
        world.emit("read_news", pid, {"items": [{**{k: i[k] for k in ("id", "kind", "text", "pos", "replies_to") if k in i},
                                                 **({"by": i["by"], "by_name": getattr(world.people.get(i["by"]), "name",
                                                                                      "a stranger")}
                                                    if i.get("kind") == "notice" else {})}
                                                for i in shown]})


# ---------------------------------------------------------------- B3: notices people post

def notices_on(world: "World") -> bool:
    return enabled(world) and bool(rules(world).get("notices"))


def clean(text) -> str:
    import re
    t = re.sub(r"[{}\[\]`<>]", "", str(text or ""))
    return re.sub(r"\s+", " ", t).strip()[:NOTICE_MAX]


def validate_post(world: "World", person, params) -> str | None:
    if not notices_on(world):
        return "there are no notice boards in this world"
    if not clean(params.get("text")):
        return f"write something (up to {NOTICE_MAX} characters)"
    if not at_board(world, person):
        return "there's no board here: go to a settlement"
    day = world.turn // world.day_length
    if person.__dict__.get("posted_day") == day:
        return "you've put up a notice today already"
    r = params.get("replies_to")
    if r is not None and not any(i["id"] == r for i in state(world)["items"]):
        return "that notice isn't on the board any more"
    return None


def put_up(world: "World", by, text: str, pos, replies_to=None) -> dict:
    st = state(world)
    st["n"] += 1
    item = {"id": st["n"], "turn": world.turn, "kind": "notice", "text": clean(text), "pos": list(pos),
            "by": by, **({"replies_to": replies_to} if replies_to is not None else {})}
    st["items"].append(item)
    del st["items"][:-rules(world)["keep"]]
    return item


def apply_post(world: "World", person, params) -> None:
    item = put_up(world, person.id, params["text"], person.pos, params.get("replies_to"))
    person.__dict__["posted_day"] = world.turn // world.day_length
    world.emit("notice_posted", person.id, {"id": item["id"], "text": item["text"], "pos": item["pos"],
                                            **({"replies_to": item["replies_to"]} if "replies_to" in item else {})})


def board_view(world: "World", person) -> list[dict] | None:
    """The notices standing on the board where this person is (newest first), or None away from a board."""
    if not notices_on(world) or not at_board(world, person):
        return None
    return [{"id": i["id"], "text": i["text"], "by": getattr(world.people.get(i["by"]), "name", "a stranger"),
             "days_ago": (world.turn - i["turn"]) // world.day_length, **({"replies_to": i["replies_to"]}
                                                                          if "replies_to" in i else {})}
            for i in reversed(current(world)) if i.get("kind") == "notice"][:6]


def tick(world: "World") -> None:
    post(world, [e for e in world._events if e.turn == world.turn])
    read(world)

