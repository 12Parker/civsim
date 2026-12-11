"""Technology (docs/tech-plan.md, T1-T4): ideas that open other ideas, eras a people moves through, and what each
era lets people make and build. On with `gen --tech` (spec section `tech`); worlds without it play as before.

- **An idea is a recipe of kind "idea"**: nothing to make, so it rides on what already carries recipes: discovery,
  teaching (`talk topic`), books (`teaches`), upbringing. Recipes, monuments, spells and build-grid shapes name the
  ideas they need (`requires_known`, shapes' `requires_known`), so what a person can make grows with what they know.
- **Learning one** (T2): `study {idea}` earns insight toward an idea whose prerequisites you know. More at a place of
  learning (buildings with `study_bonus`: shrine, library, academy, observatory, printing press) and in a bigger
  settlement; a teacher who knows it nearby helps. Its eureka (counts of things done, like recipes' `discover.after`)
  takes up to half off. Taught or read, it's learned at once, if you know what it builds on.
- **What a people knows** (T3): every idea some living member, or a book in one of its libraries, holds. A people's
  era is the furthest era of which it knows at least half, with every era before it reached too. Checked at each
  dawn: `era_reached`, `idea_spread` (a people's first knower), `idea_lost` (the last knower died, no book left).
- **Magic is a branch** (`branch: "arcana"`): its ideas open spells and the mage tower, and count toward no era.

Effects people feel come from the existing building effects (gather, rest, library, sight, hall...), plus
`study_bonus` on places of learning and `trade_range` +2 for anyone who knows currency.
"""
from __future__ import annotations

import json
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from civsim.world.world import World

ERAS = ("stone", "hearth", "bronze", "iron", "classical", "medieval")
ERA_NAMES = {"stone": "the Stone Age", "hearth": "the Hearth Age", "bronze": "the Bronze Age", "iron": "the Iron Age",
             "classical": "the Classical Age", "medieval": "the Middle Age"}
INSIGHT = {"stone": 0, "hearth": 24, "bronze": 48, "iron": 80, "classical": 120, "medieval": 170}
STUDY_BASE = 2                     # insight a study action earns, before places, settlements and teachers
TIER_BONUS = {"hamlet": 1.0, "village": 1.25, "town": 1.5, "city": 2.0}
TEACHER_BONUS = 1.5                # someone within a tile who knows the idea
STUDY_ENERGY = 1
ERA_SHARE = 0.5                    # a people is in an era once it knows this much of it (and every era before)
UPBRINGING_IDEAS = 8               # T7: ideas a child takes on from their parents at coming of age

# name -> era, prerequisites, what it opens (recipes; only those the world has), a eureka, and words
IDEAS = {
    # --- Stone: what the founders know
    "firemaking": {"era": "stone", "requires": [], "opens": ["fire", "torch", "charcoal"],
                   "about": "Making fire at will, and keeping it."},
    "flintwork": {"era": "stone", "requires": [], "opens": ["flint_knife", "stone_axe", "spear"],
                  "about": "Knapping flint and stone into edges."},
    "weaving": {"era": "stone", "requires": [], "opens": ["basket", "rope", "cloth"],
                "about": "Twisting and plaiting fibre."},
    "hunting": {"era": "stone", "requires": [], "opens": ["bow", "fishing_rod", "leather"],
                "about": "Taking game and fish with traps, lines and bows."},
    "shelter": {"era": "stone", "requires": [], "opens": ["hut", "raft"],
                "about": "Building a roof against the weather."},
    "spirit_lore": {"era": "stone", "branch": "arcana", "requires": [], "opens": ["shrine"],
                    "about": "Knowing the places where the world is thin."},
    # --- Hearth: settling down
    "agriculture": {"era": "hearth", "requires": ["shelter"], "opens": ["farm", "granary", "windmill"],
                    "eureka": {"gathered:berries": 30}, "about": "Sowing and tending what used to be foraged."},
    "pottery": {"era": "hearth", "requires": ["firemaking"], "opens": ["bricks", "pot"],
                "eureka": {"gathered:clay": 6}, "about": "Shaping clay and firing it hard."},
    "animal_husbandry": {"era": "hearth", "requires": ["hunting", "agriculture"], "opens": ["horse", "stables", "pen"],
                         "eureka": {"hunted": 4}, "about": "Keeping animals instead of chasing them."},
    "masonry": {"era": "hearth", "requires": ["flintwork", "shelter"], "opens": ["storehouse", "well", "stone_circle", "statue"],
                "eureka": {"gathered:stone": 30}, "about": "Cutting and laying stone."},
    "carpentry": {"era": "hearth", "requires": ["flintwork"], "opens": ["planks", "workshop", "climbing_gear"],
                  "eureka": {"gathered:wood": 40}, "about": "Sawing, joining and pegging timber."},
    "boatbuilding": {"era": "hearth", "requires": ["weaving", "carpentry"], "opens": ["canoe", "boat"],
                     "eureka": {"crafted:raft": 1}, "about": "Hulls that keep the water out."},
    "hedge_magic": {"era": "hearth", "branch": "arcana", "requires": ["spirit_lore"], "opens": ["mending", "quickening"],
                    "eureka": {"spell_cast": 1}, "about": "Small workings: mending, quickening."},
    # --- Bronze
    "copper_working": {"era": "bronze", "requires": ["pottery", "masonry"], "opens": ["copper", "copper_axe", "mine"],
                       "eureka": {"gathered:copper_ore": 4}, "about": "Smelting ore into copper."},
    "bronze_working": {"era": "bronze", "requires": ["copper_working"],
                       "opens": ["bronze", "bronze_axe", "bronze_sword", "smithy", "bronze_bell"],
                       "eureka": {"gathered:tin": 2}, "about": "Copper with tin: harder than either."},
    "the_wheel": {"era": "bronze", "requires": ["carpentry", "agriculture"], "opens": ["cart", "watermill", "lumber_mill"],
                  "eureka": {"moved": 400}, "about": "The wheel and the axle."},
    "writing": {"era": "bronze", "requires": ["pottery"], "opens": ["library"],
                "eureka": {"talked": 30}, "about": "Marks that keep words after the speaker is gone."},
    "sailing": {"era": "bronze", "requires": ["boatbuilding", "weaving"], "opens": ["sailboat", "docks", "shipyard"],
                "eureka": {"sailed": 5}, "about": "Using the wind to cross water."},
    "trade": {"era": "bronze", "requires": ["the_wheel"], "opens": ["market", "tavern"],
              "eureka": {"trade_completed": 3}, "about": "Markets, and the habit of fair exchange."},
    "lodecraft": {"era": "bronze", "branch": "arcana", "requires": ["hedge_magic", "copper_working"],
                  "opens": ["far_sight", "beast_calming"], "eureka": {"spell_cast": 4},
                  "about": "Reading the lodes in the earth and drawing on them."},
    # --- Iron
    "iron_working": {"era": "iron", "requires": ["bronze_working"],
                     "opens": ["wrought_iron", "iron_axe", "iron_sword", "shield"],
                     "eureka": {"gathered:iron": 3}, "about": "Iron worked hot with charcoal."},
    "mathematics": {"era": "iron", "requires": ["writing"], "opens": ["tower"],
                    "eureka": {"built": 8}, "about": "Counting, measuring, and reckoning ahead."},
    "currency": {"era": "iron", "requires": ["writing", "trade"], "opens": ["coins"],
                 "eureka": {"trade_completed": 6}, "about": "Coins of agreed worth: trade reaches further."},
    "engineering": {"era": "iron", "requires": ["the_wheel", "mathematics"], "opens": ["bridge", "aqueduct", "watchtower"],
                    "eureka": {"built": 12}, "about": "Arches, levers and channels for water."},
    "medicine": {"era": "iron", "requires": ["writing", "agriculture"], "opens": ["poultice"],
                 "eureka": {"gathered:herbs": 8}, "about": "Herbs, bandages and the care of the sick."},
    "warding": {"era": "iron", "branch": "arcana", "requires": ["lodecraft", "writing"], "opens": [],
                "eureka": {"spell_cast": 8}, "about": "Workings that guard a place."},
    # --- Classical
    "philosophy": {"era": "classical", "requires": ["writing", "mathematics"], "opens": ["academy"],
                   "eureka": {"read": 3}, "about": "Asking why, and arguing it out."},
    "astronomy": {"era": "classical", "requires": ["mathematics"], "opens": ["observatory", "lighthouse"],
                  "eureka": {"summit": 1}, "about": "The sky's turning, the seasons and the storms."},
    "architecture": {"era": "classical", "requires": ["engineering", "masonry"], "opens": ["great_hall", "temple"],
                     "eureka": {"built": 20}, "settlement": "village", "about": "Great buildings that stand for ages."},
    "law": {"era": "classical", "requires": ["writing", "currency"], "opens": ["courthouse"],
            "settlement": "village", "about": "Rules written down, and judges to keep them."},
    "drama": {"era": "classical", "requires": ["writing"], "opens": ["theatre"],
              "eureka": {"performed": 3}, "about": "Stories acted out before a crowd."},
    "high_sorcery": {"era": "classical", "branch": "arcana", "requires": ["warding", "philosophy"], "opens": ["mage_tower"],
                     "eureka": {"spell_cast": 15}, "about": "The deep art, studied in towers."},
    # --- Medieval
    "metallurgy": {"era": "medieval", "requires": ["iron_working", "engineering"], "opens": ["steel", "steel_axe"],
                   "eureka": {"crafted:wrought_iron": 4}, "about": "Steel: iron made hard and keen."},
    "printing": {"era": "medieval", "requires": ["writing", "metallurgy"], "opens": ["printing_press"],
                 "eureka": {"wrote": 5}, "about": "Pressing many copies of one page."},
    "guilds": {"era": "medieval", "requires": ["law", "currency"], "opens": ["guild_hall"],
               "settlement": "town", "about": "Crafts organised, with masters and apprentices."},
    "glassmaking": {"era": "medieval", "requires": ["pottery", "metallurgy"], "opens": ["glass", "glasshouse"],
                    "about": "Sand and fire into glass."},
    "fortification": {"era": "medieval", "requires": ["architecture", "engineering"], "opens": ["town_wall", "castle", "citadel"],
                      "settlement": "town", "about": "Walls, keeps and gates."},
    "navigation": {"era": "medieval", "requires": ["astronomy", "sailing"], "opens": ["clock_tower"],
                   "eureka": {"sailed": 30}, "about": "Finding the way by the stars and the clock."},
}

# T4: what the new ideas let people make and build (added to worlds that have what they're made of)
NEW_RECIPES = {
    "pot": {"kind": "item", "station": "kiln", "cost": {"clay": 2}, "makes": 1,
            "description": "A fired pot: carry 4 more things (food keeps in it)."},
    "pen": {"kind": "building", "cost": {"wood": 8, "rope": 1},
            "description": "A fenced pen: animals kept near give meat and hide.",
            "effects": {"tile_resources": {"meat": {"max": 4, "regen_every": 8}, "hide": {"max": 2, "regen_every": 12}}}},
    "bronze_bell": {"kind": "building", "cost": {"bronze": 4, "wood": 4},
                    "description": "A bronze bell that calls people together: a gathering place.",
                    "effects": {"hall": 3, "radius": 2}},
    "coins": {"kind": "item", "station": "smithy", "cost": {"copper": 1}, "makes": 4,
              "description": "Coins of agreed worth: easy to trade."},
    "aqueduct": {"kind": "building", "cost": {"stone": 16, "bricks": 4},
                 "description": "A channel of water to the fields and the town: crops and rest come easier.",
                 "effects": {"gather_bonus": {"berries": 1, "roots": 1}, "rest_heal": 1, "radius": 3}},
    "academy": {"kind": "building", "cost": {"stone": 14, "wood": 6, "planks": 4},
                "description": "A place to study: insight comes three times as fast.",
                "effects": {"study_bonus": 3.0, "radius": 1}},
    "observatory": {"kind": "building", "cost": {"stone": 12, "wood": 4, "bronze": 2},
                    "description": "A tower for the sky: study goes faster and you see far.",
                    "effects": {"study_bonus": 2.0, "sight_bonus": 6, "radius": 1}},
    "courthouse": {"kind": "building", "cost": {"stone": 12, "planks": 6},
                   "description": "Where disputes are heard: trade reaches further from here.",
                   "effects": {"trade_range": 8, "radius": 2}},
    "theatre": {"kind": "building", "cost": {"stone": 14, "wood": 8, "cloth": 4},
                "description": "A stage and seats: crowds gather and rest well.",
                "effects": {"hall": 6, "rest_heal": 1, "radius": 2}},
    "steel": {"kind": "item", "station": "smelter", "cost": {"wrought_iron": 1, "charcoal": 2}, "makes": 1,
              "description": "Steel: iron made hard and keen."},
    "steel_axe": {"kind": "item", "cost": {"steel": 2, "wood": 1},
                  "description": "A steel head: six times the wood, five times the stone and ore."},
    "printing_press": {"kind": "building", "cost": {"planks": 8, "wrought_iron": 2},
                       "description": "A press that copies pages: books are kept here and study goes faster.",
                       "effects": {"library": True, "study_bonus": 2.0, "radius": 1}},
    "guild_hall": {"kind": "building", "cost": {"stone": 12, "planks": 6},
                   "description": "Masters and apprentices: crafting wastes less, and designs come easier.",
                   "effects": {"craft_refund": True, "design_bonus": 1, "radius": 2}},
    "glass": {"kind": "item", "station": "kiln", "cost": {"stone": 2, "charcoal": 2}, "makes": 2,
              "description": "Clear glass, for windows and glasshouses."},
    "glasshouse": {"kind": "building", "cost": {"glass": 6, "planks": 4},
                   "description": "Glass over growing things: berries and herbs all year.",
                   "effects": {"tile_resources": {"berries": {"max": 8, "regen_every": 2}, "herbs": {"max": 4, "regen_every": 4}}}},
    "clock_tower": {"kind": "building", "cost": {"stone": 16, "bronze": 4, "glass": 2},
                    "description": "A tower with a clock and a bell: the town keeps time and gathers.",
                    "effects": {"hall": 4, "sight_bonus": 3, "radius": 2}},
}
NEW_ITEMS = {
    "pot": {"carry": 4, "properties": ["hard"]},
    "coins": {"properties": ["metal", "valuable"]},
    "steel": {"properties": ["metal", "sturdy"]},
    "steel_axe": {"gather_bonus": {"wood": 6, "stone": 5, "copper_ore": 4, "tin": 4, "iron": 4},
                  "properties": ["sharp", "metal", "sturdy"], "hunt_bonus": 0.5},
    "glass": {"properties": ["hard", "clear"]},
}
NEW_RESOURCES = {"steel": ["metal", "sturdy"], "glass": ["hard", "clear"], "coins": ["metal", "valuable"]}
STUDY_PLACES = {"shrine": 1.5, "library": 2.0, "temple": 1.5}   # the older places of learning (their study_bonus)
STATION_IDEAS = {"kiln": "pottery", "smelter": "copper_working", "loom": "weaving", "rack": "hunting",
                 "workbench": "carpentry"}


# ---------------------------------------------------------------- the world file (gen --tech)

def add_tech(spec: dict, insight_scale: float = 1.0) -> dict:
    """Add the ideas, gate what they open, add the new things to make, and teach founders the Stone Age."""
    for key in ("recipes", "items", "resources", "parts", "people"):   # (the generator shares some of these)
        if key in spec:
            spec[key] = json.loads(json.dumps(spec[key]))
    recipes = spec["recipes"]
    have_res = set(spec.get("resources", {}))
    for name, cfg in NEW_RECIPES.items():                # T4 content, where its materials and stations exist
        mats = set(cfg["cost"])
        station = cfg.get("station")
        ok = all(m in have_res or m in recipes or m in NEW_RECIPES for m in mats)
        if station and station not in ("fire",) and station not in (spec.get("parts", {}).get("shapes") or {}) \
                and station not in recipes and station not in NEW_RECIPES:
            ok = False
        if ok:
            recipes.setdefault(name, json.loads(json.dumps(cfg)))
            if name in NEW_ITEMS:
                spec.setdefault("items", {}).setdefault(name, json.loads(json.dumps(NEW_ITEMS[name])))
            if name in NEW_RESOURCES and recipes[name]["kind"] == "item" and "materials" in spec:
                spec["resources"].setdefault(name, {"regen_every": 0, "properties": NEW_RESOURCES[name]})
    for name, idea in IDEAS.items():
        recipes[name] = {"kind": "idea", "cost": {}, "requires_known": list(idea["requires"]),
                         "description": idea["about"], "era": idea["era"], "insight": INSIGHT[idea["era"]],
                         **({"branch": idea["branch"]} if idea.get("branch") else {}),
                         **({"eureka": dict(idea["eureka"])} if idea.get("eureka") else {}),
                         **({"settlement": idea["settlement"]} if idea.get("settlement") else {})}
    for name, idea in IDEAS.items():                     # each recipe it opens now needs it
        for r in idea["opens"]:
            if r in recipes and recipes[r]["kind"] != "idea":
                rec = recipes[r]
                rec["requires_known"] = sorted(set(rec.get("requires_known", [])) | {name})
                if rec.get("discover") is not None:
                    rec["discover"]["requires_known"] = sorted(set(rec["discover"].get("requires_known", [])) | {name})
    shapes = (spec.get("parts") or {}).get("shapes") or {}
    for station, idea in STATION_IDEAS.items():
        if station in shapes:
            shapes[station]["requires_known"] = [idea]
    stone = sorted(n for n, i in IDEAS.items() if i["era"] == "stone" and not i.get("branch"))
    for p in spec.get("people", []):                     # founders know the Stone Age
        p["known_recipes"] = sorted(set(p.get("known_recipes", [])) | set(stone))
    spec["tech"] = {"eras": list(ERAS), "study_base": STUDY_BASE, "era_share": ERA_SHARE, "insight_scale": insight_scale,
                    "study_places": dict(STUDY_PLACES),
                    "granted": sorted(n for n in NEW_RECIPES if n in recipes)}   # learned with their idea
    return spec


# ---------------------------------------------------------------- reading the world

def enabled(world: "World") -> bool:
    return bool(world.spec.get("tech"))


def ideas(world: "World") -> dict:
    """name -> Recipe, for every idea in the world."""
    cache = world.__dict__.get("_ideas")
    if cache is None or cache[0] is not world.recipes:
        cache = world.__dict__["_ideas"] = (world.recipes, {n: r for n, r in world.recipes.items() if r.kind == "idea"})
    return cache[1]


def era_of_idea(r) -> str:
    return getattr(r, "era", "") or "stone"


def missing_ideas(world: "World", person, name: str) -> list[str]:
    """Ideas a recipe (or monument, spell, shape) needs that this person doesn't know."""
    r = world.recipes.get(name)
    need = list(r.requires_known) if r is not None else []
    shape = world.shapes.get(name) if world.shapes else None
    need += list(getattr(shape, "requires_known", ()) or ())
    known = person.known_recipes
    ide = ideas(world)
    return [d for d in need if d in ide and d not in known]


def common_knowledge(world: "World") -> set:
    """The Stone Age ideas (not magic): what anyone grows up knowing."""
    return {n for n, r in ideas(world).items() if era_of_idea(r) == ERAS[0] and not r.branch}


def insight(person) -> dict:
    return person.__dict__.setdefault("insight", {})


def eureka_progress(world: "World", pid: str, r) -> float:
    rule = getattr(r, "eureka", None) or {}
    if not rule:
        return 0.0
    exp = world.experience.get(pid) or {}
    return min(1.0, min(exp.get(k, 0) / max(1, n) for k, n in rule.items()))


def cost(world: "World", pid: str, r) -> int:
    """Insight still needed in all: the idea's cost, less up to half for its eureka."""
    scale = float(world.spec["tech"].get("insight_scale", 1.0))    # the world's pace (tech.insight_scale)
    return max(1, round(getattr(r, "insight", 0) * scale * (1 - 0.5 * eureka_progress(world, pid, r))))


def settlement_at(world: "World", pos):
    from civsim.world import works
    best = None
    for s in (world.__dict__.get("settlements") or {}).values():
        if world.distance(tuple(s["pos"]), tuple(pos)) <= works.SETTLEMENT_RADIUS:
            if best is None or works.TIER_NAMES.index(s.get("tier", "hamlet")) > works.TIER_NAMES.index(best.get("tier", "hamlet")):
                best = s
    return best


def place_bonus(world: "World", pos) -> tuple[float, str | None]:
    """The best place of learning within reach: (multiplier, its type)."""
    places = world.spec["tech"].get("study_places", STUDY_PLACES)
    best, kind = 1.0, None
    for b in world.buildings.values():
        if b.burning:
            continue
        r = world.recipes.get(b.type)
        bonus = (r.effects.get("study_bonus") if r is not None else None) or places.get(b.type)
        if not bonus:
            continue
        reach = (r.effects.get("radius", 1) if r is not None else 1)
        if bonus > best and world.distance(b.pos, tuple(pos)) <= reach:
            best, kind = float(bonus), b.type
    return best, kind


def study_rate(world: "World", person, idea: str) -> float:
    base = world.spec["tech"].get("study_base", STUDY_BASE)
    place, _ = place_bonus(world, person.pos)
    s = settlement_at(world, person.pos)
    tier = TIER_BONUS.get(s.get("tier", "hamlet"), 1.0) if s else 1.0
    teacher = any(q.alive and q.id != person.id and idea in q.known_recipes and world.distance(q.pos, person.pos) <= 1
                  for q in world.people.values())
    rate = base * place * tier * (TEACHER_BONUS if teacher else 1.0)
    if world.spec.get("clock") and ledger(world).get(str(_band(world, person.id)), {}).get("focus") == idea:
        rate *= FOCUS_BONUS                            # R5: the whole people is working toward it
    if world.spec.get("clock"):                       # R1: study by the hour; a lesson, a scholar's skill
        from civsim.world import clock
        if lesson_on(world, person, idea):
            rate *= LESSON_BONUS / (TEACHER_BONUS if teacher else 1.0)
        from civsim.world.day import rule
        rate *= clock.hours_per_turn(world) * DAY_STUDY * rule(world, "study")
        if "skills" in world.spec:
            from civsim.world import skills
            rate *= 1 + 0.15 * skills.level(person, "scholarship")
    return rate


DAY_STUDY = 0.3        # R1: in real days, insight an hour of study earns per STUDY_BASE (a Hearth idea: ~40 hours)
LESSON_BONUS = 2.0     # R3: studying with a teacher giving a lesson on it within 2 tiles


def lesson_on(world: "World", person, topic: str) -> bool:
    """R3: someone within 2 tiles is giving a lesson on this topic."""
    for q in world.people.values():
        a = q.__dict__.get("activity") if q.alive and q.id != person.id else None
        if a and a.get("action") == "lesson" and a["params"].get("topic") == topic \
                and world.distance(q.pos, person.pos) <= 2:
            return True
    return False


def studyable(world: "World", person) -> list[str]:
    """Ideas this person could study now: not known, everything they build on known, settlement big enough."""
    out = []
    for name, r in sorted(ideas(world).items()):
        if name in person.known_recipes or any(d not in person.known_recipes for d in r.requires_known):
            continue
        if _settlement_error(world, person, r) is None:
            out.append(name)
    return out


def _settlement_error(world: "World", person, r) -> str | None:
    need = getattr(r, "settlement", "")
    if not need or not world.spec.get("works"):
        return None
    from civsim.world import works
    s = settlement_at(world, person.pos)
    have = s.get("tier", "hamlet") if s else None
    if have is None or works.TIER_NAMES.index(have) < works.TIER_NAMES.index(need):
        return f"{r.name.replace('_', ' ')} is studied in a {need} or bigger"
    return None


# ---------------------------------------------------------------- study (T2)

def validate_study(world: "World", person, params) -> str | None:
    if not enabled(world):
        return "there's nothing to study in this world"
    name = params.get("idea")
    r = ideas(world).get(name) if isinstance(name, str) else None
    if r is None:
        return f"unknown idea '{name}'"
    if name in person.known_recipes:
        return f"you already understand {name.replace('_', ' ')}"
    lacking = [d for d in r.requires_known if d not in person.known_recipes]
    if lacking:
        return f"{name.replace('_', ' ')} builds on {', '.join(x.replace('_', ' ') for x in lacking)}, which you don't know"
    return _settlement_error(world, person, r)


def apply_study(world: "World", person, params) -> None:
    name = params["idea"]
    r = ideas(world)[name]
    got = study_rate(world, person, name)
    ins = insight(person)
    ins[name] = round(ins.get(name, 0) + got, 2)
    need = cost(world, person.id, r)
    _, place = place_bonus(world, person.pos)
    if ins[name] >= need:
        ins.pop(name, None)
        person.known_recipes.add(name)
        world.emit("discovered", person.id, {"recipe": name, "idea": True, "via": "study", "era": era_of_idea(r)})
    elif not world.spec.get("clock") or world.turn % max(1, world.day_length // 24) == 0:   # (hourly in real days)
        world.emit("studied", person.id, {"idea": name, "insight": ins[name], "of": need, "place": place})


def granted(world: "World") -> dict:
    """idea -> the new recipes it opens (`tech.granted`): they come with the idea. (The older recipes are still
    discovered by doing, or invented.)"""
    cache = world.__dict__.get("_granted")
    if cache is None or cache[0] is not world.recipes:
        out: dict = {}
        for n in world.spec["tech"].get("granted", ()):
            r = world.recipes.get(n)
            if r is not None and r.kind != "idea":
                for d in r.requires_known:
                    if world.recipes.get(d) is not None and world.recipes[d].kind == "idea":
                        out.setdefault(d, []).append(n)
        cache = world.__dict__["_granted"] = (world.recipes, {k: sorted(v) for k, v in out.items()})
    return cache[1]


def grant(world: "World") -> None:
    """Each turn: anyone who knows every idea a granted recipe needs learns the recipe."""
    g = granted(world)
    for pid in world.living_ids():
        p = world.people[pid]
        for idea in [i for i in g if i in p.known_recipes]:
            for n in g[idea]:
                if n not in p.known_recipes and all(d in p.known_recipes for d in world.recipes[n].requires_known):
                    p.known_recipes.add(n)
                    world.emit("discovered", pid, {"recipe": n, "from_idea": idea})


def upbring(world: "World", child, parents) -> list[str]:
    """T7: at coming of age, a child knows up to `tech.upbringing` of their living parents' ideas, the groundwork
    first (an idea only once what it builds on is known), earliest eras first. Parents who die young, or who never
    knew much, pass on less: that's how a people loses what it knew."""
    n = int(world.spec["tech"].get("upbringing", UPBRINGING_IDEAS))
    ide = ideas(world)
    have = {r for t in parents for r in t.known_recipes if r in ide} - child.known_recipes
    order = sorted(have, key=lambda r: (ERAS.index(era_of_idea(ide[r])) if era_of_idea(ide[r]) in ERAS else 9, r))
    got = []
    changed = True
    while changed and len(got) < n:
        changed = False
        for r in order:
            if r in child.known_recipes or len(got) >= n:
                continue
            if all(d in child.known_recipes for d in ide[r].requires_known):
                child.known_recipes.add(r)
                got.append(r)
                changed = True
                world.emit("learned_recipe", child.id, {"recipe": r, "idea": True, "upbringing": True,
                                                        "from": next(t.id for t in parents if r in t.known_recipes)})
    return got


def teachable(world: "World", listener, topic: str) -> bool:
    """An idea can be taught only to someone who knows what it builds on (recipes: always)."""
    r = ideas(world).get(topic) if enabled(world) else None
    return r is None or all(d in listener.known_recipes for d in r.requires_known)


def trade_bonus(world: "World", person) -> int:
    return 2 if enabled(world) and "currency" in person.known_recipes else 0


# ---------------------------------------------------------------- what a people knows (T3)

def peoples(world: "World") -> dict:
    """band -> {"ideas": set, "knowers": {idea: n}, "books": set} from living members and the band's libraries."""
    from civsim.world import landmarks
    ide = ideas(world)
    out: dict = {}
    for pid in world.living_ids():
        b = landmarks.band(world, pid)
        d = out.setdefault(b, {"ideas": set(), "knowers": {}, "books": set(), "people": 0})
        d["people"] += 1
        for n in world.people[pid].known_recipes:
            if n in ide:
                d["ideas"].add(n)
                d["knowers"][n] = d["knowers"].get(n, 0) + 1
    if world.spec.get("writing"):
        from civsim.world import writing
        books = writing.books(world)
        for lib_id, shelf in writing.libraries(world).items():
            lib = world.buildings.get(lib_id)
            if lib is None:
                continue
            b = landmarks.band(world, lib.owner_id) if lib.owner_id in world.people else None
            if b is None or b not in out:
                continue
            for bid in shelf:
                t = (books.get(bid) or {}).get("teaches")
                if t in ide:
                    out[b]["ideas"].add(t)
                    out[b]["books"].add(t)
    return out


def era(world: "World", known: set) -> str:
    """The furthest era with at least ERA_SHARE of its ideas known, every era before it reached too."""
    ide = ideas(world)
    share = world.spec["tech"].get("era_share", ERA_SHARE)
    reached = ERAS[0]
    for e in ERAS:
        names = [n for n, r in ide.items() if era_of_idea(r) == e and not getattr(r, "branch", "")]
        if not names:
            continue
        if sum(n in known for n in names) / len(names) >= share:
            reached = e
        else:
            break
    return reached


def ledger(world: "World") -> dict:
    return world.__dict__.setdefault("tech_ledger", {})


def tick(world: "World") -> None:
    """At dawn: each people's era, its first knowers of ideas, and ideas lost."""
    if world.turn % world.day_length:
        return
    led = ledger(world)
    for b, d in sorted(peoples(world).items()):
        rec = led.setdefault(str(b), {"era": ERAS[0], "ideas": [], "firsts": {}, "lost": {}})
        before = set(rec["ideas"])
        now = d["ideas"]
        for n in sorted(now - before):
            if n not in rec["firsts"]:
                rec["firsts"][n] = world.turn
                knower = next((pid for pid in world.living_ids() if n in world.people[pid].known_recipes
                               and _band(world, pid) == b), None)
                world.emit("idea_spread", knower, {"idea": n, "band": b, "era": era_of_idea(ideas(world)[n])})
        for n in sorted(before - now):
            rec["lost"][n] = world.turn
            world.emit("idea_lost", None, {"idea": n, "band": b, "era": era_of_idea(ideas(world)[n])})
        rec["ideas"] = sorted(now)
        e = era(world, now)
        if ERAS.index(e) > ERAS.index(rec["era"]):
            rec["era"] = e
            world.emit("era_reached", None, {"band": b, "era": e, "name": ERA_NAMES[e], "ideas": len(now)},
                       [pid for pid in world.living_ids() if _band(world, pid) == b])
        elif ERAS.index(e) < ERAS.index(rec["era"]):
            world.emit("era_lost", None, {"band": b, "era": e, "was": rec["era"]})
            rec["era"] = e
        if world.spec.get("clock"):                    # R5: what the people as a whole are working toward
            _choose_focus(world, b, rec, now)


FOCUS_BONUS = 1.25     # R5: study of the people's focus goes this much faster (worlds with real days)


def _choose_focus(world: "World", band, rec: dict, held: set) -> None:
    """R5: a people's research focus is the idea not yet held that its members have the most insight toward
    (the leader's own, if the people has a leader and they're working at one)."""
    members = [world.people[pid] for pid in world.living_ids() if _band(world, pid) == band]
    totals: dict = {}
    for p in members:
        for idea, v in insight(p).items():
            if idea not in held and v:
                totals[idea] = totals.get(idea, 0.0) + v
    if world.spec.get("society"):
        from civsim.world import society
        lead = (society.state(world).get("leaders") or {}).get(str(band)) or (society.state(world).get("leaders") or {}).get(band)
        mine = insight(world.people[lead]) if lead in world.people else {}
        if mine:
            totals = {k: v for k, v in mine.items() if k not in held and v} or totals
    focus = max(totals, key=lambda k: (totals[k], k)) if totals else None
    if focus != rec.get("focus"):
        rec["focus"] = focus
        if focus:
            world.emit("focus_chosen", None, {"band": band, "idea": focus},
                       [p.id for p in members])


def _band(world, pid) -> int:
    from civsim.world import landmarks
    return landmarks.band(world, pid)


def snapshot(world: "World") -> dict:
    return {"tech": {b: {"era": r["era"], "ideas": list(r["ideas"])} for b, r in sorted(ledger(world).items())}}


def page(world: "World") -> dict:
    """The tree and each people's knowledge, for the tech page."""
    if not enabled(world):
        return {"enabled": False}
    from civsim.world.strongholds import people_name
    ide = ideas(world)
    tree = {n: {"era": era_of_idea(r), "branch": r.branch, "requires": list(r.requires_known), "about": r.description,
                "insight": r.insight, "opens": sorted(x for x, rr in world.recipes.items()
                                                       if n in rr.requires_known and rr.kind != "idea")}
            for n, r in sorted(ide.items())}
    now = peoples(world)
    out = {}
    for b, rec in sorted(ledger(world).items(), key=lambda kv: int(kv[0])):
        d = now.get(int(b), {"ideas": set(), "knowers": {}, "books": set(), "people": 0})
        out[b] = {"name": people_name(world, int(b)), "era": rec["era"], "era_name": ERA_NAMES[rec["era"]],
                  "people": d["people"], "knowers": dict(sorted(d["knowers"].items())), "books": sorted(d["books"]),
                  "firsts": dict(rec["firsts"]), "lost": dict(rec["lost"])}
    return {"enabled": True, "turn": world.turn, "eras": list(ERAS), "era_names": ERA_NAMES, "tree": tree, "peoples": out}


def view(world: "World", person) -> dict:
    """For a mind: what you and your people know, and what you could study next (with where and what's left)."""
    ide = ideas(world)
    led = ledger(world).get(str(_band(world, person.id)), {})
    mine = sorted(n for n in person.known_recipes if n in ide)
    nxt = []
    for n in studyable(world, person)[:8]:
        r = ide[n]
        nxt.append({"idea": n, "era": era_of_idea(r), "about": r.description, "left": round(cost(world, person.id, r)
                    - insight(person).get(n, 0), 1), "opens": [x for x, rr in world.recipes.items()
                                                                if n in rr.requires_known and rr.kind != "idea"][:6]})
    return {"ideas": mine, "people_era": led.get("era", ERAS[0]), "people_ideas": len(led.get("ideas", [])),
            **({"people_focus": led["focus"]} if led.get("focus") else {}),
            "next": nxt, "studying": {k: v for k, v in insight(person).items() if v}}
