"""B1 of docs/next-plan.md: the crafting book for the person the player plays.

Ideas taken from open-source games: Luanti's craft guide (search; a recipe's parts back to raw materials; who can
teach what you don't know), Cataclysm: DDA (categories; what's missing shown plainly, with tools and stations) and
Veloren (recipes made at stations; what you can make now first). Everything comes from the world as it is; the
player's choices still go through `world.validate` as actions (`play: {craft | design | make}`).
"""
from __future__ import annotations

CATEGORIES = ("Weapons", "Tools", "Travel", "Food and healing", "Light", "Materials", "Goods", "Buildings")
TEACH_RANGE = 12          # people this near who know a recipe you don't are named as teachers


def category(world, name: str) -> str:
    r = world.recipes[name]
    if r.kind != "item":
        return "Buildings"
    it = world.items.get(name)
    if it is None:
        return "Goods"
    if it.hunt_bonus > 0:
        return "Weapons"
    if it.travel or it.carry or name in ("boat", "horse", "raft", "canoe"):
        return "Travel"
    if it.heal:
        return "Food and healing"
    if name == "torch" or "light" in it.properties:
        return "Light"
    if it.gather_bonus or it.enables:
        return "Tools"
    if getattr(r, "station", ""):
        return "Materials"
    return "Goods"


def _fits(world, person, prop: str) -> list[str]:
    """What the person carries that has this quality."""
    props = lambda n: (world.resource_types[n].properties if n in world.resource_types  # noqa: E731
                       else getattr(world.items.get(n), "properties", ()))
    return sorted(n for n, c in person.inventory.items() if c > 0 and prop in (props(n) or ()))


def _where(mind, wanted: set, pos, grid) -> dict:
    """Where the person last saw each wanted resource (nearest), from their own memory of tiles."""
    out = {}
    if mind is None or not wanted:
        return out
    for tp, t in (getattr(mind, "seen", None) or {}).items():
        for res, n in (t.get("resources") or {}).items():
            if res in wanted and n > 0:
                d = grid.distance(pos, tp)
                if res not in out or d < out[res][0]:
                    out[res] = (d, list(tp))
    return {r: {"pos": p, "distance": d} for r, (d, p) in out.items()}


def book(world, pid: str, mind=None) -> dict:
    from civsim.protocol.actions import Action
    from civsim.world import elements
    me = world.people[pid]
    teachers = [q for q in world.people.values() if q.alive and q.id != pid
                and world.distance(q.pos, me.pos) <= TEACH_RANGE]
    entries, lacking_all = [], set()
    for name in sorted(world.recipes):
        r = world.recipes[name]
        if r.kind not in ("item", "building"):
            continue
        known = name in me.known_recipes
        cost = dict(elements.cost_with(r, None)) if not r.needs else dict(r.cost)
        have = {k: me.count(k) for k in cost}
        lacking = {k: v - have[k] for k, v in cost.items() if have[k] < v}
        lacking_all |= set(lacking)
        action = Action("craft", {"item": name}) if r.kind == "item" else Action("build", {"type": name})
        err = world.validate(me, action) if known else None
        e = {"name": name, "label": name.replace("_", " "), "kind": r.kind, "category": category(world, name),
             "known": known, "ready": known and err is None, "error": err, "cost": cost, "have": have,
             "lacking": lacking, "description": r.description,
             **({"makes": r.makes} if getattr(r, "makes", 1) != 1 else {}),
             **({"station": r.station} if getattr(r, "station", "") else {}),
             **({"needs": {p: {"count": n, "carried": _fits(world, me, p)} for p, n in sorted(r.needs.items())}}
                if r.needs else {}),
             **({"requires": [k for k in r.requires_known if k not in me.known_recipes]}
                if any(k not in me.known_recipes for k in r.requires_known) else {})}
        it = world.items.get(name)
        if it is not None:
            e["does"] = _does(it)
        if not known:
            e["teachers"] = [{"id": q.id, "name": q.name} for q in teachers if name in q.known_recipes][:3]
        entries.append(e)
    order = {c: i for i, c in enumerate(CATEGORIES)}
    entries.sort(key=lambda e: (not e["ready"], not e["known"], order.get(e["category"], 99), e["name"]))
    out = {"recipes": entries, "categories": list(CATEGORIES),
           "where": _where(mind, lacking_all, me.pos, world.grid)}
    if world.spec.get("monuments"):                   # B3: monuments to found, for the walk-view hotbar
        from civsim.world import monuments
        out["blueprints"] = monuments.catalog(world, me)
    if world.spec.get("designs"):
        from civsim.world import designs
        out["designs"] = designs.view(world, me)
        out["forms"] = list(designs.FORMS)
        out["traits"] = {t: v[2] for t, v in designs.TRAITS.items()}
    return out


def _does(it) -> list[str]:
    out = []
    if it.hunt_bonus:
        out.append(f"hunting +{round(it.hunt_bonus * 100)}%")
    for res, n in sorted((it.gather_bonus or {}).items()):
        out.append(f"+{n} {res} per gather")
    if it.enables:
        out.append("lets you " + ", ".join(it.enables))
    if it.travel:
        out.append("travel over " + ", ".join(it.travel))
    if it.carry:
        out.append(f"carry {it.carry} more")
    if it.heal:
        out.append(f"heals {it.heal}")
    return out
