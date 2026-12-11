"""Legal actions: every concrete action a person could take this turn, each already validated.

This is the world's per-turn tool catalog in closed form. Choice-based minds (like the
Decisions API backend) pick from it, so they can never submit an invalid action.
Each option has a short stable key, the Action it maps to, and a plain-English description.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from civsim.protocol.actions import ACTIONS, Action

if TYPE_CHECKING:
    from civsim.world.world import World

MAX_TRADE_OPTIONS = 8
MAX_PLACE_OPTIONS = 6


@dataclass(frozen=True)
class Option:
    key: str
    action: Action
    description: str

    def to_dict(self) -> dict:
        return {"key": self.key, "action": self.action.to_dict(), "description": self.description}


def _fmt(qty: dict[str, int]) -> str:
    return ", ".join(f"{v} {k}" for k, v in sorted(qty.items()))


def _tile_summary(world: "World", pos) -> str:
    t = world.tiles[pos]
    bits = [t.terrain]
    res = {k: v for k, v in t.resources.items() if v > 0}
    if res:
        bits.append(_fmt(res))
    if t.building_id:
        bits.append(f"a {world.buildings[t.building_id].type}")
    here = [p.name for p in world.people.values() if p.alive and p.pos == pos]
    if here:
        bits.append("with " + " and ".join(sorted(here)))
    return "; ".join(bits)


def legal_actions(world: "World", person_id: str) -> list[Option]:
    me = world.people[person_id]
    out: list[Option] = []

    def add(key: str, action: Action, desc: str) -> None:
        if world.validate(me, action) is None:
            out.append(Option(key, action, desc))

    # --- needs
    for food in sorted(f for f, r in world.resource_types.items() if r.food):
        if me.count(food):
            n = world.resource_types[food].nutrition
            cook = max((world.recipes[b.type].effects["cook_bonus"].get(food, 0)
                        for b in world.buildings_near(me.pos, "cook_bonus")), default=0)
            how = f"Cook and eat one {food} by the fire" if cook else f"Eat one {food}"
            add(f"eat_{food}", Action("eat", {"item": food}),
                f"{how} (+{n + cook} fullness; you have {me.count(food)}).")
    for b in sorted(world.buildings.values(), key=lambda b: b.id):
        if b.burning and world.distance(me.pos, b.pos) <= 1:
            whose = "your" if b.owner_id == person_id else (
                f"{world.people[b.owner_id].name}'s" if b.owner_id in world.people else "the")
            add(f"douse_{b.id}", Action("douse", {"building": b.id}),
                f"Try to put out the fire: {whose} {b.material} {b.type} is burning.")
    sheltered = " in the shelter of a hut" if world.buildings_near(me.pos, "rest_bonus") else ""
    add("rest", Action("rest"), f"Rest{sheltered} and recover energy (energy {me.energy}/10).")

    # --- gather
    for res in sorted(world.resource_types):
        tile = world.gather_tile(me, res) if world.resource_types[res] else None
        if tile is None:
            continue
        amount = world.gather_amount(me, res)
        where = "here" if tile.pos == me.pos else "from the water next to you"
        add(f"gather_{res}", Action("gather", {"resource": res}),
            f"Gather {res} {where} (+{amount}; {tile.resources.get(res, 0)} left there).")

    # --- move
    for d in world.grid.dirs:
        target = world.grid.step(me.pos, d)
        if world.in_bounds(target):
            add(f"move_{d}", Action("move", {"dir": d}),
                f"Walk {world.grid.dir_names[d]} to {_tile_summary(world, target)}.")

    # --- B2: hold something ready
    if world.spec.get("equip"):
        from civsim.world import equip
        h = equip.held(me)
        for name in sorted(me.inventory):
            it = world.items.get(name)
            if it is None or me.count(name) <= 0:
                continue
            if it.hunt_bonus > 0 and h.get("main") != name:
                add(f"equip_{name}", Action("equip", {"item": name, "hand": "main"}),
                    f"Hold your {name.replace('_', ' ')} ready in your main hand (hunting and fighting go better).")
            if it.guards > 0 and h.get("off") != name:
                add(f"equip_off_{name}", Action("equip", {"item": name, "hand": "off"}),
                    f"Take up your {name.replace('_', ' ')} in your off hand (beasts wound you {it.guards} less).")

    # --- make
    for name in sorted(me.known_recipes):
        r = world.recipes.get(name)
        if r is None or r.kind == "idea" or any(d not in me.known_recipes for d in r.requires_known):
            continue                                 # (an idea is studied, not made; T1: a recipe waits on its ideas)
        if r.kind == "item":
            what = f" ({r.description})" if r.description else ""
            have = me.count(name)
            made = getattr(r, "makes", 1)
            add(f"craft_{name}", Action("craft", {"item": name}),
                (f"Make {made} {name} using {_fmt(r.cost)}{what}" if made != 1 else
                 f"Craft {'another' if have else 'a'} {name} using {_fmt(r.cost)}{what}")
                + (f"; you already have {have}." if have else "."))
        else:
            from civsim.world import elements
            what = f" ({r.description})" if r.description else ""
            add(f"build_{name}", Action("build", {"type": name}),
                f"Build a {name} here using {_fmt(r.cost)}{what}.")
            for m in elements.material_options(r):
                if m != elements.default_material(r):
                    add(f"build_{name}_{m}", Action("build", {"type": name, "material": m}),
                        f"Build a {name} of {m} here using {_fmt(elements.cost_with(r, m))}{what}.")

    # --- study (T2): insight toward an idea whose groundwork you know
    if world.spec.get("tech"):
        from civsim.world import tech
        for name in tech.studyable(world, me)[:6]:
            r = world.recipes[name]
            left = tech.cost(world, me.id, r) - tech.insight(me).get(name, 0)
            _, place = tech.place_bonus(world, me.pos)
            add(f"study_{name}", Action("study", {"idea": name}),
                f"Study {name.replace('_', ' ')} ({r.description.rstrip('.').lower()}; {left:.0f} insight to go"
                + (f", the {place} helps" if place else "") + ").")

    # --- parts (M17): shape what you carry, place parts on your tile, take them back
    if world.shapes:
        from civsim.world import parts as P
        for sname, sh in sorted(world.shapes.items()):
            if any(d not in me.known_recipes for d in getattr(sh, "requires_known", ())):
                continue                             # T1: a kiln needs pottery
            for material, n in sh.sources:
                add(f"shape_{sname}_{material}", Action("shape", {"shape": sname, "material": material}),
                    f"Shape {n} {material} into a {material} {sname}.")
        here = P.parts_at(world, me.pos)
        free = [s for s in P.slots(world) if s not in here]
        placing = 0
        for item in sorted(i for i in me.inventory if i in P.part_items(world)):
            material, sname = P.part_items(world)[item]
            for slot in free:
                if placing >= MAX_PLACE_OPTIONS:
                    break
                before = len(out)
                if "@" in slot:                      # build grid (M29)
                    from civsim.world.build import describe_slot, split
                    name, lv = split(slot)
                    action = Action("place", {"part": item, "slot": name, "level": lv})
                    text = f"Place your {material} {sname}: {describe_slot(world, slot)} of your tile."
                else:
                    where = slot.replace("edge_", f"{world.grid.dir_names.get(slot[5:], '')} edge ").strip() if slot.startswith("edge_") else slot
                    action = Action("place", {"part": item, "slot": slot})
                    text = f"Place your {material} {sname} on the {where} of your tile."
                add(f"place_{item}_{slot}", action, text)
                placing += len(out) - before
        for slot, part in sorted(here.items()):
            if "@" in slot:
                from civsim.world.build import describe_slot, split
                name, lv = split(slot)
                add(f"take_{slot}", Action("take", {"slot": name, "level": lv}),
                    f"Take back the {part.material} {part.shape} ({describe_slot(world, slot)}).")
            else:
                add(f"take_{slot}", Action("take", {"slot": slot}), f"Take back the {part.material} {part.shape} from the {slot} slot.")

    # --- trade replies
    for o in world.pending_offers():
        oid = o.id
        if o.to_id != person_id:
            continue
        who = world.people[o.from_id].name
        add(f"accept_{oid}", Action("respond_trade", {"offer_id": oid, "accept": True}),
            f"Accept {who}'s offer: you get {_fmt(o.give)}, you give {_fmt(o.want)}.")
        add(f"decline_{oid}", Action("respond_trade", {"offer_id": oid, "accept": False}),
            f"Decline {who}'s offer of {_fmt(o.give)} for your {_fmt(o.want)}.")

    # --- social
    others = [p for pid, p in sorted(world.people.items())
              if pid != person_id and p.alive and world.distance(me.pos, p.pos) <= world.trade_range(me, p)]
    for other in others:
        if world.distance(me.pos, other.pos) <= 1:
            add(f"chat_{other.id}", Action("talk", {"to": other.id}), f"Chat with {other.name}.")
            for rec in sorted(me.known_recipes):
                note = "" if rec not in other.known_recipes else " (they may already know it)"
                r = world.recipes.get(rec)
                if r is not None and r.kind == "idea":   # T1: ideas are explained, to those ready for them
                    if rec in other.known_recipes or any(d not in other.known_recipes for d in r.requires_known):
                        continue
                    add(f"teach_{other.id}_{rec}", Action("talk", {"to": other.id, "topic": rec}),
                        f"Explain {rec.replace('_', ' ')} to {other.name}.")
                    continue
                add(f"teach_{other.id}_{rec}", Action("talk", {"to": other.id, "topic": rec}),
                    f"Show {other.name} how to make a {rec}{note}.")

    # Trade offers: only for things this person could use (recipe materials they lack, or food),
    # paid with their most plentiful non-tool goods. Capped so offers can't crowd out other choices.
    needed: dict[str, int] = {}
    for name in me.known_recipes:
        r = world.recipes.get(name)
        if r is None or me.count(name):
            continue
        for k, v in r.cost.items():
            if me.count(k) < v:
                needed[k] = max(needed.get(k, 0), v - me.count(k))
    wants = sorted(needed) + sorted(f for f, r in world.resource_types.items() if r.food and f not in needed)
    tools = set(world.items)
    gives = [k for k, v in sorted(me.inventory.items(), key=lambda kv: (-kv[1], kv[0]))
             if v > 0 and k not in tools and k not in needed][:2]
    if world.life:
        from civsim.world import lifecycle
        asked = set(lifecycle.proposals_to(world, person_id))
        for other in others:
            desc = (f"Agree to start a family with {other.name}, who asked you." if other.id in asked
                    else f"Ask {other.name} to start a family with you.")
            add(f"family_{other.id}", Action("start_family", {"with": other.id}), desc)

    trades = []
    for other in others:
        for want in wants:
            if other.count(want) == 0:          # only ask for what they visibly carry
                continue
            for give in gives:
                if want != give:
                    trades.append((f"offer_{other.id}_{give}1_for_{want}1",
                                   Action("offer_trade", {"to": other.id, "give": {give: 1}, "want": {want: 1}}),
                                   f"Offer {other.name} 1 {give} for 1 {want}."))
    for key, action, desc in trades[:MAX_TRADE_OPTIONS]:
        add(key, action, desc)

    if world.spec.get("arcana"):                     # A1-A5: magic, for those with a talent
        from civsim.world import arcana
        for lode in arcana.talent(world, me):
            power = arcana.lodes(world)[lode]["power"]
            add(f"attune_{lode}", Action("attune", {"lode": lode}), f"Take {arcana.item_of(world, lode)} into your reserve.")
            add(f"burn_{lode}", Action("burn", {"lode": lode, "on": True}),
                f"Burn {lode}: {power} ({arcana.lodes(world)[lode]['does']}).")
            add(f"stop_{lode}", Action("burn", {"lode": lode, "on": False}), f"Stop burning {lode}.")
        for kind, rule in arcana.RITUALS.items():
            add(f"ritual_{kind}", Action("ritual", {"kind": kind}), f"Begin or join a {kind} ritual here ({rule['does']}).")
    add("wait", Action("wait"), "Do nothing this turn.")
    assert all(o.action.type in ACTIONS for o in out)
    return out
