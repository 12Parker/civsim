"""The action catalog: the only things a person can do.

Each action has a validator (returns an error string or None) and an apply
function. Minds never call these; the World does. Validators must tolerate
garbage params, because LLM output will eventually arrive here.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Callable

from civsim.body.person import MAX_ENERGY, REST_GAIN
from civsim.protocol.trade import MAX_OPEN_OFFERS, OFFER_LIFETIME, OFFER_RANGE, TradeOffer
from civsim.world.building import Building

if TYPE_CHECKING:
    from civsim.body.person import Person
    from civsim.world.world import World

TALK_RANGE = 1
MAX_MESSAGE_LEN = 200
# How a line is said (conversations, C1). The listener's mind reads it: jokes warm, arguments sting.
TONES = ("friendly", "joking", "teasing", "arguing", "comforting", "teaching", "serious", "apologizing", "sad")


@dataclass
class Action:
    type: str
    params: dict[str, Any] = field(default_factory=dict)
    reason: str = ""

    @classmethod
    def from_dict(cls, d: Any) -> "Action":
        if not isinstance(d, dict) or not isinstance(d.get("type"), str):
            raise ValueError("action must be an object with a string 'type'")
        params = d.get("params", {})
        if not isinstance(params, dict):
            raise ValueError("action 'params' must be an object")
        return cls(type=d["type"], params=dict(params), reason=str(d.get("reason", ""))[:MAX_MESSAGE_LEN])

    def to_dict(self) -> dict:
        return {"type": self.type, "params": self.params, "reason": self.reason}


Validator = Callable[["World", "Person", dict], "str | None"]
Applier = Callable[["World", "Person", dict], None]
BatchApplier = Callable[["World", list], None]


@dataclass(frozen=True)
class ActionSpec:
    name: str
    params: dict[str, str]          # param name -> description (shown to minds)
    description: str
    energy_cost: int
    validate: Validator
    apply: Applier | None = None
    batch_apply: BatchApplier | None = None   # resolves all actions of this type together

    def to_catalog(self) -> dict:
        return {"name": self.name, "params": self.params,
                "description": self.description, "energy_cost": self.energy_cost}


# ---------------------------------------------------------------- helpers

def _qty_dict(value: Any) -> dict[str, int] | None:
    """A non-empty {name: positive int} dict with at most 3 entries, or None."""
    if not isinstance(value, dict) or not 0 < len(value) <= 3:
        return None
    out = {}
    for k, v in value.items():
        if not isinstance(k, str) or isinstance(v, bool) or not isinstance(v, int) or v <= 0:
            return None
        out[k] = v
    return out


def _other_person(world: "World", person: "Person", pid: Any, max_dist: int) -> "tuple[Person | None, str | None]":
    if not isinstance(pid, str) or pid not in world.people:
        return None, f"no such person '{pid}'"
    other = world.people[pid]
    if other.id == person.id:
        return None, "cannot do that with yourself"
    if not other.alive:
        return None, f"{other.name} is gone"
    if world.distance(person.pos, other.pos) > max_dist:
        return None, f"{other.name} is too far away"
    if person.__dict__.get("depth", 0) != other.__dict__.get("depth", 0):   # T7: one of you is underground
        return None, f"{other.name} is {'below' if other.__dict__.get('depth', 0) else 'above'} you, out of reach"
    return other, None


def _recipe_error(world: "World", person: "Person", name: Any, kind: str, material: Any = None) -> str | None:
    if not isinstance(name, str) or name not in world.recipes:
        return f"unknown recipe '{name}'"
    r = world.recipes[name]
    if r.kind != kind:
        return f"{name} is a {r.kind}, not a {kind}"
    if name not in person.known_recipes:
        return f"you don't know how to make {name}"
    missing = [d for d in r.requires_known if d not in person.known_recipes]
    if missing:
        return f"{name} needs knowledge of {missing}"
    if r.min_skill:                                    # W2: masterwork needs a master
        from civsim.world import skills
        err = skills.lacking(world, person, r)
        if err:
            return err
    from civsim.world import elements
    err = elements.material_error(world, r, material)
    if err:
        return err
    cost = elements.cost_with(r, material)
    lacking = {k: v - person.count(k) for k, v in cost.items() if person.count(k) < v}
    if lacking:
        return f"missing materials for {name}: {lacking}"
    station = getattr(r, "station", "")
    if station:
        from civsim.world import stations
        if not stations.near(world, person.pos, station):
            return f"{name} needs a {station} within {stations.RADIUS} tiles"
    if r.needs and world.full_cost(person, r, material) is None:
        wanted = ", ".join(f"{n} {p}" for p, n in sorted(r.needs.items()))
        return f"{name} needs materials that are {wanted}"
    return None


# ---------------------------------------------------------------- move

def validate_move(world, person, params):
    if params.get("dir") not in world.grid.dirs:
        return f"dir must be one of {', '.join(world.grid.dirs)}"
    target = world.grid.step(person.pos, params["dir"])
    if not world.in_bounds(target):
        return "that is the edge of the world"
    if person.__dict__.get("depth", 0):                  # T7: underground, only cave passages
        from civsim.world import caves
        return caves.move_error(world, person, target)
    if not world.walkable(target) and world.tiles[target].terrain not in world.can_cross(person):
        return f"cannot walk onto {world.tiles[target].terrain}"
    from civsim.world import height                   # T4: cliffs (geo worlds)
    if height.enabled(world):
        err = height.move_error(world, person, target)
        if err:
            return err
    if world.placed:                                # build grid (M30): walls block, doors don't
        from civsim.world import build
        if build.enabled(world):
            wall = world.placed.get(build.canonical(world, person.pos, f"wall_{params['dir']}@0"))
            if wall is not None and wall.shape != "door":
                return f"a {wall.material} wall is in the way"
    return None


def apply_move(world, person, params):
    old, person.pos = person.pos, world.grid.step(person.pos, params["dir"])
    world.emit("moved", person.id, {"from": list(old), "to": list(person.pos)})
    if world.spec.get("works"):                            # B2: roads wear in; road to road costs nothing
        from civsim.world import works
        if not works.ride_on(world, person, old, params["dir"]):   # G2: a rider goes one tile further
            works.sail_on(world, person, params["dir"])            # L6: and a sailor on the water
        if works.after_move(world, person, old):
            person.energy += 1
            return
    from civsim.world import height
    if height.enabled(world):
        height.after_move(world, person, old)              # T4: climbing costs energy


# ---------------------------------------------------------------- gather

def validate_gather(world, person, params):
    res = params.get("resource")
    if not isinstance(res, str) or res not in world.resource_types:
        return f"unknown resource '{res}'"
    rt = world.resource_types[res]
    if rt.requires_tool and person.count(rt.requires_tool) == 0 and not any(
            res in it.enables and person.count(n) > 0 for n, it in world.items.items()):
        return f"you need a {rt.requires_tool} to gather {res}"
    if person.space() <= 0:
        return "inventory full"
    if world.gather_tile(person, res) is None:
        where = "next to you" if rt.gather_from == "adjacent" else "here"
        return f"no {res} {where}"
    return None


def batch_gather(world, group):
    """Resolve all gathers together so contested resources split fairly (1 unit at a time, by id)."""
    claims, holders = defaultdict(list), {}
    for person, params in group:
        res = params["resource"]
        tile = world.gather_tile(person, res)
        key = (tile.pos, getattr(tile, "depth", 0), res)          # T7: a cave cell shares its tile's position
        holders[key] = tile
        claims[key].append((person, world.gather_amount(person, res)))

    for key in sorted(claims):
        pos, _, res = key
        tile = holders[key]
        entries = sorted(claims[key], key=lambda e: e[0].id)
        remaining = {p.id: want for p, want in entries}
        got = {p.id: 0 for p, _ in entries}
        while tile.resources.get(res, 0) > 0 and any(remaining.values()):
            for p, _ in entries:
                if remaining[p.id] > 0 and tile.resources.get(res, 0) > 0:
                    tile.resources[res] -= 1
                    remaining[p.id] -= 1
                    got[p.id] += 1
        contested = len(entries) > 1
        others = [p.id for p, _ in entries]
        for p, _ in entries:
            inv = [o for o in others if o != p.id]
            if got[p.id]:
                p.add(res, got[p.id])
                world.emit("gathered", p.id, {"resource": res, "amount": got[p.id],
                                              "tile": list(pos), "contested": contested}, inv)
            else:
                world.emit("gather_failed", p.id, {"resource": res, "tile": list(pos),
                                                   "reason": "someone else took the last of it"}, inv)


# ---------------------------------------------------------------- eat

def validate_eat(world, person, params):
    item = params.get("item")
    it = world.items.get(item) if isinstance(item, str) else None
    if it is not None and it.heal:                    # L6: a remedy (a poultice) is used, not eaten
        if person.count(item) == 0:
            return f"you have no {item}"
        if person.health >= world.body.max_health:
            return "you are not hurt"
        return None
    rt = world.resource_types.get(item) if isinstance(item, str) else None
    if rt is None or not rt.food:
        return f"'{item}' is not food"
    if person.count(item) == 0:
        return f"you have no {item}"
    if person.satiety >= world.body.max_satiety:
        return "you are full"
    return None


def apply_eat(world, person, params):
    item = params["item"]
    it = world.items.get(item)
    if it is not None and it.heal:                    # L6: a remedy
        person.remove(item, 1)
        before = person.health
        person.health = min(world.body.max_health, person.health + it.heal)
        world.emit("healed", person.id, {"item": item, "health_before": before, "health_after": person.health})
        return
    before = person.satiety
    person.remove(item, 1)
    fires = world.buildings_near(person.pos, "cook_bonus")
    bonus = max((world.recipes[b.type].effects["cook_bonus"].get(item, 0) for b in fires), default=0)
    rt = world.resource_types[item]
    person.satiety = min(world.body.max_satiety, person.satiety + rt.nutrition + bonus)
    health = rt.effects.get("health", 0)
    data = {"item": item, "satiety_before": before, "satiety_after": person.satiety, "cooked": bonus > 0}
    if health:
        data["health_change"] = health
        person.health = max(0, min(world.body.max_health, person.health + health))
    world.emit("ate", person.id, data)
    if health < 0:
        onlookers = [o.id for o in world.people.values() if o.alive and o.id != person.id
                     and world.distance(o.pos, person.pos) <= 2]
        world.emit("sickened", person.id, {"item": item, "health": person.health}, onlookers)
        if person.health <= 0:
            world.kill(person.id, "poison")
    elif health > 0:
        world.emit("healed", person.id, {"health": person.health, "by": item})


# ---------------------------------------------------------------- craft / build

def validate_equip(world, person, params):          # B2: holding things (world/equip.py)
    from civsim.world import equip
    return equip.validate_equip(world, person, params)


def apply_equip(world, person, params):
    from civsim.world import equip
    equip.apply_equip(world, person, params)


def validate_quest(world, person, params):          # H1: a party's quest log (world/party.py)
    from civsim.world import party
    return party.validate_quest(world, person, params)


def apply_quest(world, person, params):
    from civsim.world import party
    party.apply_quest(world, person, params)


def validate_craft(world, person, params):
    return _recipe_error(world, person, params.get("item"), "item")


def apply_craft(world, person, params):
    name = params["item"]
    used = world.full_cost(person, world.recipes[name])
    person.remove_all(used)
    makes = getattr(world.recipes[name], "makes", 1)
    person.add(name, makes)
    data = {"item": name, "used": used}
    if world.spec.get("works"):                            # B1: a smithy saves material
        from civsim.world import works
        saved = works.smithy_refund(world, person, used)
        if saved:
            data["saved"] = saved
    if makes != 1:
        data["made"] = makes
    if "skills" in world.spec:                             # W2: how well it was made
        from civsim.world import skills
        q = skills.roll_quality(world, person, skills.recipe_skill(world, name))
        skills.note_quality(person, name, q)
        data["quality"] = q
    world.emit("crafted", person.id, data)


def validate_build(world, person, params):
    err = _recipe_error(world, person, params.get("type"), "building", params.get("material"))
    if err:
        return err
    from civsim.world import works
    if works.enabled(world):                           # B1-B2: where some buildings can go
        if params["type"] == "bridge":
            return works.bridge_target(world, person, params)[1]
        err = works.placement_error(world, person, params["type"], params)
        if err:
            return err
    tile = world.tiles[person.pos]
    if not world.terrain_by_name[tile.terrain].buildable:
        return f"cannot build on {tile.terrain}"
    if tile.building_id is not None:
        return f"there is already a {world.buildings[tile.building_id].type} here"
    if world.placed and any((person.pos, s) in world.placed for s in _slots(world)):
        return "parts are in the way here; take them first"
    spacing = world.recipes[params["type"]].spacing
    if spacing and any(b.type == params["type"] and world.distance(b.pos, person.pos) <= spacing
                       for b in world.buildings.values()):
        return f"there is already a {params['type']} within {spacing} tiles"
    return None


def apply_build(world, person, params):
    from civsim.world import elements
    btype, material = params["type"], params.get("material")
    used = world.full_cost(person, world.recipes[btype], material)
    person.remove_all(used)
    where = person.pos
    if btype == "bridge" and world.spec.get("works"):      # B2: onto the river next to you
        from civsim.world import works
        where = works.bridge_target(world, person, params)[0]
    b = Building(id=world.next_id("b"), type=btype, owner_id=person.id, pos=where, built_turn=world.turn)
    elements.init_building(world, b, material)
    world.buildings[b.id] = b
    tile = world.tiles[where]
    tile.building_id = b.id
    effects = world.recipes[btype].effects
    for res, cfg in effects.get("tile_resources", {}).items():
        tile.max_resources[res] = max(tile.max_resources.get(res, 0), cfg["max"])
        tile.regen_every[res] = cfg["regen_every"]
    if "owner_capacity" in effects:
        person.capacity += effects["owner_capacity"]
    data = {"building_id": b.id, "type": btype, "pos": list(where)}
    if b.material and world.materials:
        data["material"] = b.material
    if "skills" in world.spec:                             # W2: a well-built house rests better
        from civsim.world import skills
        b.quality = data["quality"] = skills.roll_quality(world, person, "building")
    world.emit("built", person.id, data)


# ---------------------------------------------------------------- parts (M17)

def _slots(world):
    from civsim.world.parts import slots
    return slots(world)


def validate_shape(world, person, params):
    from civsim.world.parts import shape_error
    return shape_error(world, person, params)


def apply_shape(world, person, params):
    from civsim.world import parts
    parts.apply_shape(world, person, params)


def validate_place(world, person, params):
    from civsim.world.parts import place_error
    return place_error(world, person, params)


def apply_place(world, person, params):
    from civsim.world import parts
    parts.apply_place(world, person, params)


def validate_take(world, person, params):
    from civsim.world.parts import take_error
    return take_error(world, person, params)


def apply_take(world, person, params):
    from civsim.world import parts
    parts.apply_take(world, person, params)


# ---------------------------------------------------------------- fire

def _burning_target(world, person, bid):
    near = [b for _, b in sorted(world.buildings.items())
            if b.burning and world.distance(person.pos, b.pos) <= 1]
    near += [p for _, p in sorted(world.placed.items()) if p.burning and world.distance(person.pos, p.pos) <= 1]
    if bid is not None:
        near = [b for b in near if b.id == bid]
    return near[0] if near else None


def validate_douse(world, person, params):
    if world.spec.get("fire") is None:
        return "there is no fire in this world"
    bid = params.get("building")
    if bid is not None and not isinstance(bid, str):
        return "building must be a building id"
    if _burning_target(world, person, bid) is None:
        return "nothing is burning next to you" if bid is None else f"{bid} is not burning next to you"
    return None


def apply_douse(world, person, params):
    from civsim.world import elements
    b = _burning_target(world, person, params.get("building"))
    piece = not isinstance(b, Building)
    if world.rng.random() < elements.fire_rules(world)["douse"]:
        (elements.extinguish_piece if piece else elements.extinguish)(world, b, by=person.id)
    else:
        world.emit("douse_failed", person.id, {"building_id": b.id, "type": b.shape if piece else b.type,
                                               "pos": list(b.pos)})


# ---------------------------------------------------------------- trade

def validate_offer_trade(world, person, params):
    target = world.people.get(params.get("to")) if isinstance(params.get("to"), str) else None
    reach = world.trade_range(person, target) if target else OFFER_RANGE
    other, err = _other_person(world, person, params.get("to"), reach)
    if err:
        return err
    give, want = _qty_dict(params.get("give")), _qty_dict(params.get("want"))
    if give is None or want is None:
        return "give and want must each be {item: positive count} with 1-3 entries"
    if not person.has_all(give):
        return f"you don't have {give}"
    open_offers = sum(1 for o in world.pending_offers() if o.from_id == person.id)
    if open_offers >= MAX_OPEN_OFFERS:
        return f"you already have {MAX_OPEN_OFFERS} open offers"
    return None


def apply_offer_trade(world, person, params):
    offer = TradeOffer(id=world.next_id("o"), from_id=person.id, to_id=params["to"],
                       give=_qty_dict(params["give"]), want=_qty_dict(params["want"]),
                       created_turn=world.turn, expires_turn=world.turn + OFFER_LIFETIME)
    world.add_offer(offer)
    world.emit("offer_made", person.id, offer.to_dict(), [offer.to_id])


def validate_respond_trade(world, person, params):
    oid, accept = params.get("offer_id"), params.get("accept")
    offer = world.offers.get(oid) if isinstance(oid, str) else None
    if offer is None or offer.to_id != person.id:
        return f"no offer '{oid}' addressed to you"
    if offer.status != "pending":
        return f"offer {oid} is already {offer.status}"
    if not isinstance(accept, bool):
        return "accept must be true or false"
    if not accept:
        return None
    giver = world.people[offer.from_id]
    if not giver.alive:
        return f"{giver.name} is gone"
    if not giver.has_all(offer.give):
        return f"{giver.name} no longer has {offer.give}"
    if not person.has_all(offer.want):
        return f"you don't have {offer.want}"
    give_n, want_n = sum(offer.give.values()), sum(offer.want.values())
    if giver.total_items() - give_n + want_n > giver.capacity:
        return f"{giver.name} has no room"
    if person.total_items() - want_n + give_n > person.capacity:
        return "you have no room"
    return None


def apply_respond_trade(world, person, params):
    offer = world.offers[params["offer_id"]]
    if params["accept"]:
        giver = world.people[offer.from_id]
        giver.remove_all(offer.give)
        person.remove_all(offer.want)
        for k, v in offer.give.items():
            person.add(k, v)
        for k, v in offer.want.items():
            giver.add(k, v)
        offer.status = "accepted"
        world.emit("trade_completed", person.id, offer.to_dict(), [giver.id])
    else:
        offer.status = "declined"
        world.emit("trade_declined", person.id, offer.to_dict(), [offer.from_id])


# ---------------------------------------------------------------- talk

# P6: what a talk can argue for (the same names as civsim.mind.beliefs.VALUES; tested to match)
VALUE_NAMES = ("survival", "kin", "fairness", "generosity", "knowledge", "freedom", "tradition", "comfort")


def validate_talk(world, person, params):
    _, err = _other_person(world, person, params.get("to"), TALK_RANGE)
    if err and world.spec.get("arcana") and params.get("to") in world.people:   # A1: gold, far-speaking
        from civsim.world import arcana
        other = world.people[params["to"]]
        if other.alive and other.id != person.id and arcana.far_speaker(world, person, other):
            err = None
    if err:
        return err
    if params.get("value") is not None and params["value"] not in VALUE_NAMES:
        return "value must be one of: " + ", ".join(VALUE_NAMES)
    for key in ("topic", "message", "promise", "belief"):
        v = params.get(key)
        if v is not None and (not isinstance(v, str) or len(v) > MAX_MESSAGE_LEN):
            return f"{key} must be a string of at most {MAX_MESSAGE_LEN} characters"
    if params.get("request") is not None and _qty_dict(params["request"]) is None:
        return "request must be {item: positive count} with 1-3 entries"
    if params.get("tone") is not None and params["tone"] not in TONES:
        return f"tone must be one of {', '.join(TONES)}"
    if params.get("end") is not None and not isinstance(params["end"], bool):
        return "end must be true or false"
    share = params.get("share")
    if share is not None:
        # Information about the world: "there is <resource> at <pos>". The world relays it; it may be stale.
        if not isinstance(share, dict) or not isinstance(share.get("resource"), str) \
                or share["resource"] not in world.resource_types:
            return "share must be {resource: known resource, pos: [x, y]}"
        pos = share.get("pos")
        if (not isinstance(pos, (list, tuple)) or len(pos) != 2
                or not all(isinstance(c, int) and not isinstance(c, bool) for c in pos)
                or not world.in_bounds(tuple(pos))):
            return "share pos must be [x, y] inside the world"
    return None


def apply_talk(world, person, params):
    listener = world.people[params["to"]]
    topic = params.get("topic")
    taught = None
    if world.spec.get("designs") and isinstance(topic, str) and topic.startswith("d:"):   # K1: teaching a design
        from civsim.world import designs
        taught = designs.teach(world, person, listener, topic)
    elif topic in world.recipes and topic in person.known_recipes and topic not in listener.known_recipes:
        from civsim.world import tech
        if tech.teachable(world, listener, topic):    # T1: an idea only to someone who knows what it builds on
            listener.known_recipes.add(topic)
            taught = topic
    share = params.get("share")
    shared = {"resource": share["resource"], "pos": list(share["pos"])} if share else None
    request = _qty_dict(params.get("request")) if params.get("request") is not None else None
    world.emit("talked", person.id, {"to": listener.id, "topic": topic, "message": params.get("message"),
                                     "taught": taught, "shared": shared, "request": request,
                                     "promise": params.get("promise") or None,
                                     **{k: params[k] for k in ("tone", "belief", "end", "value") if params.get(k)}},
               [listener.id])
    if world.spec.get("landmarks"):                       # T6: telling of named places
        from civsim.world import landmarks
        told = landmarks.tell(world, person, listener)
        if told:
            world.emit("told_places", person.id, {"to": listener.id, "places": told}, [listener.id])
    if taught and taught.startswith("d:"):
        world.emit("learned_design", listener.id, {"design": taught, "from": person.id}, [person.id])
    elif taught:
        world.emit("learned_recipe", listener.id, {"recipe": taught, "from": person.id}, [person.id])


# ---------------------------------------------------------------- hunt

def validate_hunt(world, person, params):
    if not world.spec.get("animals"):
        return "there are no animals in this world"
    from civsim.world import animals
    return animals.hunt_error(world, person, params.get("animal"))


def apply_hunt(world, person, params):
    from civsim.world import animals
    animals.apply_hunt(world, person, params["animal"])


# ---------------------------------------------------------------- cast (magic)

def validate_cast(world, person, params):
    if not world.spec.get("magic"):
        return "there is no magic in this world"
    err = _recipe_error(world, person, params.get("spell"), "spell")
    if err:
        return err
    eff = world.recipes[params["spell"]].effects
    if "heal" in eff and params.get("target") not in (None, person.id):
        _, err = _other_person(world, person, params.get("target"), TALK_RANGE)
        if err:
            return err
    return None


def apply_cast(world, person, params):
    """Spells use up their materials every time and only do what the world already knows how to do:
    heal, make food grow, keep predators away, or show distant land."""
    spell = world.recipes[params["spell"]]
    used = world.full_cost(person, spell)
    person.remove_all(used)
    if world.spec.get("works"):                            # B1: by a shrine, spells use nothing up
        from civsim.world import works
        if works.shrine_refund(world, person, used):
            used = {}
    eff, data = spell.effects, {"spell": spell.name, "used": used}
    radius = eff.get("radius", 1)
    if "heal" in eff:
        target = world.people[params.get("target") or person.id]
        target.health = min(world.body.max_health, target.health + eff["heal"])
        data.update(target=target.id, health=target.health)
    if "growth" in eff:
        grown = 0
        for t in world.tiles_within(person.pos, radius):
            for res, n in eff["growth"].items():
                if t.max_resources.get(res, 0) > 0 or world.walkable(t.pos) and world.terrain_by_name[t.terrain].buildable:
                    cap = max(t.max_resources.get(res, 0), n) * 2
                    add = max(0, min(n, cap - t.resources.get(res, 0)))
                    t.resources[res] = t.resources.get(res, 0) + add
                    t.max_resources.setdefault(res, n)
                    grown += add
        data["grown"] = grown
    if "calm" in eff and world.spec.get("animals"):
        from civsim.world.animals import living, rules
        calmed = [a for a in living(world) if rules(world, a.species)["diet"] == "predator"
                  and world.distance(a.pos, person.pos) <= radius]
        for a in calmed:
            a.calm_until = world.turn + eff["calm"]
        data["calmed"] = len(calmed)
    if "sight" in eff:
        tiles = world.tiles_within(person.pos, eff["sight"])
        world.visions.setdefault(person.id, []).extend(
            {**t.to_dict(), "walkable": world.terrain_by_name[t.terrain].walkable,
             "buildable": world.terrain_by_name[t.terrain].buildable} for t in tiles)
        data["seen"] = len(tiles)
    world.emit("spell_cast", person.id, data, [p for p in world.living_ids() if p != person.id
                                               and world.distance(world.people[p].pos, person.pos) <= 2])


# ---------------------------------------------------------------- invent

MAX_INVENT_UNITS = 6


def validate_invent(world, person, params):
    mats = params.get("materials")
    if not isinstance(mats, dict) or not 0 < len(mats) <= 4:
        return "materials must be {item: count} with 1-4 kinds"
    for k, v in mats.items():
        if not isinstance(k, str) or isinstance(v, bool) or not isinstance(v, int) or v <= 0:
            return "materials must be {item: positive count}"
    if sum(mats.values()) > MAX_INVENT_UNITS:
        return f"you can combine at most {MAX_INVENT_UNITS} things at once"
    if not person.has_all(mats):
        return f"you don't have {mats}"
    name = params.get("name")
    if name is not None and (not isinstance(name, str) or len(name) > 40):
        return "name must be a short text"
    return None


def apply_invent(world, person, params):
    """Combine materials. If their qualities cover a hidden recipe, the inventor learns it and makes
    the first one from these very materials; otherwise nothing is used up and, if it came close,
    they get a hint about what was missing."""
    mats = dict(params["materials"])
    props: dict[str, int] = {}
    for k, v in mats.items():
        for p in world.properties_of(k):
            props[p] = props.get(p, 0) + v
    best, best_score = None, 0.0
    for name in sorted(world.recipes):
        r = world.recipes[name]
        if not r.inventable or name in person.known_recipes:
            continue
        if any(dep not in person.known_recipes for dep in r.requires_known):
            continue
        need = sum(r.needs.values()) + sum(r.cost.values())
        have = sum(min(props.get(p, 0), n) for p, n in r.needs.items()) + sum(min(mats.get(k, 0), n) for k, n in r.cost.items())
        score = have / max(1, need)
        if score > best_score or (score == best_score and best is not None and need > sum(world.recipes[best].needs.values())):
            best, best_score = name, score
    if best is not None and best_score >= 1.0 and world.resolve_needs(mats, world.recipes[best].needs,
                                                                         reserved=world.recipes[best].cost) is not None:
        r = world.recipes[best]
        person.known_recipes.add(best)
        given = (params.get("name") or "").strip() or None
        world.inventions.setdefault(best, {"by": person.id, "turn": world.turn, "called": given})
        data = {"recipe": best, "called": given, "materials": mats}
        if r.kind == "item":
            used = dict(r.cost)
            for k, v in (world.resolve_needs(mats, r.needs, reserved=r.cost) or {}).items():
                used[k] = used.get(k, 0) + v
            person.remove_all(used)
            person.add(best, 1)
            data["made"] = True
        world.emit("invented", person.id, data, [p for p in world.living_ids() if p != person.id
                                                 and world.distance(world.people[p].pos, person.pos) <= 2])
        return
    hint = None
    if best is not None and best_score >= 0.5:
        r = world.recipes[best]
        missing = [p for p, n in sorted(r.needs.items()) if props.get(p, 0) < n]
        missing += [k for k, n in sorted(r.cost.items()) if mats.get(k, 0) < n]
        hint = missing[:2]
    world.emit("invention_failed", person.id, {"materials": mats, "hint": hint})


def validate_design(world, person, params):
    from civsim.world import designs                      # K1
    return designs.validate_design(world, person, params)


def apply_design(world, person, params):
    from civsim.world import designs
    designs.apply_design(world, person, params)


def validate_found(world, person, params):
    from civsim.world import monuments                    # K4
    return monuments.validate_found(world, person, params)


def apply_found(world, person, params):
    from civsim.world import monuments
    monuments.apply_found(world, person, params)


def validate_contribute(world, person, params):
    from civsim.world import monuments
    return monuments.validate_contribute(world, person, params)


def apply_contribute(world, person, params):
    from civsim.world import monuments
    monuments.apply_contribute(world, person, params)


def validate_attune(world, person, params):
    from civsim.world import arcana                       # A1-A5
    return arcana.validate_attune(world, person, params)


def apply_attune(world, person, params):
    from civsim.world import arcana
    arcana.apply_attune(world, person, params)


def validate_burn(world, person, params):
    from civsim.world import arcana
    return arcana.validate_burn(world, person, params)


def apply_burn(world, person, params):
    from civsim.world import arcana
    arcana.apply_burn(world, person, params)


def validate_ritual(world, person, params):
    from civsim.world import arcana
    return arcana.validate_ritual(world, person, params)


def apply_ritual(world, person, params):
    from civsim.world import arcana
    arcana.apply_ritual(world, person, params)


def validate_enchant(world, person, params):
    from civsim.world import arcana
    return arcana.validate_enchant(world, person, params)


def apply_enchant(world, person, params):
    from civsim.world import arcana
    arcana.apply_enchant(world, person, params)


def validate_propose_custom(world, person, params):
    from civsim.world import society                      # L5: customs
    return society.validate_propose(world, person, params)


def apply_propose_custom(world, person, params):
    from civsim.world import society
    society.apply_propose(world, person, params)


def validate_support_custom(world, person, params):
    from civsim.world import society
    return society.validate_support(world, person, params)


def apply_support_custom(world, person, params):
    from civsim.world import society
    society.apply_support(world, person, params)


def validate_write(world, person, params):
    from civsim.world import writing                      # writing and libraries
    return writing.validate_write(world, person, params)


def apply_write(world, person, params):
    from civsim.world import writing
    writing.apply_write(world, person, params)


def validate_read(world, person, params):
    from civsim.world import writing
    return writing.validate_read(world, person, params)


def apply_read(world, person, params):
    from civsim.world import writing
    writing.apply_read(world, person, params)


def validate_shelve(world, person, params):
    from civsim.world import writing
    return writing.validate_shelve(world, person, params)


def apply_shelve(world, person, params):
    from civsim.world import writing
    writing.apply_shelve(world, person, params)


def validate_shape_land(world, person, params):
    from civsim.world import landwork                     # K5
    return landwork.validate(world, person, params)


def apply_shape_land(world, person, params):
    from civsim.world import landwork
    landwork.apply(world, person, params)


def validate_art(world, person, params):
    from civsim.world import art                          # K3
    return art.validate_art(world, person, params)


def apply_art(world, person, params):
    from civsim.world import art
    art.apply_art(world, person, params)


def validate_perform(world, person, params):
    from civsim.world import art
    return art.validate_perform(world, person, params)


def apply_perform(world, person, params):
    from civsim.world import art
    art.apply_perform(world, person, params)


def validate_tinker(world, person, params):
    from civsim.world import designs                      # K2
    return designs.validate_tinker(world, person, params)


def apply_tinker(world, person, params):
    from civsim.world import designs
    designs.apply_tinker(world, person, params)


def validate_make(world, person, params):
    from civsim.world import designs
    return designs.validate_make(world, person, params)


def apply_make(world, person, params):
    from civsim.world import designs
    designs.apply_make(world, person, params)


def validate_descend(world, person, params):
    from civsim.world import caves                        # T7
    return caves.validate_descend(world, person, params)


def apply_descend(world, person, params):
    from civsim.world import caves
    caves.apply_descend(world, person, params)


def validate_ascend(world, person, params):
    from civsim.world import caves
    return caves.validate_ascend(world, person, params)


def apply_ascend(world, person, params):
    from civsim.world import caves
    caves.apply_ascend(world, person, params)


def validate_paint(world, person, params):
    from civsim.world import caves
    return caves.validate_paint(world, person, params)


def apply_paint(world, person, params):
    from civsim.world import caves
    caves.apply_paint(world, person, params)


def validate_claim(world, person, params):
    from civsim.world import strongholds                 # strongholds of an older age
    return strongholds.validate_claim(world, person, params)


def apply_claim(world, person, params):
    from civsim.world import strongholds
    strongholds.apply_claim(world, person, params)


def validate_delve(world, person, params):
    from civsim.world import strongholds
    return strongholds.validate_delve(world, person, params)


def apply_delve(world, person, params):
    from civsim.world import strongholds
    strongholds.apply_delve(world, person, params)


def validate_name_place(world, person, params):
    from civsim.world import landmarks                    # T6
    return landmarks.validate_name(world, person, params)


def apply_name_place(world, person, params):
    from civsim.world import landmarks
    landmarks.apply_name(world, person, params)


# ---------------------------------------------------------------- drop

def validate_drop(world, person, params):
    items = _qty_dict(params.get("items"))
    if items is None:
        return "items must be {item: positive count} with 1-3 entries"
    if not person.has_all(items):
        return f"you don't have {items}"
    terrain = world.tiles[person.pos].terrain
    if not world.walkable(person.pos):
        for name, it in world.items.items():
            if terrain in it.travel and name in items and person.count(name) - items[name] <= 0 \
                    and sum(person.count(n) for n, i in world.items.items() if terrain in i.travel and n != name) == 0:
                return f"you would sink: you're on {terrain}"
    return None


def apply_drop(world, person, params):
    items = _qty_dict(params["items"])
    tile = world.tiles[person.pos]
    person.remove_all(items)
    for k, v in items.items():
        if k in world.resource_types:                 # raw materials stay on the ground for anyone to pick up
            tile.resources[k] = tile.resources.get(k, 0) + v
    world.emit("dropped", person.id, {"items": items, "pos": list(person.pos)})


# ---------------------------------------------------------------- give

def validate_give(world, person, params):
    other, err = _other_person(world, person, params.get("to"), TALK_RANGE)
    if err:
        return err
    items = _qty_dict(params.get("items"))
    if items is None:
        return "items must be {item: positive count} with 1-3 entries"
    if not person.has_all(items):
        return f"you don't have {items}"
    if other.total_items() + sum(items.values()) > other.capacity:
        return f"{other.name} has no room"
    return None


def apply_give(world, person, params):
    other, items = world.people[params["to"]], _qty_dict(params["items"])
    person.remove_all(items)
    for k, v in items.items():
        other.add(k, v)
    world.emit("gave", person.id, {"to": other.id, "items": items}, [other.id])


# ---------------------------------------------------------------- family

def validate_start_family(world, person, params):
    from civsim.world import lifecycle
    if world.life is None:
        return "families are not part of this world"
    other, err = _other_person(world, person, params.get("with"), 1)
    if err:
        return err
    return lifecycle.family_error(world, person, other)


def apply_start_family(world, person, params):
    from civsim.world import lifecycle
    lifecycle.start_family(world, person, world.people[params["with"]])


# ---------------------------------------------------------------- rest / wait

def _always_ok(world, person, params):
    return None


def _activities():
    from civsim.world import activities
    return activities


def apply_rest(world, person, params):
    before = person.energy
    huts = world.buildings_near(person.pos, "rest_bonus")
    from civsim.world.elements import insulation
    bonus = max((round(world.recipes[b.type].effects["rest_bonus"] * insulation(world, b))
                 + (1 if getattr(b, "quality", "plain") in ("fine", "masterwork") else 0) for b in huts), default=0)
    room = None
    if world.placed:                                # rooms (M30): comfort is the rest bonus
        from civsim.world import rooms
        room = rooms.room_at(world, person.pos)
        if room is not None:
            bonus = max(bonus, room.comfort)
    gain = max(1, round(REST_GAIN * person.genome.get("metabolism", 1.0)))
    if world.spec.get("clock"):                     # C4: rest is a break, per hour of it
        from civsim.world import body_clock
        rate = body_clock.rates(world)["rest_per_hour"]
        body_clock.restore(world, person, rate * person.genome.get("metabolism", 1.0) * (1 + 0.15 * bonus))
    else:
        person.energy = min(MAX_ENERGY, person.energy + gain + bonus)
    if world.spec.get("works"):                            # B1: a well's clean water
        from civsim.world import works
        heal = works.rest_heal(world, person.pos)
        if heal and person.health < world.body.max_health:
            person.health = min(world.body.max_health, person.health + heal)
    data = {"energy_before": before, "energy_after": person.energy, "sheltered": bool(huts) or room is not None}
    if room is not None:
        data["room"] = {"comfort": room.comfort, "warmth": room.warmth, "smoky": room.smoky}
    world.emit("rested", person.id, data)
    if room is not None and room.smoky and world.rng.random() < 0.25:
        person.health = max(0, person.health - 1)
        world.emit("smoky", person.id, {"pos": list(person.pos), "health": person.health})
        if person.health <= 0:
            world.kill(person.id, "smoke")


def apply_wait(world, person, params):
    pass


def validate_study(world, person, params):          # T2: technology (world/tech.py)
    from civsim.world import tech
    return tech.validate_study(world, person, params)


def apply_study(world, person, params):
    from civsim.world import tech
    tech.apply_study(world, person, params)


# ---------------------------------------------------------------- catalog

_SPECS = [
    ActionSpec("move", {"dir": "a direction from world.directions"}, "Step one tile.", 1, validate_move, apply_move),
    ActionSpec("travel", {"to": "[x, y]: a tile to walk to"},
               "Walk to a tile, a step a turn, around what's in the way, until you arrive (worlds with a clock).", 1,
               lambda w, p, a: _activities().validate_travel(w, p, a),
               lambda w, p, a: _activities().apply_travel(w, p, a)),
    ActionSpec("gather", {"resource": "resource name"},
               "Gather from your tile (or an adjacent tile for fish). Tools increase yield.", 1,
               validate_gather, batch_apply=batch_gather),
    ActionSpec("study", {"idea": "an idea whose groundwork you know"},
               "Think, practise and ask about an idea: insight toward it, more at a place of learning or with a "
               "teacher near. Enough insight and you understand it.", 1, validate_study, apply_study),
    ActionSpec("equip", {"item": "something you carry (empty: put down what's in that hand)", "hand": "main or off"},
               "Hold something ready: a weapon in your main hand hunts better; a shield in your off hand guards.", 0,
               validate_equip, apply_equip),
    ActionSpec("quest", {"text": "the party's quest, in your words", "done": "optional: true to close it",
                         "outcome": "optional, with done: what came of it"},
               "Heroes only: set your party's quest, or close it with what came of it.", 0, validate_quest, apply_quest),
    ActionSpec("hunt", {"animal": "id of an animal next to you"},
               "Hunt an animal next to you: meat and hide if you bring it down. Some fight back.", 2,
               validate_hunt, apply_hunt),
    ActionSpec("eat", {"item": "food in your inventory"}, "Eat one unit of food to restore satiety.", 0,
               validate_eat, apply_eat),
    ActionSpec("craft", {"item": "known item recipe"}, "Make an item from materials.", 1,
               validate_craft, apply_craft),
    ActionSpec("build", {"type": "known building recipe",
                         "material": "optional: what to build it from, if the recipe offers a choice"},
               "Build on your (grass) tile.", 2, validate_build, apply_build),
    ActionSpec("shape", {"shape": "a shape (log, block, panel, ...)", "material": "what to make it from"},
               "Work carried material into a part, e.g. 2 wood into a wood log.", 1, validate_shape, apply_shape),
    ActionSpec("take", {"slot": "ground, top or edge_<dir> (build-grid worlds: floor, wall_<dir>, centre or roof)",
                        "level": "build-grid worlds: 0-3", "where": "optional: 'here' or a direction"},
               "Take a placed part back into your hands.", 1, validate_take, apply_take),
    ActionSpec("place", {"part": "a carried part, e.g. stone_block or wood_wall",
                         "slot": "ground, top or edge_<dir> (build-grid worlds: floor, wall_<dir>, centre or roof)",
                         "level": "build-grid worlds: the storey, 0-3", "where": "optional: 'here' or a direction to the next tile"},
               "Put a part in a slot on your tile or the next one. A top rests on edges.", 1,
               validate_place, apply_place),
    ActionSpec("douse", {"building": "optional: id of a burning building next to you"},
               "Try to put out a fire in a building on or next to your tile.", 1, validate_douse, apply_douse),
    ActionSpec("respond_trade", {"offer_id": "id of an offer to you", "accept": "true or false"},
               "Accept or decline a trade offer.", 0, validate_respond_trade, apply_respond_trade),
    ActionSpec("offer_trade", {"to": "person id within 2 tiles", "give": "{item: count}", "want": "{item: count}"},
               "Propose a trade. They have 3 turns to respond.", 0, validate_offer_trade, apply_offer_trade),
    ActionSpec("cast", {"spell": "a spell you know", "target": "optional: someone next to you (for healing)"},
               "Work a spell you know. It uses up its materials every time.", 3, validate_cast, apply_cast),
    ActionSpec("invent", {"materials": "{item: count}, 1-4 kinds, at most 6 things", "name": "optional: what you'd call it"},
               "Try combining materials into something new. If their qualities suit a purpose, you work out how to make it.",
               2, validate_invent, apply_invent),
    ActionSpec("claim", {"stronghold": "optional: the id of the stronghold you stand at"},
               "Standing at an old castle, keep, watchtower or dungeon, take it for your people.", 0,
               validate_claim, apply_claim),
    ActionSpec("delve", {"stronghold": "optional: the id of the dungeon you stand at"},
               "Go down a dungeon's stair and search its next room: goods, old carvings, and at the bottom a hoard.", 2,
               validate_delve, apply_delve),
    ActionSpec("name_place", {"landmark": "a landmark id you have seen", "name": "a name, up to 30 characters"},
               "Give a remarkable place you've seen a name (your band's name for it, if it has none yet).", 0,
               validate_name_place, apply_name_place),
    ActionSpec("design", {"materials": "{item: count}, 1-4 kinds, up to 8", "form": "blade, point, vessel, ...",
                          "name": "what you call it", "description": "optional: what it's for",
                          "traits": "optional {trait: strength}: what you think it does", "why": "optional reasons",
                          "base": "optional design id you're improving"},
               "Make something new from what you carry. The world decides what it can really do.", 1,
               validate_design, apply_design),
    ActionSpec("make", {"design": "a design id you know"}, "Make another of a design you know.", 1,
               validate_make, apply_make),
    ActionSpec("found", {"blueprint": "statue, stone_circle, tower, great_hall, town_wall, castle",
                         "dedication": "optional: who or what it's for", "inscription": "optional: words on it",
                         "material": "a statue's material"},
               "Found a monument here for your band to build together.", 1, validate_found, apply_found),
    ActionSpec("contribute", {"site": "a site id within 2 tiles", "items": "optional {item: count} it still needs"},
               "Work on your band's monument, bringing what it needs.", 1, validate_contribute, apply_contribute),
    ActionSpec("shape_land", {"work": "dig, pond, clear, plant, dam or pave", "dir": "which neighbouring tile (pave: your own)"},
               "Change the land: dig a channel or pond, clear forest, plant a grove, dam a river, pave a road.", 0,
               validate_shape_land, apply_shape_land),
    ActionSpec("art", {"kind": "carving, figure, painting, jewellery, song or story", "title": "its title",
                       "about": "what it is about", "belief": "optional: what it says is true",
                       "motif": "optional motif you know", "materials": "{item: count} (not for songs or stories)"},
               "Make a work of art: placed works stay here, jewellery is carried, songs and stories are performed.", 1,
               validate_art, apply_art),
    ActionSpec("perform", {"work": "a song or story you know"}, "Perform a song or story for everyone nearby.", 1,
               validate_perform, apply_perform),
    ActionSpec("tinker", {"materials": "{item: count}", "want": "optional trait you're after",
                          "form": "optional form", "name": "optional name"},
               "Try materials toward something. If it can't work, nothing is lost and you learn what's missing.", 1,
               validate_tinker, apply_tinker),
    ActionSpec("descend", {}, "At a cave mouth: go underground.", 1, validate_descend, apply_descend),
    ActionSpec("ascend", {}, "Underground, at a cave mouth: come back up.", 1, validate_ascend, apply_ascend),
    ActionSpec("paint", {"message": "what you paint, up to 80 characters"},
               "Underground, with ochre: paint a mark on the cave wall that stays for others to see.", 1,
               validate_paint, apply_paint),
    ActionSpec("attune", {"lode": "tin, copper, iron, silver, gold, moonstone or ember"},
               "Take a lode you carry into your reserve (needs the talent for it).", 1, validate_attune, apply_attune),
    ActionSpec("burn", {"lode": "a lode you have a talent for", "on": "true to start, false to stop"},
               "Start or stop burning a lode: its power works while your reserve lasts.", 0, validate_burn, apply_burn),
    ActionSpec("ritual", {"kind": "ward or bless"},
               "At a place of power, with a talent: begin or join a ritual; it happens when three take part.", 1,
               validate_ritual, apply_ritual),
    ActionSpec("enchant", {"item": "a design item you carry (d:...)", "lode": "a lode you have mastered",
                           "name": "optional: what it will be called"},
               "At a place of power, a master binds a lode into something made: an heirloom.", 2,
               validate_enchant, apply_enchant),
    ActionSpec("write", {"title": "a title", "text": "what you write, up to 400 characters",
                         "kind": "journal, history, poem or manual", "teaches": "optional (manual): a recipe you know"},
               "Write on 2 reeds (or fiber) with an ink (berries, ochre or charcoal): a book you carry.", 1,
               validate_write, apply_write),
    ActionSpec("read", {"book": "a book you carry or one in a library next to you (b:...)"},
               "Read a book. A manual teaches you its recipe.", 1, validate_read, apply_read),
    ActionSpec("shelve", {"book": "a book you carry"}, "At a library: put a book on its shelves for everyone.", 0,
               validate_shelve, apply_shelve),
    ActionSpec("propose_custom", {"text": "the custom, in your words (up to 120 characters)",
                                  "limit": "optional (worlds with commons): {resource, per_day}, what each may take a day"},
               "Put a custom to your people; it becomes theirs once enough of them support it.", 0,
               validate_propose_custom, apply_propose_custom),
    ActionSpec("support_custom", {"custom": "a custom waiting for support (c:...)"},
               "Back a custom someone put to your people.", 0, validate_support_custom, apply_support_custom),
    ActionSpec("drop", {"items": "{item: count}"}, "Put things down. Raw materials stay on the ground.", 0,
               validate_drop, apply_drop),
    ActionSpec("give", {"to": "person id within 1 tile", "items": "{item: count}"},
               "Give someone next to you some of what you carry, asking nothing back.", 0, validate_give, apply_give),
    ActionSpec("talk", {"to": "person id within 1 tile", "topic": "optional; a recipe name teaches it",
                        "message": "optional short text",
                        "share": "optional {resource, pos}: tell them where a resource is",
                        "request": "optional {item: count}: ask them for something",
                        "promise": "optional short text: something you promise them",
                        "tone": "optional: how it's said (" + ", ".join(TONES) + ")",
                        "belief": "optional short text: something you believe and want them to hear",
                        "end": "optional true: this line ends the conversation"},
               "Talk to someone next to you. Naming a recipe you know teaches it.", 0, validate_talk, apply_talk),
    ActionSpec("start_family", {"with": "an adult next to you"},
               "Ask someone to start a family, or agree if they asked you. Needs a hut nearby and both well fed.",
               2, validate_start_family, apply_start_family),
    ActionSpec("lesson", {"topic": "an idea you know, or a skill you're a journeyman at"},
               "Teach for a while: those within 2 tiles studying that idea, or practising that skill, learn faster "
               "(worlds with real days).", 1,
               lambda w, p, a: __import__("civsim.world.lessons", fromlist=["x"]).validate_lesson(w, p, a),
               lambda w, p, a: __import__("civsim.world.lessons", fromlist=["x"]).apply_lesson(w, p, a)),
    ActionSpec("apprentice", {"master": "someone within 3 tiles who is a journeyman at their trade"},
               "Ask to be someone's apprentice: you learn their trade twice as fast near them (worlds with real days).", 0,
               lambda w, p, a: __import__("civsim.world.work", fromlist=["x"]).validate_apprentice(w, p, a),
               lambda w, p, a: __import__("civsim.world.work", fromlist=["x"]).apply_apprentice(w, p, a)),
    ActionSpec("order", {"item": "something people make", "count": "1 to 5", "pay": "what you'll give, e.g. {\"berries\": 3}"},
               "Commission something: the pay is set aside for whoever brings it within 3 days (worlds with real days).", 0,
               lambda w, p, a: __import__("civsim.world.work", fromlist=["x"]).validate_order(w, p, a),
               lambda w, p, a: __import__("civsim.world.work", fromlist=["x"]).apply_order(w, p, a)),
    ActionSpec("fill", {"order": "an order id"},
               "Bring what an order asks for to whoever ordered it (within 3 tiles) and take the pay.", 0,
               lambda w, p, a: __import__("civsim.world.work", fromlist=["x"]).validate_fill(w, p, a),
               lambda w, p, a: __import__("civsim.world.work", fromlist=["x"]).apply_fill(w, p, a)),
    ActionSpec("found_village", {"name": "optional: what to call it"},
               "When your home is crowded: found a new village of your people here (on a site you were told of, or "
               "good ground far enough from home); it becomes your home (worlds with villages).", 1,
               lambda w, p, a: __import__("civsim.world.villages", fromlist=["x"]).validate_found(w, p, a),
               lambda w, p, a: __import__("civsim.world.villages", fromlist=["x"]).apply_found(w, p, a)),
    ActionSpec("move_to", {"village": "a village of your people, or \"home\" for your people's first home"},
               "Make a village of your people your home (go there first) (worlds with villages).", 0,
               lambda w, p, a: __import__("civsim.world.villages", fromlist=["x"]).validate_move(w, p, a),
               lambda w, p, a: __import__("civsim.world.villages", fromlist=["x"]).apply_move(w, p, a)),
    ActionSpec("post", {"text": "your notice, up to 160 characters", "replies_to": "optional: the notice it answers"},
               "Put up a notice on the board where you are (a settlement): anyone who comes by reads it (one a day).", 0,
               lambda w, p, a: __import__("civsim.world.news", fromlist=["x"]).validate_post(w, p, a),
               lambda w, p, a: __import__("civsim.world.news", fromlist=["x"]).apply_post(w, p, a)),
    ActionSpec("market", {"sell": "optional: {item: n}", "buy": "optional: {item: n}"},
               "On market day at a market: sell to the market for tallies, or buy with them; prices move with "
               "what is bought and sold (worlds with market prices).", 0,
               lambda w, p, a: __import__("civsim.world.market", fromlist=["x"]).validate(w, p, a),
               lambda w, p, a: __import__("civsim.world.market", fromlist=["x"]).apply(w, p, a)),
    ActionSpec("project", {"name": "a blueprint (cart, longboat, bell...)", "with": "optional: whose project to help with"},
               "Start or work on a project that takes days and stages (a cart, a longboat, a bell); each stage puts "
               "its materials in, then needs hours of work. Help someone else's within 2 tiles with `with` "
               "(worlds with real days).", 1,
               lambda w, p, a: __import__("civsim.world.projects", fromlist=["x"]).validate(w, p, a),
               lambda w, p, a: __import__("civsim.world.projects", fromlist=["x"]).apply(w, p, a)),
    ActionSpec("forage", {"resource": "resource name", "hours": "how long"},
               "Forage the land around (within 2 tiles) for a while, without walking tile to tile (worlds with real "
               "days).", 1,
               lambda w, p, a: __import__("civsim.world.forage", fromlist=["x"]).validate(w, p, a),
               lambda w, p, a: __import__("civsim.world.forage", fromlist=["x"]).apply(w, p, a)),
    ActionSpec("watch", {"hours": "how long to stay up"},
               "Keep watch over the camp (worlds with real days): animals that come near the people within 3 tiles "
               "are driven off.", 0,
               lambda w, p, a: __import__("civsim.world.animals", fromlist=["x"]).validate_watch(w, p, a),
               lambda w, p, a: None),
    ActionSpec("set_routine", {"wake": "hour to wake, 4-9", "work": "hours to work a day, 4-11"},
               "Keep a routine of your own choosing: when you wake and how long you work (worlds with real days).", 0,
               lambda w, p, a: __import__("civsim.world.routine", fromlist=["x"]).validate_set(w, p, a),
               lambda w, p, a: __import__("civsim.world.routine", fromlist=["x"]).apply_set(w, p, a)),
    ActionSpec("tend", {}, "Work a field you're on or next to (weeding, watering): it grows grain at dawn, more the "
               "more hours it was tended (worlds with real days).", 1,
               lambda w, p, a: __import__("civsim.world.food", fromlist=["x"]).validate_tend(w, p, a),
               lambda w, p, a: __import__("civsim.world.food", fromlist=["x"]).apply_tend(w, p, a)),
    ActionSpec("rest", {}, f"Recover {REST_GAIN} energy.", 0, _always_ok, apply_rest),
    ActionSpec("sleep", {"until": "optional hour of the day to wake (default: morning)"},
               "Sleep until morning (or the hour given): energy back, more in a hut or a warm room (worlds with a clock).",
               0, lambda w, p, a: _activities().validate_sleep(w, p, a),
               lambda w, p, a: _activities().apply_sleep(w, p, a)),
    ActionSpec("wait", {}, "Do nothing.", 0, _always_ok, apply_wait),
]

# Resolution order: list order above (moves, then gathers, crafts, builds, trade replies, new offers, talk, rest).
ACTIONS: dict[str, ActionSpec] = {s.name: s for s in _SPECS}
PHASE_ORDER: list[str] = [s.name for s in _SPECS]
