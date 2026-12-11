"""P5 of docs/mind-plan.md: a character that drifts.

Six numbers, 0..1: openness, sociability, caution, drive, warmth, steadiness. They're seeded from the person's trait
words (and so from evolution, which picks traits), then experience moves them slowly and within bounds:
- gifts, kept promises and good trades raise warmth; broken promises, theft and refused trades lower it;
- inventions, designs, new places and new crafts raise openness;
- hunger, cold, wounds and attacks raise caution;
- building, contributing and finishing works raise drive;
- talk raises sociability a little; being alone for days lowers it;
- a death close by shakes steadiness; quiet days restore it;
- (M4, worlds with real days) long working days, three in a row averaging over WEARY_HOURS, wear people down
  (steadiness and drive fall: "weary from long days"); rising to journeyman or better at a skill, or finishing a
  project, makes them proud for a few days (drive and steadiness rise: "proud to be an expert smith").
No number moves more than BOUND from where it started, so a person stays recognisably themselves. The words in their
prompts come from the numbers, and from how far they've moved ("warier than they were").

Deterministic and model-free; minds only (nothing here touches the world). On in worlds with societies (the realms),
so older worlds replay as before.
"""
from __future__ import annotations

TRAITS = ("openness", "sociability", "caution", "drive", "warmth", "steadiness")
BOUND = 0.3                  # how far a number can drift from where it started
WORK = {"gather", "craft", "build", "tend", "project", "contribute", "shape_land", "hunt", "fish", "practise", "work",
        "lesson", "study"}
WEARY_HOURS = 10             # M4: three days averaging more working hours than this wear a person down
PROUD_DAYS = 4
STEP = 0.01
# trait words -> nudges from 0.5 (substring match, as drives.py and beliefs.py do)
SEED = {
    "curious": {"openness": 0.25}, "making things": {"openness": 0.1, "drive": 0.1}, "social": {"sociability": 0.25, "warmth": 0.1},
    "shy": {"sociability": -0.25}, "cautious": {"caution": 0.25}, "hoards food": {"caution": 0.15, "warmth": -0.1},
    "ambitious": {"drive": 0.25}, "lazy": {"drive": -0.25}, "family": {"warmth": 0.2}, "impatient": {"steadiness": -0.2},
    "bargain": {"sociability": 0.1}, "fast-living": {"steadiness": -0.1, "drive": 0.1}, "calm": {"steadiness": 0.2},
}
# (word when high, word when low) for each number
WORDS = {"openness": ("open to new things", "set in their ways"), "sociability": ("sociable", "solitary"),
         "caution": ("careful", "bold"), "drive": ("driven", "easy-going"), "warmth": ("warm", "guarded"),
         "steadiness": ("steady", "restless")}
MOVED = {("openness", 1): "more open than they were", ("openness", -1): "more set in their ways than they were",
         ("sociability", 1): "more sociable than they were", ("sociability", -1): "keeping more to themselves lately",
         ("caution", 1): "warier than they were", ("caution", -1): "bolder than they were",
         ("drive", 1): "more driven than they were", ("drive", -1): "less driven than they were",
         ("warmth", 1): "warmer than they were", ("warmth", -1): "slower to trust than they were",
         ("steadiness", 1): "steadier than they were", ("steadiness", -1): "shaken, less steady than they were"}


def seed(traits: list[str]) -> dict[str, float]:
    text = " ".join(traits).lower()
    out = {t: 0.5 for t in TRAITS}
    for word, nudges in SEED.items():
        if word in text:
            for t, d in nudges.items():
                out[t] = round(min(0.95, max(0.05, out[t] + d)), 3)
    return out


def nudges(e: dict, me: str) -> dict[str, float]:
    """How one event moves my character (+1 = a step up)."""
    k, d, actor = e["kind"], e.get("data") or {}, e.get("actor")
    mine = actor == me
    if k == "gave" and d.get("to") == me:
        return {"warmth": 2}
    if k == "trade_completed" and me in (d.get("from"), d.get("to")):
        return {"warmth": 1}
    if k in ("promise_broken", "stole") and (d.get("to") == me or d.get("victim") == me):
        return {"warmth": -3}
    if k == "trade_declined" and d.get("from") == me:
        return {"warmth": -0.5}
    if mine and k in ("invented", "designed", "learned_recipe", "landmark_seen", "summit", "landfall", "delved"):
        return {"openness": 1}
    if mine and k in ("starving", "cold", "wounded", "sickened"):
        return {"caution": 1}
    if k == "attacked" and d.get("victim") == me:
        return {"caution": 2, "steadiness": -1}
    if mine and k in ("built", "contributed", "monument_finished", "stronghold_claimed", "dungeon_cleared"):
        return {"drive": 1}
    if k == "talked" and (mine or d.get("to") == me):
        return {"sociability": 0.3}
    if k == "festival" and me in (d.get("attendees") or ()):
        return {"sociability": 1, "steadiness": 1}
    if k == "died" and not mine:
        return {"steadiness": -1}
    if mine and k == "skill_up" and d.get("name") in ("journeyman", "expert", "master"):
        return {"drive": 2, "steadiness": 1}
    if k == "project_done" and (mine or me in (d.get("makers") or ())):
        return {"drive": 2, "steadiness": 1}
    return {}


def _days_work(mind, events: list[dict], now: int, day_length: int) -> dict[str, float]:
    """M4: tally today's working hours; at dawn, judge the last three days. Also notes pride in a new mastery."""
    me, moved = mind.person_id, {}
    for e in events:
        d = e.get("data") or {}
        if e.get("actor") != me:
            if e.get("kind") == "project_done" and me in (d.get("makers") or ()):
                mind.__dict__["proud"] = {"of": f"the {d['name']} we made", "until": now + PROUD_DAYS * day_length}
            continue
        if e["kind"] == "activity_ended" and d.get("action") in WORK:
            mind.__dict__["work_today"] = mind.__dict__.get("work_today", 0.0) + float(d.get("hours") or 0)
        elif e["kind"] == "skill_up" and d.get("name") in ("journeyman", "expert", "master"):
            mind.__dict__["proud"] = {"of": f"being {'an' if d['name'][0] in 'aeiou' else 'a'} {d['name']} at "
                                            f"{d.get('skill', 'their trade')}", "until": now + PROUD_DAYS * day_length}
        elif e["kind"] == "project_done":
            mind.__dict__["proud"] = {"of": f"the {d['name']} they made", "until": now + PROUD_DAYS * day_length}
    day = now // max(1, day_length)                    # (the busy and the sleeping aren't asked at dawn itself)
    if mind.__dict__.get("work_day") is None:
        mind.__dict__["work_day"] = day
    elif day != mind.__dict__["work_day"]:
        mind.__dict__["work_day"] = day
        days = mind.__dict__.setdefault("work_days", [])
        days.append(round(mind.__dict__.pop("work_today", 0.0), 2))
        del days[:-3]
        weary = len(days) == 3 and sum(days) / 3 > WEARY_HOURS
        mind.__dict__["weary"] = weary
        if weary:
            moved = {"steadiness": -1, "drive": -0.5}
    return moved


def drift(mind, events: list[dict], now: int, day_length: int) -> None:
    mind.__dict__["_now"] = now
    if not mind.character:
        mind.character = seed(mind.traits)
        mind.character_seed = dict(mind.character)
    base = mind.character_seed or mind.character
    moved = {}
    for e in events:
        for t, sign in nudges(e, mind.person_id).items():
            moved[t] = moved.get(t, 0) + sign
    for t, sign in _days_work(mind, events, now, day_length).items():
        moved[t] = moved.get(t, 0) + sign
    if now % day_length == 0:                          # each dawn: quiet days restore steadiness; days alone, solitude
        if not any(e.get("kind") in ("died", "attacked") for e in events):
            moved["steadiness"] = moved.get("steadiness", 0) + 0.5
        if now - max((t for _, t in mind.people_seen.values()), default=now) > 3 * day_length:
            moved["sociability"] = moved.get("sociability", 0) - 1
    for t, sign in moved.items():
        v = mind.character[t] + STEP * sign
        mind.character[t] = round(max(base[t] - BOUND, min(base[t] + BOUND, max(0.05, min(0.95, v)))), 3)


def describe(mind) -> str:
    """'curious, warm and restless; warier than they were', from the numbers."""
    c, base = mind.character, mind.character_seed or mind.character
    if not c:
        return ""
    strong = sorted(TRAITS, key=lambda t: -abs(c[t] - 0.5))[:3]
    words = [WORDS[t][0 if c[t] >= 0.5 else 1] for t in strong if abs(c[t] - 0.5) >= 0.12]
    changes = [MOVED[(t, 1 if c[t] > base[t] else -1)] for t in TRAITS if abs(c[t] - base[t]) >= 0.1]
    out = ", ".join(words)
    if changes:
        out += ("; " if out else "") + ", ".join(changes[:2])
    lately = []                                        # M4: how the days have gone
    if mind.__dict__.get("weary"):
        lately.append("weary from long working days")
    proud = mind.__dict__.get("proud")
    if proud and proud["until"] > mind.__dict__.get("_now", 0):
        lately.append(f"proud of {proud['of']}")
    if lately:
        out += ("; " if out else "") + ", ".join(lately)
    return out


def openness(mind) -> float:
    return (mind.character or {}).get("openness", 0.5)
