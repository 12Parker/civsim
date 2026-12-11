"""K1 of docs/creation-plan.md: open crafting. Anything a person makes is a *design*: materials + a form + a name.

What a design does is its **traits** (cuts, floats, warms...), each with a strength 1-4. A maker with a model
*proposes* traits, strengths and reasons; the world *approves* them within limits (Cameron, 15 Nov 2026):

- a trait needs the right qualities in the materials (cuts needs something sharp; floats something buoyant...)
  and a form it can take (a blade can cut; a vessel can't);
- its strength can't exceed what the materials can give: 1 + half the units that have those qualities (at most 3),
  +1 when they're fine materials (quality 4-5: crystal, copper, tin, obsidian, leather, cloth, planks, bricks);
- at most 3 traits.

Anything over the limits is trimmed, with the reason, and the maker hears it. Minds without a model (and the fake
model) leave traits out and get what the table allows, so rule-bot runs stay reproducible.

A design made becomes an item, "d:<id>", that does what its traits say while carried (see EFFECTS). Others learn a
design when they're taught it in talk (topic "d:<id>"); `make` builds another from the same materials; making one
again with better materials and `base` set is a new version.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from civsim.world.world import World

FORMS = ("blade", "point", "handle", "binding", "vessel", "frame", "wheel", "sheet", "cord", "weight", "lens",
         "figure", "ornament", "garment", "pipe", "tool")
# trait -> (groups of qualities: every group needs at least one, forms it can take, what it does)
TRAITS = {
    "cuts": ([("sharp",)], ("blade", "point", "tool"), "more wood, fiber and reeds per gather"),
    "digs": ([("hard",), ("heavy", "sturdy")], ("point", "blade", "tool", "frame", "weight"),
             "more stone, flint, clay, ore and ochre per gather"),
    "catches": ([("fibrous", "sharp", "flexible")], ("cord", "point", "vessel", "frame"), "more fish per catch"),
    "hunts": ([("sharp",), ("sturdy", "flexible")], ("point", "blade"), "hunting succeeds more often"),
    "carries": ([("fibrous", "flexible", "soft")], ("vessel", "frame", "sheet", "cord"), "carry more"),
    "floats": ([("buoyant",)], ("frame", "sheet", "vessel"), "cross rivers (and, strong enough, the sea)"),
    "warms": ([("warm", "soft", "fibrous")], ("sheet", "garment", "binding"), "keeps out the high cold"),
    "lights": ([("fuel", "glassy")], ("handle", "vessel", "lens"), "light underground"),
    "protects": ([("hard", "sturdy")], ("sheet", "frame", "garment"), "animals hurt you less"),
    "rolls": ([("sturdy",), ("hard",)], ("wheel",), "moves heavy loads (monuments)"),
    "holds_water": ([("moldable", "hard", "glassy")], ("vessel",), "holds water"),
    "makes_music": ([("fibrous", "hard", "glassy", "flexible")], ("cord", "pipe", "vessel", "frame"), "music"),
    "decorates": ([("pigment", "glassy", "metal", "hard", "soft")], ("figure", "ornament", "sheet"), "beauty"),
}
QUALITY = {"crystal": 5, "copper": 4, "tin": 4, "obsidian": 4, "leather": 4, "cloth": 4, "planks": 4, "bricks": 4}
MAX_TRAITS, MAX_UNITS, MAX_STRENGTH = 3, 8, 4
CUT = ("wood", "fiber", "reeds")
DIG = ("stone", "flint", "clay", "copper_ore", "tin", "ochre")


def enabled(world: "World") -> bool:
    return bool(world.spec.get("designs"))


def book(world: "World") -> dict:
    return world.__dict__.setdefault("designs", {})


def known(person) -> set:
    return person.__dict__.setdefault("designs", set())


def quality(world: "World", item: str) -> int:
    if item.startswith("d:") and item in book(world):
        return book(world)[item]["quality"]
    return QUALITY.get(item, 3)


# ---------------------------------------------------------------- what materials allow

def caps(world: "World", materials: dict, form: str, bonus: int = 0) -> dict:
    """{trait: the strongest it can be} for these materials in this form."""
    out = {}
    for trait, (groups, forms, _) in TRAITS.items():
        if form not in forms:
            continue
        per_group = []
        for group in groups:
            units = [(n, quality(world, m)) for m, n in materials.items()
                     if any(q in world.properties_of(m) for q in group)]
            per_group.append(units)
        if not all(per_group):
            continue
        n = min(sum(u for u, _ in g) for g in per_group)
        rel = [q for g in per_group for _, q in g]
        fine = 1 if rel and sum(rel) / len(rel) >= 4 else 0
        out[trait] = min(MAX_STRENGTH, min(3, 1 + n // 2) + fine + bonus)
    return out


def approve(world: "World", materials: dict, form: str, proposed: dict | None, bonus: int = 0) -> tuple[dict, dict]:
    """(approved traits, {trait: why it was cut or lowered}). No proposal: the strongest the table allows."""
    allowed = caps(world, materials, form, bonus)
    if not proposed:
        best = sorted(allowed.items(), key=lambda kv: (-kv[1], kv[0]))[:MAX_TRAITS]
        return dict(best), {}
    out, trimmed = {}, {}
    for trait, strength in proposed.items():
        if trait not in TRAITS:
            trimmed[str(trait)] = "no such quality"
            continue
        if trait not in allowed:
            groups, forms, _ = TRAITS[trait]
            trimmed[trait] = (f"a {form} can't do that" if form not in forms else
                              "nothing in it is " + " or ".join("/".join(g) for g in groups))
            continue
        s = strength if isinstance(strength, int) and not isinstance(strength, bool) and strength > 0 else 1
        if s > allowed[trait]:
            trimmed[trait] = f"these materials only manage {allowed[trait]}"
            s = allowed[trait]
        out[trait] = s
    if len(out) > MAX_TRAITS:
        for trait, _ in sorted(out.items(), key=lambda kv: (kv[1], kv[0]))[:len(out) - MAX_TRAITS]:
            trimmed[trait] = f"a thing can do at most {MAX_TRAITS} things well"
            del out[trait]
    return out, trimmed


# ---------------------------------------------------------------- actions

def _materials(params) -> dict | None:
    mats = params.get("materials")
    if not isinstance(mats, dict) or not 0 < len(mats) <= 4:
        return None
    if not all(isinstance(k, str) and isinstance(v, int) and not isinstance(v, bool) and v > 0 for k, v in mats.items()):
        return None
    return mats


def validate_design(world: "World", person, params) -> str | None:
    if not enabled(world):
        return "this world has no open crafting"
    mats = _materials(params)
    if mats is None:
        return "materials must be {item: count} with 1-4 kinds"
    if sum(mats.values()) > MAX_UNITS:
        return f"at most {MAX_UNITS} things go into one design"
    if not person.has_all(mats):
        return f"you don't have {mats}"
    if params.get("form") not in FORMS:
        return f"form must be one of {', '.join(FORMS)}"
    name = params.get("name")
    if not isinstance(name, str) or not name.strip() or len(name) > 40:
        return "give it a name (up to 40 characters)"
    if not caps(world, mats, params["form"]):
        return f"a {params['form']} of {', '.join(mats)} wouldn't do anything; try other materials or another form"
    base = params.get("base")
    if base is not None and base not in known(person):
        return "you can only improve a design you know"
    return None


def apply_design(world: "World", person, params) -> None:
    mats, form = dict(params["materials"]), params["form"]
    proposed = params.get("traits") if isinstance(params.get("traits"), dict) else None
    bonus = 0
    if world.spec.get("works"):                         # G2: a workshop
        from civsim.world import works
        bonus = works.design_bonus(world, person.pos)
    traits, trimmed = approve(world, mats, form, proposed, bonus)
    person.remove_all(mats)
    designs = book(world)
    base = designs.get(params.get("base")) if params.get("base") else None
    did = f"d:{len(designs) + 1}"
    q = round(sum(quality(world, m) * n for m, n in mats.items()) / sum(mats.values()), 1)
    d = {"id": did, "name": params["name"].strip(), "by": person.id, "turn": world.turn, "materials": mats,
         "form": form, "traits": traits, "quality": q, "version": (base["version"] + 1) if base else 1,
         "base": base["id"] if base else None,
         "description": str(params.get("description") or "")[:200],
         "proposal": ({"traits": proposed, "why": params.get("why") or {}} if proposed else None),
         "makers": 1}
    designs[did] = d
    known(person).add(did)
    person.add(did, 1)
    world.emit("designed", person.id, {"design": did, "name": d["name"], "form": form, "traits": traits,
                                       "trimmed": trimmed, "materials": mats, "version": d["version"]})
    if base and sum(traits.values()) > sum(base["traits"].values()):
        world.emit("improved", person.id, {"design": did, "from": base["id"], "name": d["name"],
                                           "by_before": base["by"]}, [base["by"]] if base["by"] != person.id else [])


def validate_tinker(world: "World", person, params) -> str | None:
    """K2: like designing, but trying toward a purpose; trying never fails as an action (nothing is lost)."""
    if not enabled(world):
        return "this world has no open crafting"
    mats = _materials(params)
    if mats is None or sum(mats.values()) > MAX_UNITS:
        return f"materials must be {{item: count}} with 1-4 kinds, up to {MAX_UNITS}"
    if not person.has_all(mats):
        return f"you don't have {mats}"
    if params.get("form") is not None and params["form"] not in FORMS:
        return f"form must be one of {', '.join(FORMS)}"
    if params.get("want") is not None and params["want"] not in TRAITS:
        return f"want must be one of {', '.join(TRAITS)}"
    return None


def apply_tinker(world: "World", person, params) -> None:
    mats, want = dict(params["materials"]), params.get("want")
    forms = [params["form"]] if params.get("form") else list(TRAITS[want][1] if want else FORMS)
    best = None
    for form in forms:                                   # the form that does what they want best
        c = caps(world, mats, form)
        score = (c.get(want, 0) if want else 0, sum(c.values()))
        if c and (best is None or score > best[0]):
            best = (score, form, c)
    if best is None or (want and not best[2].get(want)):
        groups = TRAITS[want][0] if want else []
        hint = ("it needs something " + " and something ".join("/".join(g) for g in groups)) if want else \
            "nothing came of it"
        world.emit("tinker_failed", person.id, {"materials": mats, "want": want, "hint": hint})
        return
    _, form, c = best
    traits = {want: c[want]} if want else {}
    for t, s in sorted(c.items(), key=lambda kv: (-kv[1], kv[0])):
        if len(traits) < MAX_TRAITS:
            traits.setdefault(t, s)
    name = str(params.get("name") or "").strip()[:40] or f"{max(mats, key=lambda m: mats[m]).replace('_', ' ')} {form}"
    apply_design(world, person, {"materials": mats, "form": form, "name": name, "traits": traits,
                                 "description": f"tinkered toward something that {want}" if want else "tinkered"})


def validate_make(world: "World", person, params) -> str | None:
    did = params.get("design")
    if did not in book(world) or did not in known(person):
        return "you don't know that design"
    if not person.has_all(book(world)[did]["materials"]):
        return f"you need {book(world)[did]['materials']}"
    return None


def apply_make(world: "World", person, params) -> None:
    d = book(world)[params["design"]]
    person.remove_all(d["materials"])
    person.add(d["id"], 1)
    first = person.id not in d.setdefault("made_by", [])
    if first:
        d["made_by"].append(person.id)
        d["makers"] = len(d["made_by"]) + (0 if d["by"] in d["made_by"] else 1)
    world.emit("made", person.id, {"design": d["id"], "name": d["name"], "inventor": d["by"]},
               [d["by"]] if first and d["by"] != person.id else [])


def teach(world: "World", speaker, listener, topic) -> str | None:
    if topic in book(world) and topic in known(speaker) and topic not in known(listener):
        known(listener).add(topic)
        return topic
    return None


# ---------------------------------------------------------------- effects while carried

def strength(world: "World", person, trait: str) -> int:
    designs = book(world)
    return max([0] + [designs[k]["traits"].get(trait, 0) for k, n in person.inventory.items()
                      if n and k.startswith("d:") and k in designs])


def gather_bonus(world: "World", person, resource: str) -> int:
    trait = "cuts" if resource in CUT else "digs" if resource in DIG else "catches" if resource == "fish" else None
    s = strength(world, person, trait) if trait else 0
    return (s + 1) // 2


def properties(world: "World", item: str) -> tuple:
    """A design's qualities are its materials' (so designs can go into other designs)."""
    d = book(world).get(item)
    if not d:
        return ()
    return tuple(sorted({p for m in d["materials"] for p in world.properties_of(m)}))


def view(world: "World", person) -> dict:
    designs = book(world)
    return {did: {"name": d["name"], "form": d["form"], "traits": d["traits"], "materials": d["materials"],
                  "version": d["version"], "by": d["by"]}
            for did, d in sorted(designs.items()) if did in known(person)}
