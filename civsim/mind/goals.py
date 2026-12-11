"""Goals a person chooses for themselves (P2 of docs/mind-plan.md).

Three levels, each on its own timescale:
- an aspiration: what they want from life, in their own words ("be the one others come to for tools");
- projects: a few things they're working toward over days ("a warm hut before winter"), at most MAX_ACTIVE;
- plans: today's steps (planner_bot), each saying which project it serves.

The nightly reflection (the journal) is where people choose and revise these, freely: nothing here suggests
what to want. Projects persist through replans for hunger or a failed step, so follow-through can happen,
and whether last night's resolve was kept is recorded and brought up in the next reflection.
"""
from __future__ import annotations

import re

MAX_ACTIVE = 3
DAY_HOURS = 2              # M4: in worlds with real days, hours of the working day kept for a project
KEEP_ENDED = 12            # finished or dropped projects remembered
STATUSES = ("active", "done", "dropped")


def active(mind) -> list[dict]:
    return [p for p in getattr(mind, "projects", []) if p["status"] == "active"]


def find(mind, ref) -> dict | None:
    """A project by id (int or "2") or by title (case-insensitive)."""
    if ref is None:
        return None
    ps = getattr(mind, "projects", [])
    if isinstance(ref, bool):
        return None
    if isinstance(ref, (int, float)) or (isinstance(ref, str) and ref.strip().lstrip("#").isdigit()):
        n = int(str(ref).strip().lstrip("#"))
        return next((p for p in ps if p["id"] == n), None)
    t = str(ref).strip().lower()
    return next((p for p in ps if p["title"].lower() == t), None) or \
        next((p for p in ps if t and (t in p["title"].lower() or p["title"].lower() in t)), None)


def apply_reflection(mind, aspiration: str, projects: list[dict], day: int, turn: int) -> dict:
    """Install what the person decided tonight. Returns a small report of what changed."""
    report = {"new": [], "done": [], "dropped": [], "aspiration_changed": False}
    if aspiration and aspiration != mind.aspiration:
        if mind.aspiration:
            mind.aspirations.append({"day": day, "text": mind.aspiration})
            del mind.aspirations[:-KEEP_ENDED]
        mind.aspiration = aspiration
        report["aspiration_changed"] = True
    for p in projects:
        existing = find(mind, p.get("id")) if p.get("id") is not None else None
        if existing is None and p.get("title"):          # the same project, named again without its id
            match = find(mind, p["title"])
            existing = match if match and match["status"] == "active" else None
        status = p.get("status") if p.get("status") in STATUSES else "active"
        if existing is None and not p.get("title") and status == "active" and (p.get("reason") or p.get("why")):
            # small models copy the {"id": n, ...} form for projects that don't exist yet, saying what they
            # mean in "reason": take that as the project
            p = {**p, "title": (p.get("reason") or p.get("why")).rstrip(".")[:120], "why": p.get("why", "")}
        if existing is not None:
            if existing["status"] == "active" and status != "active":
                existing.update(status=status, ended_day=day, reason=p.get("reason", "")[:200])
                report[status].append(existing["title"])
            elif existing["status"] == "active" and p.get("why"):
                existing["why"] = p["why"][:200]
            continue
        if status != "active" or not p.get("title") or len(active(mind)) >= MAX_ACTIVE:
            continue
        mind._next_project = getattr(mind, "_next_project", 0) + 1
        mind.projects.append({"id": mind._next_project, "title": p["title"][:120], "why": p.get("why", "")[:200],
                              "status": "active", "since_day": day, "since_turn": turn, "worked": 0,
                              "last_turn": None, "ended_day": None, "reason": ""})
        report["new"].append(p["title"][:120])
    ended = [p for p in mind.projects if p["status"] != "active"]
    if len(ended) > KEEP_ENDED:
        drop = {id(p) for p in ended[:-KEEP_ENDED]}
        mind.projects = [p for p in mind.projects if id(p) not in drop]
    return report


def note_plan(mind, ref, turn: int, hours: float = 0.0) -> dict | None:
    """A plan was made for a project: count it as work on that project (and, in a real day, its hours)."""
    p = find(mind, ref)
    if p is None or p["status"] != "active":
        return None
    p["worked"] += 1
    p["last_turn"] = turn
    if hours:
        p["hours"] = round(p.get("hours", 0.0) + hours, 2)
    return p


# ---------------------------------------------------------------- M4: goals with a measure

LEVELS = ("untried", "novice", "apprentice", "journeyman", "expert", "master")
SKILL_WORDS = {"forag": "foraging", "farm": "farming", "hunt": "hunting", "fish": "fishing", "woodwork": "woodwork",
               "carpent": "woodwork", "stonework": "stonework", "mason": "stonework", "smith": "smithing",
               "potter": "pottery", "weav": "weaving", "cook": "cooking", "baker": "cooking", "build": "building",
               "heal": "healing", "scholar": "scholarship", "learned": "scholarship"}
HAVE_WORDS = ("make", "finish", "build", "craft", "own", "have", "get")
KNOW_WORDS = ("learn", "understand", "master the idea", "study", "discover")


def target_of(title: str, why: str, obs: dict) -> dict | None:
    """What would show a project is done, read from its words: a skill level ("become a master smith"), a thing to
    have ("finish the cart"), an idea to know ("learn writing"). None if it isn't measurable."""
    text = f"{title} {why}".lower()
    level = next((lv for lv in LEVELS[2:] if lv in text), None)
    skill = next((s for w, s in SKILL_WORDS.items() if w in text), None)
    if level and skill:
        return {"kind": "skill", "skill": skill, "level": level}
    tech = obs.get("tech") or {}
    idea_names = set(tech.get("ideas") or ()) | {n.get("idea") for n in tech.get("next") or () if isinstance(n, dict)}
    if any(w in text for w in KNOW_WORDS):
        for name in sorted(idea_names, key=len, reverse=True):
            if name and name.replace("_", " ") in text:
                return {"kind": "know", "idea": name}
    if any(w in text for w in HAVE_WORDS):
        things = set((obs["self"].get("projects") or {}).get("blueprints") or {})
        things |= {n for n, r in obs["catalog"]["recipes"].items() if r.get("kind") == "item"}
        for name in sorted(things, key=len, reverse=True):
            if name.replace("_", " ") in text:
                return {"kind": "have", "item": name}
    if level is None and skill and ("better" in text or "skill" in text or "become" in text):
        return {"kind": "skill", "skill": skill, "level": "journeyman"}
    return None


def measure(target: dict, obs: dict) -> tuple[bool, str]:
    """(reached, how far along) for a target, from what the person can see of themselves."""
    me = obs["self"]
    if target["kind"] == "skill":
        s = (me.get("skills") or {}).get(target["skill"]) or {"level": "untried", "hours": 0}
        if LEVELS.index(s["level"]) >= LEVELS.index(target["level"]):
            return True, f"{s['level']} at {target['skill']}"
        return False, f"{s['level']} at {target['skill']}, {s['hours']:g} hours in"
    if target["kind"] == "have":
        if me["inventory"].get(target["item"]):
            return True, f"you have a {target['item'].replace('_', ' ')}"
        mine = (me.get("projects") or {}).get("mine")
        if mine and mine["name"] == target["item"]:
            return False, f"the {mine['stage']} under way (stage {mine['stage_of']})"
        return False, "not started"
    known = target["idea"] in me.get("known_recipes", ())
    return known, ("understood" if known else "not yet understood")


def track(mind, obs: dict, day: int) -> list[str]:
    """M4: measure each active project; those whose target is reached are done. Returns their titles."""
    done = []
    for p in active(mind):
        if "target" not in p:
            p["target"] = target_of(p["title"], p.get("why", ""), obs)
        if not p["target"]:
            continue
        reached, how = measure(p["target"], obs)
        p["progress"] = how
        if reached:
            p.update(status="done", ended_day=day, reason=f"reached: {how}")
            done.append(p["title"])
    return done


def judge_resolve(mind, kept: bool | None, day: int) -> None:
    """Record whether yesterday's resolve was acted on (asked in the reflection)."""
    if kept is None or not getattr(mind, "intention", ""):
        return
    mind.resolves.append({"day": day, "text": mind.intention, "kept": bool(kept)})
    del mind.resolves[:-30]


def follow_through(mind) -> dict:
    judged = getattr(mind, "resolves", [])
    return {"kept": sum(1 for r in judged if r["kept"]), "judged": len(judged)}


def _words(text: str) -> set[str]:
    out = set()
    for w in re.findall(r"[a-z]+", text.lower()):
        out.add(w)
        if w.endswith("s") and len(w) > 3:
            out.add(w[:-1])
    return out


def relevant_recipes(mind, recipe_names) -> set[str]:
    """Recipes the person's aspiration or active projects talk about ("a warm hut" -> hut)."""
    text = " ".join([getattr(mind, "aspiration", "")] + [f"{p['title']} {p['why']}" for p in active(mind)])
    words = _words(text)
    out = set()
    for name in recipe_names:
        parts = name.lower().split("_")
        if all(w in words for w in parts) or name.lower().replace("_", " ") in text.lower():
            out.add(name)
    return out


def describe(mind) -> list[str]:
    """Lines for the plan prompt: what they want from life and what they're working on."""
    out = []
    if getattr(mind, "aspiration", ""):
        out.append(f"What they want from life: {mind.aspiration}")
    act = active(mind)
    if act:
        out.append("Their projects (their own choice; say which one a plan serves): " + " ".join(
            f'[{p["id"]}] {p["title"]}' + (f' (because {_lower_first(p["why"].rstrip("."))})' if p["why"] else "")
            + f', since day {p["since_day"]}, planned for {p["worked"]} time{"s" if p["worked"] != 1 else ""}'
            + (f', {p["hours"]:g} hours given' if p.get("hours") else "")
            + (f'; so far: {p["progress"]}' if p.get("progress") else "") + "."
            for p in act))
    return out


def _lower_first(text: str) -> str:
    """'To keep warm' -> 'to keep warm', after 'because'; names stay as they are."""
    return text[:1].lower() + text[1:] if text[:2].istitle() and text.split(" ", 1)[0] not in ("I", "I'm") else text
