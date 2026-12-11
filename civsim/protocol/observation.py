"""Build what one person can perceive. This dict is the ONLY thing a mind receives."""
from __future__ import annotations

from typing import TYPE_CHECKING

from civsim.body.person import MAX_ENERGY
from civsim.protocol.actions import ACTIONS
from civsim.evo import genome as G
from civsim.world import ecology, lifecycle
from civsim.protocol.legal import legal_actions

if TYPE_CHECKING:
    from civsim.world.world import World

VISION_RADIUS = 2
_ACTION_CATALOG = [s.to_catalog() for s in ACTIONS.values()]


from civsim.world import landmarks as _landmarks      # noqa: E402  (T6)
from civsim.world import designs as _designs          # noqa: E402  (K1)
from civsim.world import monuments as _monuments      # noqa: E402  (K4)
from civsim.world import art as _art                  # noqa: E402  (K3)


def build_observation(world: "World", person_id: str, with_options: bool = True) -> dict:
    me = world.people[person_id]
    pending = world.pending_offers()
    radius = G.vision(me.genome) if me.genome else VISION_RADIUS
    from civsim.world import height
    altitude = None
    if height.enabled(world):                          # T4: high ground sees further
        altitude = round(height.metres(world, me.pos))
        radius += height.sight_bonus(world, me.pos)
    if world.spec.get("monuments") and not world.spec.get("works"):    # K4: towers and castles, outside geo worlds
        radius += max([0] + [world.recipes[b.type].effects["sight_bonus"]
                             for b in world.buildings_near(me.pos, "sight_bonus")])
    home = None
    if world.spec.get("works"):                        # B1: a watchtower; B3: where my band's buildings are
        from civsim.world import works
        radius += works.sight_bonus(world, me.pos)
        home = works.home(world, me.id)
    if world.spec.get("arcana"):                       # A1: tin and moonstone
        from civsim.world import arcana
        radius += arcana.sight_bonus(world, me)
    below = me.__dict__.get("depth", 0)               # T7: underground, you see the cave around you, by torchlight
    visible = [] if below else world.tiles_within(me.pos, radius)
    tiles = []
    for t in visible:
        d = t.to_dict()
        d["walkable"] = world.terrain_by_name[t.terrain].walkable
        d["buildable"] = world.terrain_by_name[t.terrain].buildable
        if t.building_id:
            b = world.buildings[t.building_id]
            d["building"] = {"type": b.type, "owner": b.owner_id}
            if b.material and world.materials:
                d["building"]["material"] = b.material
                if b.burning:
                    d["building"]["burning"] = True
        if world.placed:
            from civsim.world.parts import parts_at
            here = parts_at(world, t.pos)
            if here:
                d["parts"] = {slot: f"{p.material} {p.shape}" + (" (burning)" if p.burning else "")
                              for slot, p in here.items()}
        tiles.append(d)
    if below:
        from civsim.world import caves
        tiles = caves.view(world, me)
        radius = caves.sight(me, world)
    elif world.spec.get("caves"):                      # cave mouths, seen from outside
        from civsim.world import caves
        mouths = caves.entrances(world)
        for d in tiles:
            if tuple(d["pos"]) in mouths:
                d["cave_mouth"] = True

    nearby = [
        {"id": p.id, "name": p.name, "pos": list(p.pos), "distance": world.distance(me.pos, p.pos),
         "carrying": dict(sorted(p.inventory.items())), "adult": lifecycle.is_adult(world, p),
         "fertile": lifecycle.fertile(world, p),
         "kin": world.life is not None and lifecycle.close_kin(me, p),
         **({"band": _landmarks.band(world, p.id)} if world.spec.get("peoples") else {}),
         **({"doing": _doing(p)} if p.__dict__.get("activity") else {}),               # C3: what they're busy with
         **({"looks": looks} if (looks := _looks(world, p)) else {}),                  # B8: starving or hurt shows
         **({"trade": _trade(p)} if "skills" in world.spec and p.__dict__.get("skills") else {})}   # W4
        for pid, p in ((q, world.people[q]) for q in world.living_ids())     # (the living, already sorted: the
        if pid != person_id and world.distance(me.pos, p.pos) <= radius     # dead grow without end over a long run)
        and p.__dict__.get("depth", 0) == below
    ]

    animals_nearby = []
    if world.spec.get("animals") and not below:
        from civsim.world.animals import near_grid, rules
        for a in near_grid(world).near(me.pos, radius):
            if not a.alive:
                continue
            d = world.distance(me.pos, a.pos)
            if d <= radius:
                r = rules(world, a.species)
                animals_nearby.append({"id": a.id, "species": a.species, "pos": list(a.pos), "distance": d,
                                       "health": a.health, "danger": r["diet"] == "predator",
                                       "fights_back": r["diet"] == "predator" or r["bold"] > 0})
        animals_nearby.sort(key=lambda x: (x["distance"], x["id"]))

    life = {}
    if world.life:
        life = {"age": lifecycle.age(world, me), "adult": lifecycle.is_adult(world, me),
                "fertile": lifecycle.fertile(world, me), "ready": lifecycle.ready(world, me), "near_hut": lifecycle.near_hut(world, me),
                "elder": lifecycle.age(world, me) > 0.8 * lifecycle.lifespan(world, me),
                "parents": list(me.parents), "proposals": lifecycle.proposals_to(world, person_id)}
    return {
        "turn": world.turn,
        "world": {"width": world.width, "height": world.height, "day_length": world.day_length,
                  "grid": world.grid.name, "directions": list(world.grid.dirs),
                  "season": ecology.season(world)[0], "families": world.life is not None,
                  "day": world.turn // world.day_length,
                  **({"time": __import__("civsim.world.clock", fromlist=["view"]).view(world), "hunger": world.body.hunger}
                     if world.spec.get("clock") else {}),
                  **({"watch": True} if (world.spec.get("day") or {}).get("animal_hours") else {}),   # animals keep hours
                  **({"framing": world.spec["framing"]} if world.spec.get("framing") else {}),         # B8: "game"
                  **({"forage": True} if (world.spec.get("day") or {}).get("forage") else {}),        # forage an area
                  **({"cold_night": _cold_night(world)} if world.spec.get("climate") else {}),
                  **({"weather": {"wind": world.grid.dir_names[world.weather.wind],
                                  "wind_strength": world.weather.strength,
                                  "raining": world.weather.raining}} if world.weather is not None else {})},
        "self": {
            "id": me.id,
            "name": me.name,
            **({"altitude_m": altitude} if altitude is not None else {}),
            **({"underground": True, "light": "torch" if me.count("torch") else "dark"} if below else {}),
            **({"designs": _designs.view(world, me), "art": _art.view(world, me)} if world.spec.get("designs") else {}),
            **({"sites": _monuments.view(world, me), "blueprints": _monuments.catalog(world, me)}
               if world.spec.get("monuments") else {}),
            **({"home": list(home)} if home is not None else {}),
            **({"routine": __import__("civsim.world.routine", fromlist=["view"]).view(world, me)}
               if (world.spec.get("day") or {}).get("routines") else {}),   # C6: what the day is for, now
            **({"skills": __import__("civsim.world.skills", fromlist=["view"]).view(me),
                "work": dict(me.__dict__.get("work") or {}),
                "trade": __import__("civsim.world.skills", fromlist=["trade_of"]).trade_of(me),
                **({"market": list(m[0])} if (m := _market(world, me)) else {}),
                **({"market_prices": mp} if (mp := __import__("civsim.world.market", fromlist=["view"]).view(world, me))
                   else {}),
                **({"orders": __import__("civsim.world.work", fromlist=["view"]).view(world, me),
                    **({"master": me.__dict__["master"]} if me.__dict__.get("master") else {})}
                   if (world.spec.get("day") or {}).get("work") else {})}
               if "skills" in world.spec else {}),                          # W1: skills; K1: work in hand
            **({"commons": __import__("civsim.world.commons", fromlist=["view"]).view(world, me)}
               if world.spec.get("commons") else {}),                      # B2: shared stocks that can collapse
            **({"board": bv} if (world.spec.get("news") and (bv := __import__("civsim.world.news", fromlist=["x"])
                                                               .board_view(world, me)) is not None) else {}),
            **({"villages": __import__("civsim.world.villages", fromlist=["view"]).view(world, me)}
               if world.spec.get("villages") and world.spec.get("works") else {}),   # crowded homes, daughter villages
            **({"commons_universalize": True} if (world.spec.get("commons") or {}).get("universalize") else {}),
            **({"projects": __import__("civsim.world.projects", fromlist=["view"]).view(world, me)}
               if world.spec.get("projects") else {}),                     # K6: projects that take days
            **({"books": __import__("civsim.world.writing", fromlist=["view"]).view(world, me)}
               if world.spec.get("writing") else {}),                      # writing and libraries
            **({"society": __import__("civsim.world.society", fromlist=["view"]).view(world, me)}
               if world.spec.get("society") else {}),                      # L5: leader, standing, customs
            **({"arcana": __import__("civsim.world.arcana", fromlist=["view"]).view(world, me)}
               if world.spec.get("arcana") else {}),                       # A1-A5: talent, reserves, places of power
            **({"band": _landmarks.band(world, me.id), "places": _landmarks.view(world, me)}
               if world.spec.get("landmarks") else {}),
            **({"party": __import__("civsim.world.party", fromlist=["view"]).view(world, me)}
               if world.__dict__.get("party") and me.id in world.__dict__["party"]["members"] else {}),   # H1: heroes
            **({"held": __import__("civsim.world.equip", fromlist=["held"]).held(me),
                "weapon": __import__("civsim.world.equip", fromlist=["held"]).best_weapon(world, me)}
               if world.spec.get("equip") else {}),                        # B2: what's in your hands
            **({"strongholds": __import__("civsim.world.strongholds", fromlist=["view"]).view(world, me)}
               if world.spec.get("strongholds") else {}),                  # castles, keeps, dungeons of an older age
            **({"people": dict(world.spec["peoples"][str(_landmarks.band(world, me.id))])}
               if str(_landmarks.band(world, me.id) if world.spec.get("peoples") else "") in (world.spec.get("peoples") or {})
               else {}),                                                   # R2: their people
            "pos": list(me.pos),
            "energy": me.energy,
            "max_energy": MAX_ENERGY,
            "satiety": me.satiety,
            "max_satiety": world.body.max_satiety,
            "health": me.health,
            "max_health": world.body.max_health,
            "inventory": dict(sorted(me.inventory.items())),
            "inventory_cap": me.capacity,
            "known_recipes": sorted(me.known_recipes),
            **_shelter(world, me),
            "genome": dict(me.genome),
            **({"can_cross": sorted(world.can_cross(me))} if world.can_cross(me) else {}),
            **({"acquaintances": dict(me.acquaintances)} if me.acquaintances and world.turn == 0 else {}),
            **life,
        },
        **({"tech": __import__("civsim.world.tech", fromlist=["view"]).view(world, me)}
           if world.spec.get("tech") else {}),                              # T1-T3: ideas, era, what's next
        "visible_tiles": tiles,
        "people_nearby": nearby,
        **({"animals_nearby": animals_nearby} if world.spec.get("animals") else {}),
        **({"visions": world.visions.pop(person_id)} if world.visions.get(person_id) else {}),
        "offers_to_me": [o.to_dict() for o in pending if o.to_id == person_id],
        "my_open_offers": [o.to_dict() for o in pending if o.from_id == person_id],
        "last_events": list(world.last_events.get(person_id, [])),
        "options": [o.to_dict() for o in legal_actions(world, person_id)] if with_options else [],
        "catalog": {
            "actions": _ACTION_CATALOG,
            "recipes": {n: _recipe_view(world, me, world.recipes[n]) for n in sorted(me.known_recipes)
                        if n in world.recipes and world.recipes[n].kind != "idea"},
            "properties": _properties(world),
            "resources": sorted(world.resource_types),
            "food": {n: r.nutrition for n, r in sorted(world.resource_types.items()) if r.food},
            **({"shapes": {n: {"from": dict(sh.sources), "fits": list(sh.fits)}
                           for n, sh in sorted(world.shapes.items())}} if world.shapes else {}),
            **({"levels": int(world.spec["parts"]["levels"])} if (world.spec.get("parts") or {}).get("levels") else {}),
            **({"traits": {t: {"qualities": [list(g) for g in groups], "forms": list(forms), "does": does}
                           for t, (groups, forms, does) in _designs.TRAITS.items()}}
               if world.spec.get("designs") else {}),
            **({"lodes": {l: {"power": d["power"], "does": d["does"], "item": d.get("item", l),
                              "found": __import__("civsim.world.arcana", fromlist=["WHERE"]).WHERE.get(l, "")}
                          for l, d in __import__("civsim.world.arcana", fromlist=["lodes"]).lodes(world).items()},
                "rituals": {k: v["does"] for k, v in __import__("civsim.world.arcana", fromlist=["RITUALS"]).RITUALS.items()}}
               if world.spec.get("arcana") else {}),
            "gathered_from_adjacent": sorted(n for n, r in world.resource_types.items() if r.gather_from == "adjacent"),
        },
    }


def _shelter(world: "World", me) -> dict:
    """Build-grid and climate worlds (M30): where this person is out of the weather, and whether they're wet."""
    if not world.spec.get("climate") and not (world.spec.get("parts") or {}).get("levels"):
        return {}
    from civsim.world import rooms
    out = {"shelter": rooms.sheltered(world, me), "wet": getattr(me, "wet_until", -1) >= world.turn}
    room = rooms.room_at(world, me.pos)
    if room is not None:
        out["room"] = {"comfort": room.comfort, "warmth": room.warmth, "smoky": room.smoky, "size": len(room.cells)}
    return out


def _trade(p) -> dict | None:
    from civsim.world import skills
    t = skills.trade_of(p)
    return {"skill": t, "level": skills.NAMES[skills.level(p, t)]} if t else None


def _market(world: "World", me):
    """On market day (day.markets), the nearest market place within 20 tiles."""
    if not (world.spec.get("day") or {}).get("markets"):
        return None
    from civsim.world import work
    return work.market_near(world, me.pos, 20) if work.market_day(world) else None


def _looks(world: "World", p) -> str | None:
    """B8: what anyone can see of someone's body: starving (satiety 2 or less while hunger is on), hurt (health 2 or
    less). Without it nobody could know a neighbour needed food."""
    bits = []
    if world.body.hunger and p.satiety <= 2:
        bits.append("starving")
    if p.health <= 2:
        bits.append("hurt")
    return " and ".join(bits) or None


def _doing(p) -> dict:
    a = p.__dict__["activity"]
    topic = a["params"].get("idea") or a["params"].get("topic") or a["params"].get("item") or a["params"].get("resource") \
        or a["params"].get("type")
    return {"action": a["action"], **({"topic": topic} if topic else {})}


def _cold_night(world: "World") -> bool:
    from civsim.world import ecology, rooms
    rules = rooms.climate(world) or {}
    cold = rules.get("cold")
    if not cold or ecology.season(world)[0] not in cold["seasons"]:
        return False
    return (world.turn % world.day_length) / world.day_length >= cold["night_from"]


def _recipe_view(world: "World", me, recipe) -> dict:
    """A recipe as this person sees it. Property needs ("something sharp") are shown as `needs`, and
    `cost` suggests concrete materials for them: what they carry if it fits, else a material that
    has the quality. Minds that only read `cost` still work; any suitable material is accepted."""
    d = recipe.to_dict()
    if recipe.kind == "spell":
        d["effects"] = dict(recipe.effects)
    if not recipe.needs:
        return d
    full = world.full_cost(me, recipe)
    if full is None:
        full = dict(recipe.cost)
        for prop, n in sorted(recipe.needs.items()):
            have = [k for k, v in me.inventory.items() if v > 0 and prop in world.properties_of(k)]
            pick = max(have, key=lambda k: (me.inventory[k], k)) if have else next(
                (r for r in sorted(world.resource_types) if prop in world.resource_types[r].properties), None)
            if pick:
                full[pick] = full.get(pick, 0) + n
    d["cost"] = full
    return d


def _properties(world: "World") -> dict:
    view = getattr(world, "_properties_view", None)
    if view is None:
        view = {n: list(world.properties_of(n)) for n in list(world.resource_types) + list(world.items)
                if world.properties_of(n)}
        world._properties_view = view
    return view
