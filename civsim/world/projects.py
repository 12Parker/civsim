"""Projects (K6 of docs/day-plan.md): things that take days, several materials, stages and, often, several makers.

A project is built like a monument (stage by stage) but the finished thing is carried: a **sledge** (wood and fibre: drag 5 more), a **cart** (carry 10 more),
a **longboat** (crosses rivers, lakes and the sea; three times the fish), a **bell** (rung in a settlement, it
calls people to a meal or a lesson and lifts the place's standing). `gen --day` adds the blueprints whose
materials (and, with technology, ideas) exist, as the spec section `projects`; worlds without it have no projects.

`project {name}` starts a project of that kind, or works on your own unfinished one; `project {name, with}` works on
someone else's within 2 tiles (their project, your hands). It's a lasting action: "work on the cart for 3 hours".
Each stage puts its materials in from the worker's pack when work on it starts, then needs hours of work at its
skill; skill makes work faster (as crafting, `skills.speed`), and after dark it goes at half without light.
When the last stage is done the thing goes to the project's owner (`project_done`, with every maker named; each
gains standing); a stage done is `project_stage`. A project left untouched for `ABANDON_DAYS` days is given up
and what went into it is lost (`project_abandoned`). Each person has at most one unfinished project.

The state is plain data on the world (`world.projects`), so checkpoints keep it.
"""
from __future__ import annotations

import copy
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from civsim.world.world import World

HELP_REACH = 2
ABANDON_DAYS = 6

BLUEPRINTS = {
    "sledge": {"item": {"carry": 5, "properties": ["sturdy"]}, "idea": "carpentry",
               "description": "A sledge: drag 5 more things along.",
               "stages": [{"name": "runners", "cost": {"wood": 4}, "hours": 2, "skill": "woodwork"},
                          {"name": "deck", "cost": {"wood": 3, "fiber": 2}, "hours": 2, "skill": "woodwork"},
                          {"name": "lashing", "cost": {"fiber": 3}, "hours": 1, "skill": "weaving"}]},
    "cart": {"item": {"carry": 10, "properties": ["sturdy"]}, "idea": "the_wheel",
             "description": "A cart: carry 10 more things.",
             "stages": [{"name": "frame", "cost": {"planks": 3}, "hours": 3, "skill": "woodwork"},
                        {"name": "wheels", "cost": {"planks": 2}, "hours": 3, "skill": "woodwork"},
                        {"name": "fitting", "cost": {"rope": 2}, "hours": 2, "skill": "woodwork"}]},
    "longboat": {"item": {"travel": ["river", "ocean", "lake", "open sea", "ford"], "gather_bonus": {"fish": 3},
                          "properties": ["buoyant", "sturdy"]}, "idea": "boatbuilding",
                 "description": "A longboat: crosses rivers, lakes and the sea, and brings in three times the fish.",
                 "stages": [{"name": "keel", "cost": {"planks": 4}, "hours": 4, "skill": "woodwork"},
                            {"name": "hull", "cost": {"planks": 4, "reeds": 3}, "hours": 5, "skill": "woodwork"},
                            {"name": "rigging", "cost": {"cloth": 2, "rope": 2}, "hours": 3, "skill": "weaving"}]},
    "bell": {"item": {"properties": ["sturdy"]}, "idea": "bronze_working",
             "description": "A bell: rung in a settlement it lifts the place's standing.",
             "stages": [{"name": "mould", "cost": {"clay": 4}, "hours": 2, "skill": "pottery"},
                        {"name": "casting", "cost": {"copper": 4, "tin": 1, "charcoal": 2}, "hours": 4,
                         "skill": "smithing"},
                        {"name": "hanging", "cost": {"planks": 2, "rope": 1}, "hours": 2, "skill": "woodwork"}]},
}


def add_projects(spec: dict) -> None:
    """gen --day: the blueprints whose materials (and, with technology, ideas) exist here."""
    have = set(spec["resources"]) | set(spec["recipes"])
    tech = bool(spec.get("tech"))
    out = {}
    for name, bp in BLUEPRINTS.items():
        if name in spec["recipes"] or name in spec.get("items", {}):
            continue                                    # made some other way here already
        if any(m not in have for st in bp["stages"] for m in st["cost"]):
            continue
        b = {k: copy.deepcopy(v) for k, v in bp.items() if k not in ("item", "idea")}
        if tech and bp["idea"] in spec["recipes"]:
            b["requires_known"] = [bp["idea"]]
        out[name] = b
        spec.setdefault("items", {})[name] = copy.deepcopy(bp["item"])
    if out:
        spec["projects"] = out


def enabled(world: "World") -> bool:
    return bool(world.spec.get("projects"))


def blueprint(world: "World", name) -> dict | None:
    return (world.spec.get("projects") or {}).get(name) if isinstance(name, str) else None


def all_projects(world: "World") -> dict:
    return world.__dict__.setdefault("projects", {})


def own(world: "World", pid: str) -> dict | None:
    for pr in all_projects(world).values():
        if pr["owner"] == pid:
            return pr
    return None


def _target(world: "World", person, params) -> tuple[dict | None, str | None]:
    """(the project this action works on, or None to start one; an error)."""
    name = params.get("name")
    bp = blueprint(world, name)
    if bp is None:
        known = ", ".join(sorted(world.spec.get("projects") or {})) or "none"
        return None, f"there's no project called {name!r} here (projects: {known})"
    w = params.get("with")
    if w and w != person.id:
        pr = own(world, w)
        other = world.people.get(w) if isinstance(w, str) else None
        if pr is None or other is None or not other.alive or pr["name"] != name:
            return None, f"{getattr(other, 'name', w)} has no {name} under way"
        if world.distance(other.pos, person.pos) > HELP_REACH:
            return None, f"{other.name} and their {name} aren't close enough to help with"
        return pr, None
    pr = own(world, person.id)
    if pr is not None and pr["name"] != name:
        return None, f"you're already making a {pr['name']}: finish it (or let it go) first"
    return pr, None


def stage_of(world: "World", pr: dict) -> dict:
    return blueprint(world, pr["name"])["stages"][pr["stage"]]


def validate(world: "World", person, params) -> str | None:
    if not enabled(world):
        return "there are no projects in this world"
    pr, err = _target(world, person, params)
    if err:
        return err
    if pr is None:
        bp = blueprint(world, params["name"])
        missing = [k for k in bp.get("requires_known", ()) if k not in person.known_recipes]
        if missing:
            return f"to make a {params['name']} you need to know {', '.join(missing)}"
        st = bp["stages"][0]
    else:
        st = stage_of(world, pr)
    if pr is None or not pr.get("paid"):
        short = {m: n for m, n in st["cost"].items() if person.count(m) < n}
        if short:
            need = ", ".join(f"{n} {m}" for m, n in st["cost"].items())
            return f"the {st['name']} needs {need} put in"
    return None


def apply(world: "World", person, params) -> None:
    from civsim.world import clock, skills
    pr, _ = _target(world, person, params)
    if pr is None:
        n = world.__dict__.get("project_count", 0) + 1
        world.__dict__["project_count"] = n
        pr = {"id": f"pj{n}", "name": params["name"], "owner": person.id, "stage": 0, "progress": 0.0,
              "paid": False, "makers": [], "started": world.turn, "last": world.turn}
        all_projects(world)[pr["id"]] = pr
        world.emit("project_started", person.id, {"project": pr["id"], "name": pr["name"]})
    st = stage_of(world, pr)
    if not pr["paid"]:
        for m, n in st["cost"].items():
            person.remove(m, n)
        pr["paid"] = True
    if person.id not in pr["makers"]:
        pr["makers"].append(person.id)
    pr["last"] = world.turn
    pr["progress"] = round(pr["progress"] + clock.hours_per_turn(world) * skills.light(world, person)
                           / max(0.2, skills.speed(person, st["skill"])), 4)
    if pr["progress"] + 1e-9 < st["hours"]:
        return
    bp = blueprint(world, pr["name"])
    pr["stage"] += 1
    pr["progress"], pr["paid"] = 0.0, False
    others = [q for q in pr["makers"] if q != person.id]
    if pr["stage"] < len(bp["stages"]):
        world.emit("project_stage", person.id, {"project": pr["id"], "name": pr["name"], "stage": st["name"],
                                                "next": bp["stages"][pr["stage"]]["name"], "owner": pr["owner"]},
                   [q for q in {pr["owner"], *others} if q != person.id])
        return
    owner = world.people.get(pr["owner"])
    del all_projects(world)[pr["id"]]
    if owner is not None and owner.alive:
        owner.add(pr["name"], 1)
    world.emit("project_done", pr["owner"], {"project": pr["id"], "name": pr["name"], "makers": list(pr["makers"]),
                                             "days": round((world.turn - pr["started"]) / world.day_length, 1)},
               [q for q in pr["makers"] if q != pr["owner"]])


def skill_for(world: "World", person, params) -> str | None:
    pr, err = _target(world, person, params)
    if err:
        return None
    bp = blueprint(world, params.get("name"))
    return bp["stages"][pr["stage"] if pr else 0]["skill"]


def tick(world: "World") -> None:
    """At dawn: projects nobody has worked on for ABANDON_DAYS days, or whose owner has died, are given up."""
    if world.turn % world.day_length or not world.__dict__.get("projects"):
        return
    for pid, pr in sorted(all_projects(world).items()):
        owner = world.people.get(pr["owner"])
        if owner is None or not owner.alive or world.turn - pr["last"] > ABANDON_DAYS * world.day_length:
            del all_projects(world)[pid]
            world.emit("project_abandoned", pr["owner"], {"project": pid, "name": pr["name"]})


def view(world: "World", person) -> dict:
    """For a mind: their own project, others' within reach, and what they could start."""
    out = {}
    pr = own(world, person.id)
    if pr is not None:
        out["mine"] = _describe(world, pr)
    near = [_describe(world, q) for q in all_projects(world).values() if q["owner"] != person.id
            and world.people.get(q["owner"]) is not None
            and world.distance(world.people[q["owner"]].pos, person.pos) <= HELP_REACH]
    if near:
        out["nearby"] = near
    can = {}
    for name, bp in sorted((world.spec.get("projects") or {}).items()):
        if all(k in person.known_recipes for k in bp.get("requires_known", ())):
            can[name] = {"stages": [f"{s['name']} ({', '.join(f'{n} {m}' for m, n in s['cost'].items())}; "
                                    f"{s['hours']} h {s['skill']})" for s in bp["stages"]],
                         "makes": bp.get("description", ""), "first": dict(bp["stages"][0]["cost"])}
    if can:
        out["blueprints"] = can
    return out


def _describe(world: "World", pr: dict) -> dict:
    bp = blueprint(world, pr["name"])
    st = bp["stages"][pr["stage"]]
    return {"id": pr["id"], "name": pr["name"], "owner": pr["owner"], "stage": st["name"],
            "stage_of": f"{pr['stage'] + 1}/{len(bp['stages'])}", "hours_done": round(pr["progress"], 2),
            "hours_needed": st["hours"], "materials_in": pr["paid"],
            **({} if pr["paid"] else {"needs": dict(st["cost"])})}
