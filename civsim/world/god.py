"""God mode (M26): interventions from outside the world, checked like actions and applied between turns.

Commands (dicts with "do"):
- rain / clear:            start or stop rain (worlds with weather)
- ignite / douse {pos}:    set fire to, or put out, the building on a tile (worlds with fire)
- food {pos, amount}:      berries appear on a walkable tile (1-10)
- move {person, pos}:      carry a living person to a walkable tile
- bless {person}:          fill someone's belly, health and energy
- hunger {on}:             pause hunger (on: false) or bring it back (K0)
- party {size, pos, name}: a band of 3-5 heroes arrives (H1; world/party.py)
- give {person, item, n}:  1-20 of an item or resource appears in someone's pack (dev: setting up a test)
- notice {text, pos}:      a notice from a stranger goes up on the board at pos (B6: is a false one believed?)
- whisper {person, text, kind}: a dream, an omen or a rumour comes to someone (B5): it goes into their memory,
                           and their own mind decides what to make of it

Each one emits a `god_*` event to the people who'd notice (everyone near the place; everyone for weather), so
it reaches their memories and the replay. A run with interventions is reproduced from its log, not its seed:
`world.interventions` counts them.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from civsim.body.person import MAX_ENERGY

if TYPE_CHECKING:
    from civsim.world.world import World

COMMANDS = ("rain", "clear", "storm", "ignite", "douse", "food", "move", "bless", "hunger", "party", "give", "notice",
            "whisper", "arrive")
WHISPERS = ("dream", "omen", "rumour")
MAX_GIVE = 20
NOTICE_RADIUS = 3
MAX_FOOD = 10


def _pos(world: "World", value) -> tuple[tuple | None, str | None]:
    if (not isinstance(value, (list, tuple)) or len(value) != 2
            or not all(isinstance(v, int) and not isinstance(v, bool) for v in value)):
        return None, "pos must be [x, y]"
    pos = (value[0], value[1])
    if not world.in_bounds(pos):
        return None, "that is outside the world"
    return pos, None


def _person(world: "World", pid):
    p = world.people.get(pid) if isinstance(pid, str) else None
    if p is None or not p.alive:
        return None, f"no living person '{pid}'"
    return p, None


def _near(world: "World", pos) -> list[str]:
    return [pid for pid in world.living_ids() if world.distance(world.people[pid].pos, pos) <= NOTICE_RADIUS]


def validate(world: "World", cmd) -> str | None:
    if not isinstance(cmd, dict) or cmd.get("do") not in COMMANDS:
        return f"do must be one of {', '.join(COMMANDS)}"
    do = cmd["do"]
    if do == "party":                                # H1: a band of heroes arrives
        from civsim.world import party
        return party.validate_spawn(world, cmd)
    if do == "arrive":                               # a newcomer from outside (the player, being themselves)
        from civsim.world import newcomer
        return newcomer.validate(world, cmd)
    if do == "notice":                               # B6: a notice from nobody in the world
        from civsim.world import news
        pos, err = _pos(world, cmd.get("pos"))
        if err:
            return err
        if not news.notices_on(world):
            return "there are no notice boards in this world"
        if not any(world.distance(pos, at) <= r for at, r in news.boards(world)):
            return "there's no board there (a settlement)"
        return None if news.clean(cmd.get("text")) else "the notice needs text"
    if do == "whisper":                              # B5: into someone's memory, not their hands
        p, err = _person(world, cmd.get("person"))
        if err:
            return err
        if cmd.get("kind", "dream") not in WHISPERS:
            return f"kind must be one of {', '.join(WHISPERS)}"
        text = cmd.get("text")
        return None if isinstance(text, str) and 0 < len(text.strip()) <= 200 else "text must be 1-200 characters"
    if do == "hunger":
        if not isinstance(cmd.get("on"), bool):
            return "hunger needs on: true or false"
        return None if cmd["on"] != world.body.hunger else f"hunger is already {'on' if cmd['on'] else 'off'}"
    if do == "storm":
        if world.weather is None:
            return "this world has no weather"
        return "a storm is already raging" if getattr(world.weather, "storm", False) else None
    if do in ("rain", "clear"):
        if world.weather is None:
            return "this world has no weather"
        if world.weather.raining == (do == "rain"):
            return "it is already raining" if do == "rain" else "it isn't raining"
        return None
    if do in ("ignite", "douse", "food", "move"):
        pos, err = _pos(world, cmd.get("pos"))
        if err:
            return err
    if do in ("ignite", "douse"):
        from civsim.world import elements
        if elements.fire_rules(world) is None:
            return "this world has no fire"
        bid = world.tiles[pos].building_id
        if bid is None:
            return "there is no building there"
        b = world.buildings[bid]
        if do == "ignite":
            if b.burning:
                return f"the {b.type} is already burning"
            if elements.flammability(world, b) <= 0:
                return f"the {b.type} won't burn ({b.material or 'it has no material'})"
        elif not b.burning:
            return f"the {b.type} isn't burning"
        return None
    if do == "food":
        if "berries" not in world.resource_types:
            return "this world has no berries"
        if not world.walkable(pos):
            return f"nothing grows on {world.tiles[pos].terrain}"
        amount = cmd.get("amount", 5)
        if not isinstance(amount, int) or isinstance(amount, bool) or not 1 <= amount <= MAX_FOOD:
            return f"amount must be 1 to {MAX_FOOD}"
        return None
    person, err = _person(world, cmd.get("person"))
    if err:
        return err
    if do == "give":
        item, n = cmd.get("item"), cmd.get("n", 1)
        if not isinstance(item, str) or not (item in world.items or item in world.resource_types
                                             or (item in world.recipes and world.recipes[item].kind == "item")):
            return f"there's no item called {item!r} in this world"
        if not isinstance(n, int) or isinstance(n, bool) or not 1 <= n <= MAX_GIVE:
            return f"n must be 1 to {MAX_GIVE}"
        return None
    if do == "move" and not world.walkable(pos):
        return f"{person.name} can't stand on {world.tiles[pos].terrain}"
    return None


def apply(world: "World", cmd: dict) -> dict:
    """Apply a validated command now; returns the event it emitted."""
    do = cmd["do"]
    world.interventions = getattr(world, "interventions", 0) + 1
    if do == "party":
        from civsim.world import party
        return party.spawn(world, cmd).to_dict()
    if do == "arrive":
        from civsim.world import newcomer
        return newcomer.spawn(world, cmd).to_dict()
    if do == "hunger":
        import dataclasses
        world.body = dataclasses.replace(world.body, hunger=cmd["on"])
        world.spec.setdefault("body", {})["hunger"] = cmd["on"]
        return world.emit("god_hunger", None, {"on": cmd["on"]}, list(world.living_ids())).to_dict()
    if do == "storm":                                # a storm now, whatever the world's weather says
        world.weather.raining, world.weather.storm = True, True
        world.weather.strength = 2
        e = world.emit("god_storm", None, {}, list(world.living_ids()))
    elif do in ("rain", "clear"):
        world.weather.raining = do == "rain"
        if do == "clear":
            world.weather.storm = False
        e = world.emit(f"god_{do}", None, {}, list(world.living_ids()))
    elif do in ("ignite", "douse"):
        b = world.buildings[world.tiles[tuple(cmd["pos"])].building_id]
        if do == "ignite":
            b.burning, b.wet_until = True, -1
        else:
            b.burning, b.wet_until = False, world.turn + 3
        e = world.emit(f"god_{do}", None, {"type": b.type, "material": b.material, "pos": list(b.pos),
                                           "owner": b.owner_id}, _near(world, b.pos))
    elif do == "food":
        pos, n = tuple(cmd["pos"]), cmd.get("amount", 5)
        tile = world.tiles[pos]
        tile.resources["berries"] = tile.resources.get("berries", 0) + n
        tile.max_resources["berries"] = max(tile.max_resources.get("berries", 0), tile.resources["berries"])
        e = world.emit("god_food", None, {"resource": "berries", "amount": n, "pos": list(pos)}, _near(world, pos))
    elif do == "move":
        p, pos = world.people[cmd["person"]], tuple(cmd["pos"])
        old, p.pos = p.pos, pos
        e = world.emit("god_move", None, {"person": p.id, "from": list(old), "to": list(pos)},
                       sorted({p.id, *_near(world, old), *_near(world, pos)}))
    elif do == "notice":
        from civsim.world import news
        item = news.put_up(world, None, cmd["text"], tuple(cmd["pos"]))
        e = world.emit("god_notice", None, {"id": item["id"], "text": item["text"], "pos": item["pos"]}, [])
    elif do == "whisper":
        p = world.people[cmd["person"]]
        e = world.emit("whispered", None, {"person": p.id, "kind": cmd.get("kind", "dream"),
                                           "text": " ".join(cmd["text"].split())[:200]}, [p.id])
    elif do == "give":
        p, item, n = world.people[cmd["person"]], cmd["item"], cmd.get("n", 1)
        p.inventory[item] = p.inventory.get(item, 0) + n
        e = world.emit("god_give", None, {"person": p.id, "item": item, "n": n}, [p.id])
    else:
        p = world.people[cmd["person"]]
        p.satiety, p.health, p.energy = world.body.max_satiety, world.body.max_health, MAX_ENERGY
        e = world.emit("god_bless", None, {"person": p.id}, sorted({p.id, *_near(world, p.pos)}))
    return e.to_dict()
