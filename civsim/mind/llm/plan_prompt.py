"""Prompt and reply handling for planning minds: the model writes its own multi-step plan.

Instead of picking one of the world's pre-listed options, the model composes steps from a small
vocabulary of verbs with free parameters (any target, any trade bundle, its own words). The steps
are carried out by `PlannerBackend`; the world still validates every action they produce.
"""
from __future__ import annotations

import re

from civsim.mind.llm.prompt import render

MAX_STEPS = 6
SYSTEM = ("You are the mind of one person in a small simulated world. You decide what they do over the "
          "next several turns, true to their personality, feelings and needs. Reply with JSON only.")

# verb -> the fields it takes (beyond "do"); used for the schema and for normalising replies
VERBS = {
    "go_to": ("target",),
    "explore": ("looking_for", "turns"),
    "gather": ("resource", "amount", "hours"),
    "eat": ("item", "amount"),
    "rest": ("until", "hours"),
    "craft": ("item", "hours"),
    "build": ("building", "material", "hours"),
    "douse": ("target",),
    "shape": ("shape", "material"),
    "place": ("part", "slot", "level", "where"),
    "take": ("slot", "level", "where"),
    "talk": ("to", "message", "teach", "share", "ask", "promise", "value"),
    "give": ("to", "items"),
    "invent": ("materials", "name"),
    "hunt": ("animal", "amount"),
    "equip": ("item", "hand"),
    "study": ("idea", "turns", "hours"),
    "quest": ("text", "done", "outcome"),
    "cast": ("spell", "target"),
    "drop": ("items",),
    "name": ("landmark", "name"),
    "descend": (),
    "build_from": ("plan",),
    "claim": ("stronghold",),
    "delve": ("stronghold",),
    "design": ("materials", "form", "name", "description", "traits", "why", "base"),
    "make": ("design",),
    "found": ("blueprint", "dedication", "inscription", "material"),
    "art": ("kind", "title", "about", "belief", "motif", "materials"),
    "shape_land": ("work", "dir"),
    "perform": ("work",),
    "write": ("title", "text", "kind", "teaches"),
    "read": ("book", "hours"),
    "sleep": ("until",),
    "tend": ("hours",),
    "project": ("name", "with", "hours"),
    "lesson": ("what", "hours"),
    "shelve": ("book",),
    "propose_custom": ("text", "resource", "per_day"),
    "support_custom": ("custom",),
    "climb": ("peak",),
    "attune": ("lode",),
    "market": ("sell", "buy"),
    "post": ("text", "replies_to"),
    "found_village": ("name", "at"),
    "move_to": ("village",),
    "burn": ("lode", "on"),
    "ritual": ("kind",),
    "enchant": ("item", "lode", "name"),
    "contribute": ("site", "items"),
    "offer_trade": ("to", "give", "want"),
    "respond_trade": ("offer_id", "accept"),
    "start_family": ("with",),
    "wait": ("turns",),
}
INT_FIELDS = {"turns", "amount", "until", "level", "hours", "per_day", "replies_to"}
BOOL_FIELDS = {"accept", "on", "done"}
NUMBER_WORDS = {w: i for i, w in enumerate("a one two three four five six seven eight nine ten".split(), 0)} | {"a": 1, "an": 1}
ALIASES = {"type": "building", "topic": "teach", "recipe": "teach", "person": "to", "who": "to",
           "where": "target", "find": "looking_for", "food": "item", "n": "amount", "count": "amount"}

STEP_DOC = """Steps you can use, as JSON objects:
- {"do": "go_to", "target": T}: walk to a resource ("stone"), a person ("bram"), a building ("hut") or a place "x,y". Takes as many turns as needed.
- {"do": "explore", "looking_for": R, "turns": N}: head into land you haven't seen, until you find R (optional) or N turns pass.
- {"do": "gather", "resource": R, "amount": N}: collect N of R, walking to the nearest R you know of if there's none here.
- {"do": "eat", "item": F, "amount": N}
- {"do": "rest", "until": E}: rest until your energy reaches E.
- {"do": "craft", "item": X} or {"do": "build", "building": X, "material": M (optional)}: make something you know the recipe for, if you carry the materials. Some buildings can be made from a material of your choice (listed with the recipe); it decides how strong it is, how warm, and whether it burns.
- {"do": "douse", "target": B (optional)}: run to a burning building ("hut") and try to put the fire out.
{parts}
- {"do": "talk", "to": P, "message": "your words", "teach": recipe (optional), "share": resource (optional: tell them where you saw it), "ask": "2 berries" (optional: ask them for something), "promise": "what you promise" (optional)}: walks over to them first if needed.
- {"do": "give", "to": P, "items": "2 berries"}: a gift, asking nothing back.
- {"do": "invent", "materials": "3 reeds, 2 fiber", "name": "what you'd call it"}: try combining things you carry into something new. Think about what the materials are like (sharp, fibrous, buoyant, ...) and what you want the thing to do. If it fails nothing is lost, and you may get a hint.
- {"do": "drop", "items": "5 wood"}: put things down to make room.
- {"do": "cast", "spell": "mending", "target": P (optional)}: work a spell you know (magic worlds only); it uses up its materials each time.
- {"do": "hunt", "animal": "deer"}: stalk and hunt an animal you've seen, for meat and hide. A weapon helps a lot; some animals fight back, and hunting together is easier.
- {"do": "equip", "item": X, "hand": "main" or "off"} (when "held" is in your state): hold a weapon ready (it counts for more) or a shield in your off hand (fewer wounds). Hunting and delving take your best weapon in hand by themselves.
- {"do": "offer_trade", "to": P, "give": "2 wood", "want": "1 fish"}: offer any amounts of anything you carry, for anything.
- {"do": "respond_trade", "offer_id": ID, "accept": true or false}
{family}- {"do": "wait", "turns": N}"""
PARTS_DOC = """- {"do": "shape", "shape": S, "material": M}: work carried material into a part (worlds with parts).
- {"do": "place", "part": "wood_wall", "slot": "wall_e", "level": 0, "where": "here" or a direction}: put a carried part in a slot of your tile or the next one. Slots: floor, wall_<direction>, centre, roof, on storeys 0-3 (worlds without storeys: ground, top, edge_<direction>). Upper pieces must rest on walls, posts or floors below.
- {"do": "take", "slot": "wall_e", "level": 0, "where": "here"}: take a placed part back (what it held up may fall).
- {"do": "build_from", "plan": "hut" or "store" or "workshop"}: build a whole house of pieces near your home (worlds with storeys): walls, a door, a roof, and a hearth, a chest or a workbench; you shape the parts and gather what's missing as you go (it takes days).
"""
PLACES_DOC = ('- {"do": "name", "landmark": "lm3", "name": "what you call it"}: give a remarkable place you\'ve seen '
              'a name (your band will use it).\n'
              '- {"do": "go_to", "target": "lm3"} also takes you to a place you know of, to see it.\n')
DESIGN_DOC = ('- {"do": "design", "materials": "2 flint, 1 wood, 1 fiber", "form": F, "name": "your name for it", '
              '"description": "what it is for", "traits": {"cuts": 2}, "why": {"cuts": "the flint is sharp"}, '
              '"base": "d:3" (optional, improving a design you know)}: invent something from what you carry. Forms: '
              'blade, point, handle, binding, vessel, frame, wheel, sheet, cord, weight, lens, figure, ornament, '
              'garment, pipe, tool. Traits (1-4): cuts (wood, fiber), digs (stone, ore), catches (fish), hunts, '
              'carries, floats (cross water), warms (the cold), lights (caves), protects (from animals), rolls '
              '(heavy loads), holds_water, makes_music, decorates. Say what you think it does; the world decides '
              'what the materials really allow and tells you.\n'
              '- {"do": "make", "design": "d:3"}: make another of a design you know (same materials).\n')
ART_DOC = ('- {"do": "art", "kind": K, "title": "its title", "about": "what it is about", "belief": "what it says '
           'is true" (optional), "motif": a motif you know, "materials": "1 ochre"}: make art. Kinds: carving, figure, '
           'painting (needs a pigment) stay where you make them; jewellery is carried and can be given; song and story '
           'need nothing and you perform them. Those who see or hear it are moved, learn its motif, and may come to '
           'believe what it says.\n'
           '- {"do": "perform", "work": "a:4"}: perform a song or story you know for everyone nearby.\n')
LAND_DOC = ('- {"do": "shape_land", "work": W, "dir": D}: change the land next to you (dir: a direction): dig '
            '(a channel from water), pond, clear (forest to grass, gives wood), plant (a grove: 2 wood or 2 berries), '
            'dam (a river into a pool), pave (your own tile, 2 stone).\n')
MONUMENT_DOC = ('- {"do": "found", "blueprint": B, "dedication": "who or what it honours", "inscription": "words carved '
                'on it", "material": M (statues)}: found a monument where you stand for your band to build together. '
                'Blueprints: statue, stone_circle, tower, great_hall, town_wall, castle (bigger ones need a bigger '
                'settlement).\n'
                '- {"do": "contribute", "site": "site1", "items": "6 stone"}: walk to your band\'s site and work on '
                'it, bringing what it still needs.\n')
CAVES_DOC = ('- {"do": "descend"}: walk to the nearest cave mouth you know and go down into the dark (a torch lets '
             'you see; caves are out of the cold and hold tin, ochre and crystal). Below, you go by habit and come '
             'back up when hungry or tired.\n')
SOCIETY_DOC = ('- {"do": "propose_custom", "text": "what your people should always do, or never do"}: put a custom to '
               'your people; it becomes theirs when enough of them support it.\n'
               '- a talk step can carry "value": one of survival, kin, fairness, generosity, knowledge, freedom, '
               'tradition, comfort: you argue for it, and those who trust you may come to care about it more.\n'
               '- {"do": "support_custom", "custom": "c:3"}: back a custom someone has put to your people.\n')
WRITING_DOC = ('- {"do": "write", "title": "a title", "text": "what you want to set down", "kind": "journal" or '
               '"history" or "poem" or "manual" or "map", "teaches": a recipe you know (manuals only)}: write it down (2 reeds or '
               'fiber and an ink: berries, ochre or charcoal). A manual teaches its recipe to whoever reads it.\n'
               '- {"do": "read", "book": "b:3"}: read a book you carry or one in a library you stand by.\n'
               '- {"do": "shelve", "book": "b:3"}: at a library, leave a book on its shelves for everyone.\n'
               '- {"do": "climb", "peak": "lm4"}: set out for a peak you know (or the nearest) and climb to its summit. '
               'Climbing gear (4 fiber, 2 stone) gets you up cliffs; take something warm for the cold up high.\n')
TECH_DOC = ('- {"do": "study", "idea": I, "turns": N}: work at an idea you are ready for (listed under "Ideas" in your '
            'state), N turns at a time. It goes faster at a shrine, library, temple or academy, in a bigger settlement, '
            'or with someone near who knows it. Once you understand it, you can make what it opens, and teach it '
            '({"do": "talk", "teach": the idea}) to anyone who knows what it builds on.\n')
PARTY_DOC = ('- {"do": "quest", "text": "Find the old road to the sea"}: you are one of a band of heroes (see "party" in your '
             'state: your role, your companions, the quest and its log). Set the party\'s quest in your own words when it has '
             'none, or close it: {"do": "quest", "done": true, "outcome": "what came of it"}. You have free rein: go where '
             'others don\'t, talk to the people you meet, help them, trade, learn, delve, claim, found and build. Keep near '
             'your companions; the leader chooses the way.\n')
STRONGHOLD_DOC = ('- {"do": "claim", "stronghold": "s3"}: walk to an old castle, keep, watchtower or dungeon and take it '
                  'for your people (one another people holds can only be taken when none of them is there, and they '
                  'will not forgive it). Its walls shelter you and keep animals off; a tower sees far.\n'
                  '- {"do": "delve", "stronghold": "s4"}: walk to a dungeon\'s stair and search its rooms one by one '
                  '(some take several tries): old goods, carvings that teach a craft, and a hoard in the last. Some rooms are lairs: go armed or with others.\n')
ARCANA_DOC = ('- {"do": "attune", "lode": L}: take a lode you carry into your reserve (only lodes you have a talent '
              'for; your talents are under "arcana").\n'
              '- {"do": "burn", "lode": L, "on": true}: its power works while your reserve lasts ("on": false to stop). '
              'Powers: tin keen senses, copper hush (animals ignore you), iron heft (carry more, work harder), silver '
              'mending, gold far-speaking (talk to your band at any distance), moonstone far sight, ember warmth.\n'
              '- {"do": "ritual", "kind": "ward" or "bless"}: go to the nearest place of power and begin or join a '
              'ritual; it is worked when three with a talent take part (ward: animals keep away; bless: the land '
              'springs back).\n'
              '- {"do": "enchant", "item": "d:3", "lode": L, "name": "what it will be called"}: a master (level 2) at a '
              'place of power binds 2 of a lode into something they made: an heirloom, with its power for whoever '
              'carries it. Such things are few, and they are hard to give up.\n')
DAY_DOC = ('- Time passes as in a real day: a turn is a quarter of an hour. Steps that take a while can say for how long: '
           'add "hours": N to gather, craft, build, study, read, rest or tend, and you will keep at it that long '
           '(or until it is done, or something needs you).\n'
           '- {"do": "tend", "hours": N}: work a field you are next to (it grows grain at dawn, more the more it was tended).\n'
           '- {"do": "lesson", "what": idea or skill, "hours": N}: teach those near you who are studying that idea or '
           'working at that skill (you must know it well).\n'
           '- {"do": "sleep", "until": H}: sleep until the hour H (morning by default). Night and mealtimes look after '
           'themselves; plan the waking day.\n'
           '- Give most steps "hours" (1 to 4): a plan should fill a morning or an afternoon, e.g. '
           '[{"do": "gather", "resource": "wood", "hours": 2}, {"do": "craft", "item": "basket", "hours": 1}].\n')
PROJECT_DOC = ('- {"do": "project", "name": N, "hours": H}: start or work on a project that takes days (a sledge, a '
               'cart, a longboat, a bell); each stage needs its materials with you, then hours of work. Add '
               '"with": P to help with someone\'s project near you.\n')
MARKET_DOC = ('- {"do": "market", "sell": "3 wood"} or {"do": "market", "buy": "2 bread"}: on market day, go to the '
              'market and sell to it for tallies, or buy with them. Prices rise as a good is bought and fall as it '
              'is sold.\n')
FAMILY_DOC = '- {"do": "start_family", "with": P}: ask someone next to you (or agree, if they asked). Needs a hut nearby and both well fed.\n'

_STR = {"type": "string"}
_INT = {"type": "integer"}
STEP_SCHEMA = {
    "type": "object",
    "properties": {"do": {"type": "string", "enum": list(VERBS)},
                   **{f: (_INT if f in INT_FIELDS else {"type": "boolean"} if f in BOOL_FIELDS else _STR)
                      for fields in VERBS.values() for f in fields}},
    "required": ["do"],
}
PLAN_SCHEMA = {
    "type": "object",
    "properties": {
        "thought": _STR,
        "plan": _STR,
        "steps": {"type": "array", "items": STEP_SCHEMA, "minItems": 1, "maxItems": MAX_STEPS},
        "feeling": {"type": "integer", "minimum": 0, "maximum": 4},
        "project": _INT,
    },
    "required": ["thought", "plan", "steps", "feeling"],
}

DAY_HOURLY = ("gather", "craft", "build", "study", "read", "rest", "tend", "lesson", "project")


def plan_schema(obs: dict) -> dict:
    """The plan schema; in worlds with real days, steps that take a while must say for how long (under constrained
    decoding models leave optional fields out: the 35B gave hours on 1 step in 30 until they were required)."""
    if not obs.get("world", {}).get("time"):
        return PLAN_SCHEMA
    lasting = {**STEP_SCHEMA, "properties": {**STEP_SCHEMA["properties"], "do": {"type": "string", "enum": list(DAY_HOURLY)},
                                             "hours": {"type": "number", "minimum": 0.25, "maximum": 12}},
               "required": ["do", "hours"]}
    other = {**STEP_SCHEMA, "properties": {**STEP_SCHEMA["properties"],
                                           "do": {"type": "string", "enum": [v for v in VERBS if v not in DAY_HOURLY]}}}
    return {**PLAN_SCHEMA, "properties": {**PLAN_SCHEMA["properties"],
                                          "steps": {**PLAN_SCHEMA["properties"]["steps"], "items": {"anyOf": [lasting, other]}}}}


# ---------------------------------------------------------------- reading the reply

def parse_qty(value) -> dict[str, int] | None:
    """'2 wood, 1 fish' / 'wood:2' / 'wood' / {'wood': 2} -> {'wood': 2, ...}; None if unreadable."""
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            n = _as_int(v)
            if not isinstance(k, str) or n is None or n <= 0:
                return None
            out[k.strip().lower()] = n
        return out or None
    if not isinstance(value, str) or not value.strip():
        return None
    out = {}
    for part in re.split(r",|\band\b|\+", value):
        part = part.strip().lower()
        first, _, rest = part.partition(" ")
        if first in NUMBER_WORDS and rest:
            part = f"{NUMBER_WORDS[first]} {rest}"
        if not part:
            continue
        m = re.fullmatch(r"(\d+)\s*x?\s*([a-z_ ]+)", part) or re.fullmatch(r"([a-z_ ]+?)\s*[:=x]\s*(\d+)", part)
        if m:
            a, b = m.groups()
            n, name = (int(a), b) if a.isdigit() else (int(b), a)
        elif re.fullmatch(r"[a-z_ ]+", part):
            n, name = 1, part
        else:
            return None
        name = name.strip().replace(" ", "_")
        if n <= 0:
            return None
        out[name] = out.get(name, 0) + n
    return out or None


DEBRIS = re.compile(r'[{}\[\]"]')    # a value with these in it is the model's JSON leaking into a field


def _as_int(v) -> int | None:
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return int(v)
    if isinstance(v, str) and re.fullmatch(r"\s*-?\d+\s*", v):
        return int(v)
    return None


def normalize_steps(raw, names: dict[str, str]) -> tuple[list[dict], list[str]]:
    """Coerce the model's steps into clean dicts; returns (steps, notes about anything dropped).

    `names` maps person id -> name, so a step can name people either way. Semantic checks (is the
    target reachable, do I have the materials) are left to the executor, which reports failures back.
    """
    by_name = {n.lower(): pid for pid, n in names.items()}
    by_name.update({pid.lower(): pid for pid in names})
    steps, notes = [], []
    if not isinstance(raw, list):
        return [], ["the plan had no list of steps"]
    for s in raw[:MAX_STEPS]:
        if not isinstance(s, dict):
            notes.append(f"ignored a step that wasn't an object: {str(s)[:40]}")
            continue
        s = {ALIASES.get(k, k): v for k, v in s.items()}
        do = str(s.get("do", "")).strip().lower().replace(" ", "_")
        if do not in VERBS:
            notes.append(f"ignored unknown step '{do or s}'")
            continue
        step = {"do": do}
        for f in VERBS[do]:
            v = s.get(f)
            if v is None or v == "":
                continue
            if f == "hours":                               # quarter hours: 1.5 h is not 1 h
                try:
                    v = float(v) if not isinstance(v, bool) else None
                except (TypeError, ValueError):
                    v = None
                if v is None or not v > 0:
                    continue
                v = max(0.25, round(v * 4) / 4)
                v = int(v) if v == int(v) else v
            elif f in INT_FIELDS:
                v = _as_int(v)
                if v is None:
                    continue
            elif f in BOOL_FIELDS:
                if isinstance(v, str):
                    v = v.strip().lower() in ("true", "yes", "accept", "1")
                v = bool(v)
            elif f in ("give", "want", "items", "ask", "materials"):
                v = parse_qty(v)
                if v is None:
                    continue
            elif isinstance(v, str) and DEBRIS.search(v) and f not in ("message", "promise", "text", "about",
                                                                       "description", "inscription", "dedication"):
                notes.append(f"dropped {f} of a {do} step: {v[:30]!r} isn't a name")   # B: JSON debris in a value
                continue
            elif f in ("to", "with"):
                v = by_name.get(str(v).strip().lower(), str(v).strip().lower())
            elif f in ("message", "promise", "name"):
                v = str(v).strip()[:200]
            elif f == "target" and isinstance(v, (list, tuple)):
                v = ",".join(str(c) for c in v)
            else:
                v = str(v).strip().lower()
                if f == "target":
                    v = by_name.get(v, v)
            step[f] = v
        steps.append(step)
    return steps, notes


def describe_step(s: dict) -> str:
    bits = [f"{k}={v}" for k, v in s.items() if k != "do"]
    return s["do"] + (f"({', '.join(bits)})" if bits else "")


# ---------------------------------------------------------------- the prompt

GAME_FRAMING = "You are a player in a simulation game."     # B8: the Sugarscape paper's framing sentence


def plan_system(obs: dict) -> str:
    """The fixed part of every plan request in this world: the role, the steps and the answer format (S2).

    It comes first and only changes with the world (parts, families, magic), so a local model server can keep
    it read between requests instead of reading 800 tokens again each time."""
    families = obs.get("world", {}).get("families")
    doc = STEP_DOC.replace("{family}", FAMILY_DOC if families else "").replace(
        "{parts}\n", PARTS_DOC if obs["catalog"].get("shapes") else "")
    if "designs" in obs.get("self", {}):                                 # K1: open crafting
        doc = doc.replace('- {"do": "wait"', DESIGN_DOC + '- {"do": "wait"')
    if "art" in obs.get("self", {}):                                     # K3: art
        doc = doc.replace('- {"do": "wait"', ART_DOC + '- {"do": "wait"')
    if "art" in obs.get("self", {}) and "home" in obs.get("self", {}):   # K5: geo creative worlds
        doc = doc.replace('- {"do": "wait"', LAND_DOC + '- {"do": "wait"')
    if "society" in obs.get("self", {}):                                 # L5: customs
        doc = doc.replace('- {"do": "wait"', SOCIETY_DOC + '- {"do": "wait"')
    if "books" in obs.get("self", {}):                                   # writing, libraries, climbing
        doc = doc.replace('- {"do": "wait"', WRITING_DOC + '- {"do": "wait"')
    if (obs.get("self", {}).get("arcana") or {}).get("talent"):          # A1-A5: magic, for those with a talent
        doc = doc.replace('- {"do": "wait"', ARCANA_DOC + '- {"do": "wait"')
    if "tech" in obs:                                                    # T5: ideas to study
        doc = doc.replace('- {"do": "wait"', TECH_DOC + '- {"do": "wait"')
    if obs.get("world", {}).get("time"):                                 # M2: real days, steps with hours
        doc = doc.replace('- {"do": "wait"', DAY_DOC + '- {"do": "wait"')
    if obs.get("self", {}).get("projects"):                              # K6: projects that take days
        doc = doc.replace('- {"do": "wait"', PROJECT_DOC + '- {"do": "wait"')
    if obs.get("self", {}).get("market_prices") is not None:            # B1: market day with prices
        doc = doc.replace('- {"do": "wait"', MARKET_DOC + '- {"do": "wait"')
    if obs.get("self", {}).get("party"):                                 # H1-H2: a band of heroes
        doc = doc.replace('- {"do": "wait"', PARTY_DOC + '- {"do": "wait"')
    if "strongholds" in obs.get("self", {}):                             # strongholds of an older age
        doc = doc.replace('- {"do": "wait"', STRONGHOLD_DOC + '- {"do": "wait"')
    if "sites" in obs.get("self", {}):                                   # K4: monuments
        doc = doc.replace('- {"do": "wait"', MONUMENT_DOC + '- {"do": "wait"')
    if "places" in obs.get("self", {}):                                  # T6: worlds with landmarks
        doc = doc.replace('- {"do": "wait"', PLACES_DOC + '- {"do": "wait"')
    if "torch" in obs["catalog"]["recipes"] or any("torch" in r.get("cost", {}) for r in obs["catalog"]["recipes"].values()) \
            or obs.get("self", {}).get("underground") is not None:
        doc = doc.replace('- {"do": "wait"', CAVES_DOC + '- {"do": "wait"')
    if not any(r.get("kind") == "spell" for r in obs["catalog"]["recipes"].values()):
        doc = "\n".join(line for line in doc.split("\n") if '"do": "cast"' not in line)
    framing = [GAME_FRAMING, ""] if obs.get("world", {}).get("framing") == "game" else []    # B8
    return "\n".join([SYSTEM, "", *framing, doc, "",
                      f"Plan 1 to {MAX_STEPS - 1} steps, in order. Urgent needs (hunger, exhaustion) come first. You are "
                      "not limited to what's listed as possible right now: go anywhere, say anything, trade any amounts.",
                      'Answer with a JSON object: "thought": one short sentence in their voice; "plan": what they are '
                      'working toward, in one sentence; "steps": the list of steps; "feeling": how they feel overall, '
                      '0 (miserable) to 4 (happy); "project": the number of the project this plan serves, if any.'])


def build_plan_prompt(obs: dict, mind, previous=None, reason: str = "", history=()) -> str:
    """The person's own part of a plan request (plan_system holds the rest). Kept short (S2): every token is
    read by the model on every call."""
    me = obs["self"]
    lines = [render(obs, mind, show_goal=False, compact=True), ""]
    lines += day_lines(obs)
    lines += commons_lines(obs)
    lines += board_lines(obs)
    lines += village_lines(obs)
    if me.get("people"):                                             # R2: who their people are
        pp = me["people"]
        lines.append(f'You are one of the {pp["name"]}, {pp["kind"]}: {pp["character"]}.')
    if {"ocean", "open sea"} & set(me.get("can_cross", [])):          # L7: far shores
        lines.append("With your boat you could cross the sea: sail on past the coast to find far shores, "
                     "and build a new home where you land.")
    so = me.get("society") or {}
    if so:                                                           # L5: their people's leader and customs
        lead = so.get("leader")
        lines.append((f'Your people\'s leader: {lead["name"]}' + (" (you)" if lead["id"] == me["id"] else "") + "."
                      if lead else "Your people have no leader yet.") + f' Your standing: {so.get("my_standing", 0)}.')
        if so.get("customs"):
            lines.append("Your people's customs: " + "; ".join(f'"{c}"' for c in so["customs"][-6:]) + ".")
        for people, customs in list((so.get("news") or {}).items())[-2:]:   # L7: news brought by visitors
            lines.append(f'Visitors from the {people} told of their customs: ' + "; ".join(f'"{c}"' for c in customs) + ".")
        wo = so.get("worth") or {}
        if wo.get("values"):                                         # L5: what trades say things are worth
            lines.append(f'What things fetch in trade (in {wo["in"]}): '
                         + ", ".join(f"{g} {v:g}" for g, v in wo["values"].items() if g != wo["in"]) + ".")
        allies = [v["name"] for v in (so.get("peoples") or {}).values() if v["stance"] == "allies"]
        foes = [v["name"] for v in (so.get("peoples") or {}).values() if v["stance"] == "feud"]
        if allies or foes:                                           # L5: dealings between peoples
            lines.append(" ".join([f"Your people are allies of the {', '.join(allies)}." if allies else "",
                                   f"Your people are in a feud with the {', '.join(foes)}." if foes else ""]).strip())
        waiting = [f'[{k}] "{v["text"]}" (by {v["by"]}, {v["support"]} of {v["needed"]}{", you back it" if v["mine"] else ""})'
                   for k, v in list(so.get("proposals", {}).items())[-4:]]
        if waiting:
            lines.append("Customs put to your people: " + "; ".join(waiting) + ".")
    bk = me.get("books") or {}
    if bk.get("carried") or bk.get("library"):                       # what they could read
        lines.append("Books: " + "; ".join(f'[{k}] {b["kind"]} "{b["title"]}"' for k, b in
                                            list({**bk.get("carried", {}), **bk.get("library", {})}.items())[-6:]) + ".")
    ar = me.get("arcana") or {}
    if ar.get("talent"):                                             # A1-A5: their magic
        found = obs["catalog"].get("lodes", {})
        lines.append("Your talent: " + ", ".join(f'{l} (found in {found.get(l, {}).get("found") or "the land"})'
                                                 for l in ar["talent"]) + ". Reserves: "
                     + (", ".join(f"{k} {v}" for k, v in ar["reserves"].items()) or "none") + "."
                     + (" Burning: " + ", ".join(ar["burning"]) + "." if ar["burning"] else "")
                     + (f' Nearest place of power: a {ar["nodes"][0]["kind"]} at {ar["nodes"][0]["pos"][0]},'
                        f'{ar["nodes"][0]["pos"][1]} ({ar["nodes"][0]["dist"]} away).' if ar.get("nodes") else "")
                     + "".join(f' A {r["kind"]} ritual is under way at {r["pos"][0]},{r["pos"][1]} ({r["people"]} of '
                               f'{r["needs"]}).' for r in ar.get("rituals", [])[:1]))
        if not ar["reserves"]:                                     # an empty reserve: say how to fill it
            l = ar["talent"][0]
            item = found.get(l, {}).get("item", l)
            lines.append(f"Your {l} reserve is empty: gather {item} ({found.get(l, {}).get('found') or 'look for it'}), "
                         f'then attune it ({{"do": "attune", "lode": "{l}"}}) to use your power.')
    if me.get("art"):                                                # K3: their art
        a = me["art"]
        lines.append("Motifs you know: " + ", ".join(a["motifs"]) + "." + (
            " Works you know: " + "; ".join(f'[{k}] {w["kind"]} "{w["title"]}"' for k, w in list(a["works"].items())[-5:]) + "."
            if a["works"] else ""))
    for s in me.get("sites") or []:                                  # K4: the band's monument
        lines.append(f'Your band is building a {s["blueprint"].replace("_", " ")} [{s["site"]}] at {s["pos"][0]},{s["pos"][1]} '
                     f'(stage {s["stage"]} of {s["of"]}' + (f', for {s["dedication"]}' if s["dedication"] else "")
                     + "); it still needs " + ", ".join(f"{v} {k}" for k, v in s["needs"].items()) + ".")
    if "designs" in me:                                              # K2: hands free to make things
        lines.append("You have time on your hands: you could invent something you'd like to have (a design step "
                     "with what you carry, saying what you think it does), improve a design, or teach one.")
    fest = (me.get("society") or {}).get("festival_today")
    if fest:                                                         # festivals at each season's start
        lines.append(f'Today your people hold their festival at {fest["place"]} ({fest["pos"][0]},{fest["pos"][1]}), '
                     "at midday: go if you can.")
    P = me.get("party")
    if P:                                                            # H1-H2: a band of heroes
        comp = "; ".join(f'{c["name"]} the {c["role"]} ({c["distance"]} away)' for c in P["companions"]) or "none left"
        lead = "You lead the party." if P["you_lead"] else \
            f'{next((c["name"] for c in P["companions"] if c["id"] == P["leader"]), "Someone")} leads the party.'
        lines.append(f'You are one of {P["name"]}, a band of heroes: you are its {P["role"]}, {P["role_is"]}. {lead} '
                     f"Your companions: {comp}. " + (f'Your quest: "{P["quest"]}".' if P["quest"]
                                                     else ('The party has no quest yet: as its leader, begin your plan with '
                                                           '{"do": "quest", "text": "..."} naming one in your own words.'
                                                           if P["you_lead"] else "The party has no quest yet: the leader will choose one."))
                     + (" Lately: " + " ".join(P["log"][-3:]) if P["log"] else ""))
    T = obs.get("tech")
    if T:                                                            # T5: what you and your people know, what's next
        era = T["people_era"].replace("_", " ")
        nxt = "; ".join(f'{n["idea"].replace("_", " ")} ({n["left"]:.0f} insight to go'
                        + (f', opens {", ".join(o.replace("_", " ") for o in n["opens"][:3])}' if n["opens"] else "") + ")"
                        for n in T["next"][:4])
        busy = ", ".join(f'{k.replace("_", " ")} ({v:.0f} so far)' for k, v in T.get("studying", {}).items())
        lines.append(f"Ideas: your people are in the {era} age and know {T['people_ideas']} ideas"
                     + (f"; you are studying {busy}" if busy else "")
                     + (f". You could study next: {nxt}." if nxt else ". You have nothing new to study yet."))
    holds = me.get("strongholds") or []
    if holds:                                                        # strongholds of an older age
        bits = []
        for h in sorted(holds, key=lambda h: (h["distance"], h["id"]))[:5]:
            who = ("it is your people's seat, your home" if h.get("seat") else "your people hold it") if h["ours"] \
                else (f'the {h["held_by"]} hold it' if h["held_by"] else "nobody holds it")
            deep = (f', {h["rooms_left"]} rooms not yet searched' if h.get("rooms_left") else ", searched to the bottom") \
                if h["kind"] == "dungeon" else ""
            bits.append(f'[{h["id"]}] {h["name"]}, an old {h["kind"]} at {h["pos"][0]},{h["pos"][1]} ({h["distance"]} away; {who}{deep})')
        lines.append("Strongholds of an older age you know of: " + "; ".join(bits) + ".")
    places = me.get("places") or {}
    if places:                                                       # T6: what they know of the wider world
        bits = []
        for lid, p in sorted(places.items()):
            what = f'[{lid}] {p["about"]} at {p["pos"][0]},{p["pos"][1]}'
            if p["name"]:
                what += f' that you call {p["name"]}'
            if not p["seen"]:
                what += " (heard of, not seen)"
            elif not p["name"]:
                what += " (seen; no one in your band has named it)"
            bits.append(what)
        lines.append("Remarkable places you know of: " + "; ".join(bits[:8]) + ".")
    if previous is not None:
        done = ", ".join(previous.done) or "nothing yet"
        lines.append(f'Your plan was: "{previous.text}". Done so far: {done}.')
    if history:
        lines.append("Before that: " + " | ".join(history))
    if reason:
        lines.append(f"Why you're deciding now: {reason}")

    from civsim.mind import goals
    aims = goals.describe(mind)                      # P2: what they chose to want leads the prompt
    lines += aims
    if aims and goals.active(mind) and obs.get("world", {}).get("time"):    # M4: hours kept for a project
        lines.append(f"Keep about {goals.DAY_HOURS} hours of each working day for one of your projects.")
    lines += _needs_lines(obs, mind)
    lines += _inner_lines(obs, mind)
    hints = [_short(o["description"]) for o in obs.get("options", [])
             if not o["key"].startswith(("move_", "wait"))]
    if hints:
        lines.append("Possible right now: " + "; ".join(hints[:6]) + ".")
    people = sorted((pid, n) for pid, n in mind.names.items() if pid != me["id"])
    if people:
        lines.append("People you know: " + ", ".join(f'{n} ("{pid}")' for pid, n in people) + ".")
    lines += ["", f"Plan what {me['name']} does next. "
              + ('Work on one of their projects (say which in "project"), or do what their feelings and personality '
                 "call for." if goals.active(mind) else "Follow their personality, feelings and ambitions.")]
    return "\n".join(lines)


def mastery_lines(me: dict) -> list[str]:
    """M4: where someone stands in their skills, as something to work toward over days (a project could be to
    become a journeyman, or a master, at one)."""
    sk = me.get("skills") or {}
    near = sorted(((v["to_next"], k, v["level"]) for k, v in sk.items() if "to_next" in v and v["hours"] >= 3))
    if not near:
        return []
    left, k, lv = near[0]
    nxt = {"novice": "an apprentice", "apprentice": "a journeyman", "journeyman": "an expert", "expert": "a master"}
    out = ["Their skills: " + ", ".join(f"{s} ({v['level']})" for s, v in sorted(sk.items(), key=lambda kv: -kv[1]["hours"])[:4])
           + f". About {left:g} more hours of {k} would make them {nxt.get(lv, 'better')} at it (a goal that takes days)."]
    if me.get("master"):
        out.append("They are someone's apprentice.")
    return out


UNIVERSALIZE = ("Before you take from a commons, ask: if everyone here took as much as you mean to, would there be "
                "enough left for it to grow back?")


def board_lines(obs: dict) -> list[str]:
    """B3: the notices on the board where you are; people wrote them, and they may be wrong."""
    b = obs.get("self", {}).get("board")
    if b is None:
        return []
    out = ['There is a notice board here. Notices are what people wrote; they may be mistaken. To put one up (one a '
           'day): {"do": "post", "text": T}, or answer one with "replies_to": its number.']
    for n in b[:4]:
        when = "today" if not n["days_ago"] else f'{n["days_ago"]} days ago'      # (no nested quotes: Python 3.11)
        out.append(f'  notice {n["id"]}, by {n["by"]}, {when}'
                   + (f' (answering {n["replies_to"]})' if "replies_to" in n else "") + f': "{n["text"]}"')
    return out


def village_lines(obs: dict) -> list[str]:
    """Daughter villages: a crowded home, sites for a new village, your people's villages."""
    v = obs.get("self", {}).get("villages")
    if not v or not (v["crowded"] or v["villages"]):
        return []
    out = []
    if v["crowded"]:
        out.append(f'Home is crowded: {v["home_people"]} people live there (more than {v["crowd"] - 1}). Some of you '
                   f'could go and live elsewhere.')
        if v.get("sites") and v.get("can_found"):
            out.append("Good land for a new village: " + "; ".join(f'{s["pos"][0]},{s["pos"][1]} ({s["distance"]} tiles)'
                                                                  for s in v["sites"])
                       + '. To go and found one there (it becomes your home): {"do": "found_village", "at": "x,y", '
                         '"name": optional}.')
    if v["villages"]:
        out.append("Your people's villages: " + "; ".join(
            f'{x["name"]} at {x["pos"][0]},{x["pos"][1]} ({x["people"]} live there, {x["distance"]} tiles'
            + (", your home" if x["mine"] else "") + ")" for x in v["villages"])
            + '. To make one your home: {"do": "move_to", "village": its name}.')
    return out


def commons_lines(obs: dict) -> list[str]:
    """B2: the commons near you, how they're faring, and your people's limit (worlds with commons)."""
    cs = obs.get("self", {}).get("commons")
    if not cs:
        return []
    out = ["Shared by everyone here: " + "; ".join(
        f'{c["name"]}: {c["stock"]} of {c["cap"]} {c["resource"]} ({c["health"]}), grows back about '
        f'{max(0, c["regrows"]):g} a day; you took {c["took_today"]} today'
        + (f'; your people\'s limit is {c["limit"]} a day' if "limit" in c else "") for c in cs[:3]) + ".",
           "Taken below a fifth of what it can hold, a commons stops growing back."]
    if any("limit" not in c for c in cs):
        out.append('To ask your people to limit what each takes: {"do": "propose_custom", "text": T, "resource": R, '
                   '"per_day": N}.')
    if obs["self"].get("commons_universalize"):
        out.append(UNIVERSALIZE)
    return out


def day_lines(obs: dict) -> list[str]:
    """M3: the time, the day ahead, trade and skills, in hours (worlds with real days)."""
    t, me = obs.get("world", {}).get("time"), obs["self"]
    if not t:
        return []
    out = [f'It is {t["clock"]} ({t["part"]}) on day {t["day"] + 1}.']
    r = me.get("routine")
    if r:
        out.append(f'Your day: now {r["now"]} until {r["until"]}, then {r["next"]}. You usually work about '
                   f'{r["work_hours"]:g} hours and wake at {r["wake"]}.')
    sk = me.get("skills") or {}
    if sk:
        best = sorted(sk.items(), key=lambda kv: -kv[1]["hours"])[:4]
        out.append(("Your trade: " + me["trade"].replace("_", " ") + ". " if me.get("trade") else "")
                   + "Skills: " + ", ".join(f'{k} ({v["level"]}, {v["hours"]:g} h)' for k, v in best) + ".")
    out += [x for x in mastery_lines(me)[1:]]
    pj = me.get("projects") or {}
    if pj.get("mine"):
        m = pj["mine"]
        out.append(f'Your {m["name"]}: the {m["stage"]} (stage {m["stage_of"]}), {m["hours_done"]:g} of '
                   f'{m["hours_needed"]:g} hours done' + ("." if m["materials_in"] else
                   ", needs " + ", ".join(f"{n} {k}" for k, n in m["needs"].items()) + " put in."))
    for q in pj.get("nearby", ())[:2]:
        out.append(f'Near you: a {q["name"]} under way (the {q["stage"]}); you could help ("with": "{q["owner"]}").')
    if pj.get("blueprints") and not pj.get("mine"):
        out.append("Projects you could start: " + "; ".join(f'{n} ({b["makes"]} Stages: {", ".join(b["stages"])})'
                                                             for n, b in pj["blueprints"].items()) + ".")
    mp = me.get("market_prices")
    if mp is not None:                                                   # B1
        at = "at the market" if mp.get("prices") is not None else f'at {me["market"][0]},{me["market"][1]}' \
            if me.get("market") else "in town"
        line = f"Today is market day {at}; you have {mp.get('tallies', 0):g} tallies."
        if mp.get("prices"):
            line += " Prices: " + ", ".join(f'{g} {p["price"]:g} ({p["stock"]} to buy)'
                                            for g, p in list(mp["prices"].items())[:10]) + "."
        out.append(line)
    work = me.get("work") or {}
    if work:
        out.append("Work in hand: " + ", ".join(f'{k.split(":")[1].replace("_", " ")} ({h:g} h done)'
                                                for k, h in work.items()) + ".")
    return out


def _short(text: str, n: int = 70) -> str:
    """The gist of an option's description: its first clause."""
    text = re.split(r"[;(]", text, maxsplit=1)[0].strip().rstrip(".")
    return text if len(text) <= n else text[: n - 1].rstrip() + "…"


def _needs_lines(obs: dict, mind) -> list[str]:
    """Spell out what matters most for a small model: hunger with what's at hand, and what each
    recipe still lacks, with whether they know where to find it."""
    me, inv, food = obs["self"], obs["self"]["inventory"], obs["catalog"]["food"]
    out = []
    if me["satiety"] <= me["max_satiety"] * 0.4:
        have = [f"{inv[f]} {f}" for f in food if inv.get(f)]
        out.append(f"{me['name']} is hungry (fullness {me['satiety']}/{me['max_satiety']}) and "
                   + (f"is carrying {', '.join(have)}: eat." if have else "has no food: get some."))
    if sum(inv.values()) >= me["inventory_cap"]:
        out.append(f"Your hands are full ({sum(inv.values())}/{me['inventory_cap']}): you can't gather anything, "
                   "food included, until you drop something.")
    props = obs["catalog"].get("properties", {})
    held = [f"{k} ({', '.join(props[k])})" for k in sorted(inv) if inv[k] and k in props]
    if held:
        out.append("What the things you carry are like: " + "; ".join(held) + ".")
    if getattr(mind, "invention_hints", None):
        out.append("Your last attempts at inventing seemed to lack something " + " or ".join(mind.invention_hints) + ".")
    water = {"ocean", "river"} & {t.get("terrain") for t in mind.seen.values()}
    if water and not getattr(mind, "can_cross", None):
        out.append(f"You can't cross the {' or '.join(sorted(water))} on foot.")
    if getattr(mind, "bad_foods", None):
        out.append("Foods that have made people sick: " + ", ".join(sorted(mind.bad_foods)) + ". Don't eat them.")
    if getattr(mind, "good_foods", None):
        out.append("Foods that made you feel better when unwell: " + ", ".join(sorted(mind.good_foods)) + ".")
    known = {res for t in mind.seen.values() for res, n in t.get("resources", {}).items() if n > 0}
    from civsim.mind import goals
    chose = bool(getattr(mind, "aspiration", "") or goals.active(mind))
    relevant = goals.relevant_recipes(mind, obs["catalog"]["recipes"]) if chose else None
    ready, other = [], []
    for name, r in sorted(obs["catalog"]["recipes"].items()):
        if inv.get(name):
            continue
        lacking = {k: v - inv.get(k, 0) for k, v in r["cost"].items() if inv.get(k, 0) < v}
        if relevant is not None and name not in relevant:      # P2: their own goals set the agenda, not the list
            (ready if not lacking else other).append(name.replace("_", " "))
            continue
        if not lacking:
            out.append(f"You have everything needed to make a {name}.")
            continue
        bits = [f"{v} {k}" + ("" if k in known or k in obs["catalog"]["recipes"] else
                              f" (you haven't seen any {k} yet)") for k, v in sorted(lacking.items())]
        out.append(f"To make a {name} you still need {', '.join(bits)}.")
    if ready:
        out.append("They could make right now, if they wanted: " + ", ".join(ready) + ".")
    if other:
        out.append("Other things they know how to make: " + ", ".join(other) + ".")
    return out


def _inner_lines(obs: dict, mind) -> list[str]:
    """Beliefs, intentions and obligations from the person's journal and conversations."""
    me = obs["self"]["id"]
    name = lambda pid: mind.names.get(pid, pid)   # noqa: E731
    out = []
    from civsim.mind import beliefs as B
    if getattr(mind, "belief_book", None):                  # P3: how firmly, not just what
        top = sorted(mind.belief_book, key=lambda b: -b["confidence"])[:4]
        out.append(f"{obs['self']['name']} believes: " + " ".join(
            f'{b["text"].rstrip(".")} ({B.sure_word(b["confidence"])}).' for b in top))
    elif getattr(mind, "beliefs", None):
        out.append(f"{obs['self']['name']} believes: " + " ".join(b.rstrip(".") + "." for b in mind.beliefs))
    if getattr(mind, "character", None):                     # P5: who they are now, and how they've changed
        from civsim.mind import character as CH
        words = CH.describe(mind)
        if words:
            out.append(f"{obs['self']['name']} is {words}.")
    if getattr(mind, "values", None) and B.describe_values(mind):
        out.append(B.describe_values(mind))
    if getattr(mind, "creed", ""):
        out.append(f'Their creed: "{mind.creed}"')
    if getattr(mind, "chapters", None):                       # planning needs where they are in life, not the whole tale
        c = mind.chapters[-1]
        out.append(f'The chapter of life they are in follows "{c["title"]}".')
    if getattr(mind, "intention", ""):
        out.append(f"Last night they resolved: {mind.intention}")
    for p in getattr(mind, "promises", []):
        if p["status"] != "open":
            continue
        if p["by"] == me:
            out.append(f'You promised {name(p["to"])}: "{p["text"]}" (turn {p["turn"]}).')
        else:
            out.append(f'{name(p["by"])} promised you: "{p["text"]}" (turn {p["turn"]}).')
    for r in getattr(mind, "requests", []):
        out.append(f"{name(r['by'])} asked you for " + ", ".join(f"{v} {k}" for k, v in r["items"].items())
                   + f" (turn {r['turn']}).")
    return out


# ---------------------------------------------------------------- the nightly journal

JOURNAL_SYSTEM = ("You are the inner voice of one person in a small, primitive world. At night they reflect on "
                  "their day in a private journal. Write honestly, in the first person, in plain words a person "
                  "in a world without writing or cities would think in. Reply with JSON only.")
JOURNAL_SCHEMA = {
    "type": "object",
    "properties": {
        "entry": _STR,
        "beliefs": {"type": "array", "items": _STR, "maxItems": 8},
        "intention": _STR,
        "promises": {"type": "array", "items": {"type": "object", "properties": {
            "id": _INT, "kept": {"type": "boolean"}}, "required": ["id", "kept"]}},
        "feeling": {"type": "integer", "minimum": 0, "maximum": 4},
        "aspiration": _STR,
        "projects": {"type": "array", "maxItems": 6, "items": {"type": "object", "properties": {
            "id": _INT, "title": _STR, "why": _STR, "status": {"type": "string", "enum": ["active", "done", "dropped"]},
            "reason": _STR}}},
        "resolved_kept": {"type": "boolean"},
        "belief_changes": {"type": "array", "maxItems": 5, "items": {"type": "object", "properties": {
            "change": {"type": "string", "enum": ["new", "stronger", "weaker", "revise", "drop"]}, "id": _INT,
            "belief": _STR, "to": _STR, "because": _STR, "from": _STR}, "required": ["change"]}},
        "value_shift": {"type": "object", "properties": {"value": _STR, "direction": {"type": "string", "enum": ["up", "down"]},
                                                         "because": _STR}},
        "creed": _STR,
    },
    "required": ["entry", "intention", "feeling", "aspiration", "projects", "belief_changes"],
}
MAX_BELIEFS = 8


def build_journal_prompt(obs: dict, mind) -> str:
    me = obs["self"]
    name = lambda pid: mind.names.get(pid, pid)   # noqa: E731
    lines = [f"{me['name']}'s personality: {'; '.join(mind.traits) or 'ordinary'}.",
             f"Day {mind.memory.days} has ended. Body: fullness {me['satiety']}/{me['max_satiety']}, "
             f"energy {me['energy']}/{me['max_energy']}, health {me['health']}/{me['max_health']}. "
             f"Carrying: " + (", ".join(f"{v} {k}" for k, v in sorted(me["inventory"].items())) or "nothing") + ".",
             "What happened today: " + (" ".join(mind.day_memories) or "A quiet day; nothing stood out.")]
    if getattr(mind, "feelings", None) and mind.feelings.active:
        lines.append(f"How {me['name']} feels tonight: {mind.feelings.describe(mind.names, k=5)}.")
    lines += mastery_lines(me)                              # M4: skills as goals that take days
    kept = [m.render() for m in mind.memory.strongest(4)]
    if kept:
        lines.append("Older memories that stayed with them: " + " ".join(kept))
    rel = []
    for pid, r in sorted(mind.relations.people.items()):
        if r.familiarity:
            feel = "trusts" if r.trust >= 0.7 else "distrusts" if r.trust <= 0.3 else "is unsure about"
            rel.append(f"{feel} {name(pid)}")
    if rel:
        lines.append(f"{me['name']} " + ", ".join(rel) + ".")
    from civsim.mind import beliefs as B, story
    if getattr(mind, "belief_book", None):                 # P3: beliefs with how sure they are and where from
        lines.append("What they believe, with how sure they are: " + " ".join(B.describe_beliefs(mind)))
    elif mind.beliefs:
        lines.append("What they believed until now: " + " ".join(b.rstrip(".") + "." for b in mind.beliefs))
    from civsim.mind import conversation as C              # C1: what others put to them in conversation
    heard = C.heard_lines(mind, dict(mind.names))
    if heard:
        lines.append("What others told them lately (if it convinced them, take it up as a belief with \"from\": "
                     "the speaker's name; if not, they may say why in the entry): " + " ".join(heard))
    talks = [f'with {mind.names.get(pid, pid)}: {p["gist"]}' + (f' ({", ".join(p["tones"])})' if p["tones"] else "")
             for pid, ps in C.book(mind)["past"].items() for p in ps if p["turn"] >= obs["turn"] - 12]
    if talks:
        lines.append("Conversations today: " + " | ".join(talks[-6:]))
    if getattr(mind, "values", None):
        lines.append(B.describe_values(mind))
    creed_due = B.creed_due(mind, mind.memory.days)
    if getattr(mind, "creed", "") and creed_due:
        lines.append(f'Their creed until now: "{mind.creed}"')
    lines += story.story_lines(mind, full=True)            # P4: the story so far, and the last two nights
    recent = [j for j in mind.journal if j["day"] < mind.memory.days][-2:]
    if recent:
        lines.append("Their last journal entries: " + " ".join(f'Night {j["day"]}: "{j["text"]}"' for j in recent))
    from civsim.mind import goals
    if getattr(mind, "aspiration", ""):
        lines.append(f"What they have wanted from life: {mind.aspiration}")
    for p in goals.active(mind):
        lines.append(f'Project [{p["id"]}]: {p["title"]}' + (f' (because {p["why"].rstrip(".")})' if p["why"] else "")
                     + f'; since day {p["since_day"]}; planned for {p["worked"]} time{"s" if p["worked"] != 1 else ""}.')
    day_plans = list(getattr(mind.backend, "day_plans", []) or [])
    if day_plans:
        lines.append("What they set out to do today: " + " | ".join(day_plans[-6:]))
    else:
        plan = getattr(mind.backend, "plan", None)
        if plan is not None:
            lines.append(f'Their current aim: "{plan.text}".')
    if getattr(mind, "intention", ""):
        lines.append(f"Last night they resolved: {mind.intention}")
    owed = [p for p in mind.promises if p["status"] == "open" and p["to"] == me["id"] and p["turn"] < obs["turn"] - 5]
    if owed:
        lines.append("Promises others made to them, still unsettled: " + " ".join(
            f'[id {p["id"]}] {name(p["by"])} promised "{p["text"]}" on turn {p["turn"]}.' for p in owed))
    lines += ["",
              'Answer with a JSON object: "entry": their journal entry, 2 or 3 sentences, first person, about what '
              "happened and how they feel about it and the people around them: say what was new or different today, "
              "and don't repeat what earlier entries said; "
              + ('"belief_changes": they hold no settled beliefs yet, so give 3 to 5, each {"change": "new", "belief": '
                 '"<in their words>", "because": "<what taught them>", "from": "lived", "thought" or the name of who '
                 'told them}; ' if not getattr(mind, "belief_book", None) else
                 '"belief_changes": up to 4 changes to what they believe, only where today changed something, each '
                 '{"change": "new", "stronger", "weaker", "revise" or "drop", "id": the number of a belief above (not '
                 'for new), "belief": the words (for new), "to": the new words (for revise), "because": what changed '
                 'their mind, "from": "lived", "thought" or the name of who told them}; an empty list if nothing changed; ')
              + "beliefs should be particular to them, about named people, places and things that happened, and "
              "ones that would change what they do, not general sayings like 'safety is important'; "
              '"value_shift": only if today changed what matters to them, {"value": one of survival, kin, fairness, '
              'generosity, knowledge, freedom, tradition, comfort, "direction": "up" or "down", "because": why}; '
              + ('"creed": in 2 or 3 sentences of their own, how they now think one should live, from what their '
                 'life has taught them (it may differ from before); ' if creed_due else "")
              + '"intention": one sentence on what they mean to do tomorrow; '
              '"aspiration": one sentence, in their own words, on what they want from their life (keep it, sharpen it, '
              'or change it if their life has changed them); "projects": what they are working toward over the coming '
              'days, chosen by them and true to who they are, not just the next thing they could make. '
              + ('For each project listed above give {"id": its number, "status": "active", "done" or "dropped", '
                 '"reason": why, if it ended}; for a new one ' if goals.active(mind) else 'For each, ')
              + 'give {"title": "<a short name for it>", "why": "<why it matters to them>"}, with both filled in '
              'by them. At most 3 active. '
              + ('"resolved_kept": true or false, whether today they did what they resolved last night; '
                 if getattr(mind, "intention", "") else "")
              + ('"promises": for each unsettled promise listed, {"id": n, "kept": true or false} only if they can '
                 'now tell whether it was kept; ' if owed else "")
              + '"feeling": how they feel overall, 0 (miserable) to 4 (happy).']
    return "\n".join(lines)


def read_journal(reply: dict) -> dict:
    """Clean a journal reply; raises ValueError if there's no entry."""
    if not isinstance(reply, dict) or not str(reply.get("entry", "")).strip():
        raise ValueError("the journal reply had no entry")
    beliefs = [str(b).strip()[:160] for b in (reply.get("beliefs") or []) if str(b).strip()][:MAX_BELIEFS]
    promises = []
    for p in reply.get("promises") or []:
        if isinstance(p, dict) and isinstance(p.get("id"), int) and isinstance(p.get("kept"), bool):
            promises.append((p["id"], p["kept"]))
    feeling = reply.get("feeling")
    projects = []
    raw = reply.get("projects") or []
    if isinstance(raw, (str, dict)):
        raw = [raw]
    for p in raw if isinstance(raw, list) else []:
        if isinstance(p, str) and p.strip():               # small models often write a project as plain words
            p = {"title": p}
        if not isinstance(p, dict):
            continue
        if not p.get("title"):                             # ...or call its name something else
            p = {**p, "title": next((p[k] for k in ("name", "project", "goal", "description", "text")
                                     if isinstance(p.get(k), str) and p[k].strip()), "")}
        pid = p.get("id")
        pid = int(pid) if isinstance(pid, (int, float)) and not isinstance(pid, bool) else (
            int(pid) if isinstance(pid, str) and pid.strip().isdigit() else None)
        status = str(p.get("status", "active")).strip().lower()
        projects.append({"id": pid, "title": str(p.get("title") or "").strip()[:120],
                         "why": str(p.get("why") or "").strip()[:200],
                         "status": status if status in ("active", "done", "dropped") else "active",
                         "reason": str(p.get("reason") or "").strip()[:200]})
    kept = reply.get("resolved_kept")
    changes = []
    for c in reply.get("belief_changes") or []:
        if isinstance(c, str) and c.strip():
            c = {"change": "new", "belief": c}
        if not isinstance(c, dict) or str(c.get("change", "")).strip().lower() not in ("new", "stronger", "weaker", "revise", "drop"):
            continue
        cid = c.get("id")
        changes.append({"change": str(c["change"]).strip().lower(),
                        "id": int(cid) if isinstance(cid, (int, float)) and not isinstance(cid, bool) else
                        (int(cid) if isinstance(cid, str) and cid.strip().isdigit() else None),
                        **{k: str(c.get(k) or "").strip()[:160] for k in ("belief", "to", "because", "from")}})
    shift = reply.get("value_shift")
    shift = ({k: str(shift.get(k) or "").strip().lower() if k != "because" else str(shift.get(k) or "").strip()[:160]
              for k in ("value", "direction", "because")} if isinstance(shift, dict) and shift.get("value") else None)
    return {"belief_changes": changes[:5], "value_shift": shift, "creed": str(reply.get("creed") or "").strip()[:400],"entry": str(reply["entry"]).strip()[:1200], "beliefs": beliefs,
            "intention": str(reply.get("intention", "")).strip()[:240], "promises": promises,
            "feeling": feeling if isinstance(feeling, (int, float)) and not isinstance(feeling, bool) else None,
            "aspiration": str(reply.get("aspiration") or "").strip()[:200], "projects": projects[:6],
            "resolved_kept": kept if isinstance(kept, bool) else None}
