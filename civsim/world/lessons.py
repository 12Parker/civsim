"""Lessons and schools (R3 of docs/day-plan.md); worlds with real days.

`lesson {topic}` is teaching for an hour or more: the topic is an idea the teacher knows (worlds with technology)
or a skill they're a journeyman at or better. While it lasts, anyone within 2 tiles studying that idea studies at
×2 (instead of ×1.5 with a knower beside them), and anyone within 2 practising that skill learns at the "beside
someone more skilled" rate (×2). The teacher practises scholarship. Lessons go best at a place of learning, where
students come to study anyway.

Schools (philosophy) and universities (printing) are places of learning added to worlds with technology and real
days: study within 2 tiles of a school goes ×2.5, within 3 of a university ×3.5.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from civsim.world.world import World

MIN_LEVEL = 3

SCHOOLS = {
    "school": {"kind": "building", "cost": {"stone": 10, "wood": 6}, "hours": 20, "spacing": 6, "idea": "philosophy",
               "description": "A school: study within 2 tiles goes 2.5 times as fast; teachers hold lessons here.",
               "effects": {"study_bonus": 2.5, "radius": 2}},
    "university": {"kind": "building", "cost": {"stone": 20, "wood": 10, "planks": 6}, "hours": 40, "spacing": 12,
                   "idea": "printing",
                   "description": "A university: study within 3 tiles goes 3.5 times as fast.",
                   "effects": {"study_bonus": 3.5, "radius": 3}},
}


def add_schools(spec: dict) -> None:
    if not spec.get("tech"):
        return
    for name, cfg in SCHOOLS.items():
        if cfg["idea"] not in spec["recipes"] or name in spec["recipes"]:
            continue
        if any(k not in spec["resources"] and k not in spec["recipes"] for k in cfg["cost"]):
            continue
        spec["recipes"][name] = {**{k: v for k, v in cfg.items() if k != "idea"}, "requires_known": [cfg["idea"]]}
        granted = spec["tech"].setdefault("granted", [])
        if name not in granted:
            granted.append(name)


def topic_error(world: "World", person, topic) -> str | None:
    if not world.spec.get("clock"):
        return "lessons need a world with real days"
    if not isinstance(topic, str):
        return "topic must be an idea you know or a skill you're good at"
    if world.spec.get("tech"):
        from civsim.world import tech
        if topic in tech.ideas(world):
            return None if topic in person.known_recipes else f"you don't understand {topic.replace('_', ' ')} yourself"
    if "skills" in world.spec:
        from civsim.world import skills
        if topic in skills.SKILLS:
            return None if skills.level(person, topic) >= MIN_LEVEL else \
                f"you need to be a journeyman at {topic} to teach it"
    return f"'{topic}' isn't an idea or a skill"


def validate_lesson(world: "World", person, params) -> str | None:
    return topic_error(world, person, params.get("topic"))


def students(world: "World", person, topic: str) -> list[str]:
    out = []
    for pid in world.living_ids():
        q = world.people[pid]
        a = q.__dict__.get("activity")
        if pid == person.id or not a or world.distance(q.pos, person.pos) > 2:
            continue
        if a["action"] == "study" and a["params"].get("idea") == topic:
            out.append(pid)
        elif "skills" in world.spec:
            from civsim.protocol.actions import Action
            from civsim.world import skills
            if skills.action_skill(world, Action(a["action"], a["params"])) == topic:
                out.append(pid)
    return out


def apply_lesson(world: "World", person, params) -> None:
    topic = params["topic"]
    if world.turn % max(1, world.day_length // 24) == 0:          # an event an hour, with who's listening
        world.emit("lesson", person.id, {"topic": topic, "students": students(world, person, topic)},
                   students(world, person, topic))


def teaching(world: "World", person, skill: str) -> bool:
    """A lesson on this skill within 2 tiles (for skills.after_actions)."""
    for q in world.people.values():
        a = q.__dict__.get("activity") if q.alive and q.id != person.id else None
        if a and a["action"] == "lesson" and a["params"].get("topic") == skill and world.distance(q.pos, person.pos) <= 2:
            return True
    return False
