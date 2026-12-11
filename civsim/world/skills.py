"""Skills (W1-W2 of docs/day-plan.md): what you get better at by doing it, and what being good at it does.

Thirteen skills. Each turn spent on an action that uses a skill is practice: its length in world hours (a quarter of
an hour in a 15-minute world), times an aptitude from the genes (`hands` for making, `mind` for scholarship,
`vigour` for the land and building; E1, default 1), times 2 when working beside someone more skilled at the same
thing (W3). Levels come at 3, 10, 30, 75 and 150 hours: novice, apprentice, journeyman, expert, master (lives here
last about 90 days, so a trade's years are compressed like everything else). Unused for
30 days, a skill fades by 1% a day, but never below apprentice once past it.

What a level does:
- **speed**: work that takes hours (crafting, K1) goes 1 / (1 + 0.2 × level) as long: a master takes half the time;
- **yield**: gathering, fishing and hunting bring +1 from journeyman, +2 at master;
- **quality**: what's made is rough, plain, fine or masterwork, rolled on `world.rng` around the maker's level;
  a fine or better tool gathers +1 more; a fine or better building rests better (+1);
- **unlocks**: a recipe may ask for a level (`min_skill: {"smithing": 4}`).

Which skill an action uses comes from data: a recipe's `skill`, else it's worked out once from what it costs and
makes (metal → smithing, clay → pottery, fibre → weaving, food → cooking, a building → building, ...).

    "skills": {}            # on (gen --day); {"fade_days": 30} to change a number
"""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from civsim.world.world import World

SKILLS = ("foraging", "farming", "hunting", "fishing", "woodwork", "stonework", "smithing", "pottery", "weaving",
          "cooking", "building", "healing", "scholarship")
LEVELS = (3, 10, 30, 75, 150)     # hours: lives here are ~90 days, so a working life of skill is compressed too
NAMES = ("untried", "novice", "apprentice", "journeyman", "expert", "master")
QUALITY = ("rough", "plain", "fine", "masterwork")
APTITUDE = {"hands": ("woodwork", "stonework", "smithing", "pottery", "weaving", "cooking", "healing"),
            "mind": ("scholarship",),
            "vigour": ("foraging", "farming", "hunting", "fishing", "building")}
FADE_DAYS = 30
FADE = 0.01
BESIDE = 2.0                       # practice beside someone more skilled (W3)

RESOURCE_SKILL = {"fish": "fishing", "wood": "woodwork", "stone": "stonework", "flint": "stonework",
                  "obsidian": "stonework", "clay": "pottery", "copper_ore": "stonework", "tin": "stonework",
                  "iron": "stonework", "gold": "stonework", "silver": "stonework", "ochre": "stonework",
                  "crystal": "stonework", "moonstone": "stonework", "grain": "farming", "meat": "hunting",
                  "hide": "hunting"}
METALS = {"copper", "bronze", "tin", "iron", "wrought_iron", "steel", "gold", "silver", "copper_ore", "coins"}
FOOD = {"berries", "fish", "meat", "roots", "mushrooms", "bread", "flour", "grain", "stew", "pale_caps", "glowcaps"}
ACTION_SKILL = {"hunt": "hunting", "build": "building", "contribute": "building", "place": "building",
                "shape": "building", "study": "scholarship", "read": "scholarship", "write": "scholarship",
                "farm": "farming", "tend": "farming", "cook": "cooking", "lesson": "scholarship"}


def enabled(world: "World") -> bool:
    return "skills" in world.spec


def hours(person) -> dict:
    return person.__dict__.setdefault("skills", {})


def level(person, skill: str) -> int:
    h = person.__dict__.get("skills", {}).get(skill, 0.0)
    return sum(1 for t in LEVELS if h >= t)


def recipe_skill(world: "World", name: str) -> str | None:
    cache = world.__dict__.setdefault("_recipe_skill", {})
    if name not in cache:
        cache[name] = _infer(world, name)
    return cache[name]


def _infer(world: "World", name: str) -> str | None:
    r = world.recipes.get(name)
    if r is None:
        return None
    if getattr(r, "skill", ""):
        return r.skill
    if r.kind in ("building", "monument"):
        return "building"
    if r.kind in ("idea", "spell"):
        return "scholarship" if r.kind == "idea" else None
    stuff = set(r.cost) | {name}
    if name in ("poultice", "salve", "remedy"):
        return "healing"
    if stuff & METALS or r.station in ("smithy", "smelter", "forge"):
        return "smithing"
    if "clay" in stuff or r.station == "kiln":
        return "pottery"
    if stuff & {"fiber", "cloth", "rope", "leather", "hide"} or r.station in ("loom", "rack"):
        return "weaving"
    if name in FOOD or r.station in ("oven", "hearth", "fire") and name not in ("charcoal",):
        return "cooking"
    if stuff & {"stone", "flint", "obsidian", "glass"} and "wood" not in stuff:
        return "stonework"
    return "woodwork"


def action_skill(world: "World", action, person=None) -> str | None:
    t, p = action.type, action.params
    if t in ("gather", "forage"):
        res = p.get("resource")
        return RESOURCE_SKILL.get(res, "foraging") if isinstance(res, str) else None
    if t == "craft":
        return recipe_skill(world, p.get("item")) if isinstance(p.get("item"), str) else None
    if t == "build":
        return "building"
    if t == "shape_land":
        return "farming" if p.get("work") in ("plant", "field", "harvest") else "building"
    if t == "project":
        from civsim.world import projects
        return projects.skill_for(world, person, p) if person is not None else None
    if t == "eat" and p.get("item") == "poultice":
        return None
    return ACTION_SKILL.get(t)


def aptitude(person, skill: str) -> float:
    for gene, skills in APTITUDE.items():
        if skill in skills:
            return person.genome.get(gene, 1.0)
    return 1.0


# R4: skilled work leads toward the ideas that grow out of it (a smith's hours toward iron working)
SKILL_IDEAS = {"farming": ("agriculture", "animal_husbandry"), "stonework": ("masonry", "copper_working"),
               "smithing": ("copper_working", "bronze_working", "iron_working", "metallurgy"),
               "pottery": ("pottery", "glassmaking"), "woodwork": ("carpentry", "the_wheel", "boatbuilding"),
               "weaving": ("weaving", "sailing"), "building": ("shelter", "masonry", "engineering", "architecture"),
               "scholarship": ("writing", "mathematics", "philosophy", "astronomy", "printing"),
               "healing": ("medicine",), "hunting": ("hunting", "animal_husbandry"), "fishing": ("boatbuilding",),
               "cooking": ("pottery", "agriculture"), "foraging": ("agriculture", "spirit_lore")}
WORK_INSIGHT = 0.1          # insight an hour of skilled work earns toward the next idea it leads to


def _work_insight(world: "World", person, skill: str, hours_spent: float) -> None:
    from civsim.world import tech
    ide = tech.ideas(world)
    for idea in SKILL_IDEAS.get(skill, ()):
        r = ide.get(idea)
        if r is None or idea in person.known_recipes or any(d not in person.known_recipes for d in r.requires_known):
            continue
        ins = tech.insight(person)
        need = tech.cost(world, person.id, r)
        ins[idea] = round(min(need - 0.01, ins.get(idea, 0) + hours_spent * WORK_INSIGHT * (1 + 0.2 * level(person, skill))), 3)
        return                                       # the first idea it leads to that you're ready for


def practise(world: "World", person, skill: str, hours_spent: float, beside: bool = False) -> None:
    if skill not in SKILLS:
        return
    if world.spec.get("tech") and skill != "scholarship":
        _work_insight(world, person, skill, hours_spent)
    h = hours(person)
    before = level(person, skill)
    h[skill] = round(h.get(skill, 0.0) + hours_spent * aptitude(person, skill) * (BESIDE if beside else 1.0), 4)
    person.__dict__.setdefault("skill_used", {})[skill] = world.turn
    after = level(person, skill)
    if after > before:
        world.emit("skill_up", person.id, {"skill": skill, "level": after, "name": NAMES[after]})


def after_actions(world: "World", done: list) -> None:
    """Called by the world after a turn's actions: [(person, action)] that went through."""
    from civsim.world import clock
    from civsim.world.day import rule
    h = clock.hours_per_turn(world) * rule(world, "practice")   # E4: how fast practice counts (evolved)
    at: dict = {}
    for person, action in done:
        sk = action_skill(world, action, person)
        if sk:
            at.setdefault(sk, []).append(person)
    for sk, people in sorted(at.items()):
        for p in people:
            lv = level(p, sk)
            beside = any(q is not p and level(q, sk) > lv and world.distance(q.pos, p.pos) <= 1 for q in people)
            if not beside and world.spec.get("clock"):
                from civsim.world import lessons, work
                beside = lessons.teaching(world, p, sk) or (work.enabled(world) and work.beside_master(world, p, sk))
            practise(world, p, sk, h, beside)


def fade(world: "World") -> None:
    """At dawn: skills unused for FADE_DAYS fade a little, not below apprentice once reached."""
    days = int((world.spec.get("skills") or {}).get("fade_days", FADE_DAYS))
    for pid in world.living_ids():
        p = world.people[pid]
        used = p.__dict__.get("skill_used", {})
        for sk, h in list(hours(p).items()):
            if world.turn - used.get(sk, world.turn) > days * world.day_length and h > LEVELS[1]:
                hours(p)[sk] = round(max(LEVELS[1], h * (1 - FADE)), 4)


def speed(person, skill: str | None) -> float:
    return 1.0 / (1 + 0.2 * level(person, skill)) if skill else 1.0


def yield_bonus(person, skill: str | None) -> int:
    lv = level(person, skill) if skill else 0
    return 2 if lv >= 5 else 1 if lv >= 3 else 0


def roll_quality(world: "World", person, skill: str | None) -> str:
    lv = level(person, skill) if skill else 1
    x = lv / 5 + (world.rng.random() - 0.5) * 0.5
    return QUALITY[0 if x < 0.15 else 1 if x < 0.55 else 2 if x < 0.9 else 3]


def note_quality(person, item: str, q: str) -> None:
    """The best of each thing someone has made or holds (quality lives with the person, not each item)."""
    best = person.__dict__.setdefault("quality", {})
    if QUALITY.index(q) > QUALITY.index(best.get(item, "rough")) or item not in best:
        best[item] = q


def fine_tool(world: "World", person, resource: str) -> int:
    """+1 gathering with a fine or better tool for this resource."""
    best = person.__dict__.get("quality") or {}
    for name, it in world.items.items():
        if it.gather_bonus.get(resource, 1) > 1 and person.count(name) > 0 and best.get(name) in ("fine", "masterwork"):
            return 1
    return 0


def lacking(world: "World", person, recipe) -> str | None:
    need = getattr(recipe, "min_skill", None) or {}
    for sk, lv in sorted(need.items()):
        if level(person, sk) < lv:
            return f"{recipe.name.replace('_', ' ')} needs {'an' if NAMES[lv][0] in 'aeiou' else 'a'} {NAMES[lv]} at {sk}"
    return None


# ---------------------------------------------------------------- work that takes hours (K1)

def work_hours(world: "World", recipe) -> float:
    """Hours of work a craft or a building takes for a novice: the recipe's `hours`, else from its cost."""
    from civsim.world.day import rule
    k = rule(world, "craft_hours")                     # E4: evolved
    if getattr(recipe, "hours", 0):
        return float(recipe.hours) * k
    n = sum(recipe.cost.values()) + sum(recipe.needs.values())
    if recipe.kind == "building":
        return round(max(1.0, 0.4 * n) * k, 2)
    return round(max(0.5, 0.3 * n + (1.0 if recipe.station else 0.0)) * k, 2)


def light(world: "World", person) -> float:
    """K5: crafting and building after dark go at half speed without a lantern, a torch or a fire close by."""
    from civsim.world import clock
    if clock.part(clock.hour(world)) != "night" or person.count("lantern") or person.count("torch"):
        return 1.0
    if world.buildings_near(person.pos, "cook_bonus"):
        return 1.0
    return 0.5


def work_turn(world: "World", person, action) -> bool:
    """K1: one turn of work on a craft or building; True when it's done this turn (apply it now). Progress is kept
    per thing (up to three at once), so work broken off can be taken up again."""
    from civsim.world import clock
    if action.type == "craft":
        name = action.params.get("item")
    elif action.type == "build":
        name = action.params.get("type")
    else:
        return True
    r = world.recipes.get(name)
    if r is None:
        return True
    key = f"{action.type}:{name}"
    work = person.__dict__.setdefault("work", {})
    need = work_hours(world, r) * speed(person, action_skill(world, action))
    work[key] = round(work.get(key, 0.0) + clock.hours_per_turn(world) * light(world, person), 4)
    if work[key] + 1e-9 >= need:
        del work[key]
        return True
    if len(work) > 3:
        for k in sorted(work, key=lambda k: work[k])[:len(work) - 3]:
            del work[k]
    return False


def view(person) -> dict:
    out = {}
    for sk, h in sorted(hours(person).items()):
        lv = level(person, sk)
        out[sk] = {"level": NAMES[lv], "hours": round(h, 1),
                   **({"to_next": round(LEVELS[lv] - h, 1)} if lv < len(LEVELS) else {})}
    return out


def trade_of(person) -> str | None:
    """The skill someone has put the most hours into (their trade once it's at least 8 hours; W4)."""
    h = hours(person)
    if not h:
        return None
    sk, n = max(h.items(), key=lambda kv: (kv[1], kv[0]))
    return sk if n >= 8 else None
