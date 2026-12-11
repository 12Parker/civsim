"""The World: owns all state and rules. Minds only see observations and submit actions."""
from __future__ import annotations

import hashlib
import json
import random
from collections import Counter, defaultdict
from pathlib import Path

from civsim.body.items import load_items
from civsim.body.person import BodyRules, Person
from civsim.evo import genome as G
from civsim.protocol.actions import ACTIONS, PHASE_ORDER, Action
from civsim.protocol.events import Event
from civsim.protocol.geometry import get_grid
from civsim.world.recipes import load_recipes
from civsim.world.resources import load_resources
from civsim.world.tile import TerrainType, Tile, load_terrain
from civsim.world import ecology, elements, lifecycle, parts

Pos = tuple[int, int]
EVENT_MEMORY_TURNS = 1   # how many turns of events each person sees in `last_events`


def _ok_rejected() -> dict:
    return {"ok": 0, "rejected": 0}


def _action_stats() -> defaultdict:
    return defaultdict(_ok_rejected)       # module-level (not lambdas) so worlds can be checkpointed


DEAD_STATS = "(the dead)"     # L1: where the action counts of the long dead are added up


CACHE_CAP = 100_000          # L1: entries a long run's height and temperature caches may hold before starting over


class World:
    materials: dict = {}       # class defaults keep checkpoints from before M15/M17 loadable
    weather = None
    shapes: dict = {}
    placed: dict = {}
    interventions: int = 0
    _lazy: bool = False        # W5: tiles live in a TileStore
    build_version: int = 0     # bumped whenever a piece is placed or removed (rooms are cached on it)     # god-mode commands applied (M26): the run is then reproduced from its log

    # L1: caches rebuilt on load rather than saved (the neighbour cache alone was half a realms checkpoint, and
    # grows as people explore)
    _CACHES = ("neighbor_cache", "tile_order", "_metres", "_temps", "_ticking", "_animal_grid", "_living")

    def __getstate__(self) -> dict:
        return {k: v for k, v in self.__dict__.items() if k not in self._CACHES}

    def __setstate__(self, state: dict) -> None:
        self.__dict__.update(state)
        self._living = None
        if "tiles" in state:                         # (a bare object being unpickled has no tiles yet)
            self._rebuild_caches()

    def _rebuild_caches(self) -> None:
        self.tile_order = sorted(self.tiles)
        if self._lazy:
            from civsim.world.tilestore import LazyNeighbours
            self.neighbor_cache = LazyNeighbours(self)
        else:
            self.neighbor_cache = {p: self.neighbors(p) for p in self.tile_order}

    def __init__(self, spec: dict, seed: int | None = None):
        if "chunks" in spec and "map" not in spec:   # W2: the map comes from the seed, plus stored changes
            from civsim.world import chunkgen
            spec = chunkgen.expand(spec)
        self.spec = spec
        self.name = spec.get("name", "world")
        self.seed = spec.get("seed", 0) if seed is None else seed
        self.rng = random.Random(self.seed)   # reserved for world randomness (weather, events)
        self.turn = 0

        self.resource_types = load_resources(spec["resources"])
        self.recipes = load_recipes(spec["recipes"])
        self.items = load_items(spec.get("items", {}))
        self.terrain_types = load_terrain(spec["terrain"])
        self.terrain_by_name = {t.name: t for t in self.terrain_types.values()}
        self.body = BodyRules.from_spec(spec.get("body"))
        self.day_length = int(spec.get("day_length", 10))
        if spec.get("clock"):                        # C1: turns as minutes of a real day
            from civsim.world import clock
            self.day_length = clock.day_length(spec["clock"])
        self.grid = get_grid(spec.get("grid", "square"))
        self.materials = elements.load_materials(spec.get("materials", {}))
        for r in self.recipes.values():
            for m in elements.material_options(r):
                if m not in self.materials:
                    raise ValueError(f"recipe {r.name} offers material {m}, missing from the materials table")
        self.weather = elements.start_weather(self)
        self.shapes = parts.load_shapes(spec.get("parts"))
        self.placed: dict = {}                       # (pos, slot) -> Part

        rows = spec["map"]
        self.height, self.width = len(rows), len(rows[0])
        if any(len(r) != self.width for r in rows):
            raise ValueError("all map rows must be the same length")
        elev = spec.get("elevation")
        if elev is not None and (len(elev) != self.height or any(len(r) != self.width for r in elev)):
            raise ValueError("the elevation map must match the map's size")
        chunks = spec.get("chunks") or {}
        self._lazy = bool(chunks.get("lazy") and chunks.get("dormant_after"))
        if self._lazy:                               # W5: only awake chunks hold Tile objects
            from civsim.world.tilestore import TileStore
            self.tiles = TileStore(rows, elev, self.terrain_types, int(chunks.get("size", 32)))
        else:
            self.tiles: dict[Pos, Tile] = {}
            for y, row in enumerate(rows):
                for x, sym in enumerate(row):
                    t = self.terrain_types[sym]
                    self.tiles[(x, y)] = Tile((x, y), t.name, dict(t.resources), dict(t.resources),
                                              elevation=int(elev[y][x]) if elev else None)

        for key, d in sorted((spec.get("delta") or {}).items()):   # changed tiles in a chunked world
            if "resources" in d:
                x, y = (int(v) for v in key.split(","))
                if self._lazy:                       # unbuilt: becomes part of the chunk's saved changes
                    size = self.tiles.size
                    saved = self.tiles.saved.setdefault((x // size, y // size), {}).setdefault((x, y), {})
                    caps = self.terrain_types[rows[y][x]].resources
                    saved.setdefault("resources", {}).update(d["resources"])
                    saved.setdefault("max", {}).update({r: n for r, n in d["resources"].items() if r not in caps and n > 0})
                    continue
                tile = self.tiles[(x, y)]
                for res, n in d["resources"].items():
                    tile.resources[res] = n
                    if n > tile.max_resources.get(res, 0) and res not in tile.max_resources:
                        tile.max_resources[res] = n

        self.people: dict[str, Person] = {}
        for i, p in enumerate(spec["people"]):
            pos = tuple(p["pos"])
            if not self.walkable(pos):
                raise ValueError(f"{p['id']} starts on an unwalkable tile {pos}")
            self.people[p["id"]] = Person(
                id=p["id"], name=p["name"], pos=pos,
                inventory=dict(p.get("inventory", {})),
                known_recipes=set(p.get("known_recipes", [])),
                traits=list(p.get("traits", [])),
                satiety=p.get("satiety", self.body.max_satiety),
                health=p.get("health", self.body.max_health),
                genome=G.clamp(p["genome"]) if "genome" in p
                else G.from_traits(p.get("traits", []), hue=(0.03 + 0.31 * i) % 1.0),
                born_turn=-int(p.get("age", 0)),
                acquaintances={k: float(v) for k, v in p.get("acquaintances", {}).items()},
            )

        from civsim.evo import looks as L
        for pid, lk in L.founders(spec, self.seed).items():
            self.people[pid].looks = lk

        self._rebuild_caches()
        self.life = lifecycle.LifeRules.from_spec(spec.get("life"), self.day_length)
        self.proposals: dict = {}
        self.buildings = {}
        self.offers = {}
        self._open_offers: dict = {}
        self._pending: dict[str, Action] = {}
        self._rejected_at_submit: set[str] = set()
        self._events: list[Event] = []
        self.last_events: dict[str, list[dict]] = {pid: [] for pid in self.people}
        self._living = None
        self.stats = defaultdict(_action_stats)
        self.experience: dict[str, Counter] = {pid: Counter() for pid in self.people}
        self._counter = 0
        self.inventions: dict[str, dict] = {}       # recipe -> {"by", "turn", "called"}: who invented it first
        for b in spec.get("buildings", []):          # optional: buildings standing at the start
            self.place_building(b["type"], tuple(b["pos"]), b.get("owner"), b.get("material"))
        if spec.get("strongholds"):                  # castles, keeps, watchtowers, dungeons of an older age
            from civsim.world import strongholds
            strongholds.setup(self)
        self.visions: dict[str, list] = {}           # person id -> tiles revealed by far sight, shown once
        self.animals: dict = {}
        if spec.get("animals"):
            from civsim.world import animals
            animals.populate(self)

    def place_building(self, btype: str, pos: Pos, owner: str | None = None, material: str | None = None):
        from civsim.world.building import Building
        if btype not in self.recipes or self.recipes[btype].kind != "building":
            raise ValueError(f"unknown building type '{btype}'")
        tile = self.tiles[pos]
        if tile.building_id is not None:
            raise ValueError(f"there is already a building at {pos}")
        err = elements.material_error(self, self.recipes[btype], material)
        if err:
            raise ValueError(err)
        b = Building(id=self.next_id("b"), type=btype, owner_id=owner, pos=pos, built_turn=self.turn)
        elements.init_building(self, b, material)
        self.buildings[b.id] = b
        tile.building_id = b.id
        for res, cfg in self.recipes[btype].effects.get("tile_resources", {}).items():
            tile.max_resources[res] = max(tile.max_resources.get(res, 0), cfg["max"])
            tile.regen_every[res] = cfg["regen_every"]
        return b

    @classmethod
    def from_file(cls, path: str | Path, seed: int | None = None) -> "World":
        return cls(json.loads(Path(path).read_text()), seed)

    # ------------------------------------------------------------ geometry

    def in_bounds(self, pos: Pos) -> bool:
        return 0 <= pos[0] < self.width and 0 <= pos[1] < self.height

    def walkable(self, pos: Pos) -> bool:
        if not self.in_bounds(pos):
            return False
        if self.terrain_at(pos).walkable:
            return True
        if self.spec.get("works"):                    # B2: a bridge makes a river tile walkable
            from civsim.world import works
            return works.bridged(self, pos)
        return False

    def terrain_at(self, pos: Pos) -> TerrainType:
        """The terrain at pos; in a world with lazy tiles this never builds a chunk."""
        if self._lazy:
            return self.terrain_types[self.tiles.rows[pos[1]][pos[0]]]
        return self.terrain_by_name[self.tiles[pos].terrain]

    def distance(self, a: Pos, b: Pos) -> int:
        """Range distance on this world's grid (vision, talk, trade, building effects)."""
        return self.grid.distance(a, b)

    def neighbors(self, pos: Pos) -> list[Pos]:
        return [p for p in self.grid.neighbors(pos) if self.in_bounds(p)]

    def tiles_within(self, pos: Pos, radius: int) -> list[Tile]:
        return [self.tiles[p] for p in self.grid.within(pos, radius, self.width, self.height)]

    # ------------------------------------------------------------ rules helpers

    def gather_tile(self, person: Person, resource: str) -> Tile | None:
        rt = self.resource_types[resource]
        if person.__dict__.get("depth", 0):            # T7: underground, the cave cell you stand in
            from civsim.world import caves
            return caves.gather_cell(self, person, resource)
        if rt.gather_from == "tile":
            t = self.tiles[person.pos]
            return t if t.resources.get(resource, 0) > 0 else None
        candidates = [self.tiles[p] for p in self.neighbors(person.pos)
                      if self.tiles[p].resources.get(resource, 0) > 0]
        if not candidates:
            return None
        return sorted(candidates, key=lambda t: (-t.resources[resource], t.pos))[0]

    # ------------------------------------------------------------ materials, invention, travel

    def properties_of(self, name: str) -> tuple:
        rt = self.resource_types.get(name)
        if rt is not None:
            return rt.properties
        it = self.items.get(name)
        if it is not None:
            return it.properties
        if name.startswith("a:") and self.spec.get("designs"):     # K3: jewellery has its materials' qualities
            w = self.__dict__.get("artworks", {}).get(name)
            return tuple(sorted({p for m in (w or {}).get("materials", {}) for p in self.properties_of(m)}))
        if name.startswith("d:") and self.spec.get("designs"):     # K1
            from civsim.world import designs
            return designs.properties(self, name)
        if self.shapes:                              # a part has the qualities of what it's made of
            made = parts.part_items(self).get(name)
            if made:
                return self.properties_of(made[0])
        return ()

    def resolve_needs(self, inventory: dict, needs: dict, reserved: dict | None = None) -> dict | None:
        """Pick concrete materials from `inventory` covering property `needs` ({"sharp": 1, ...}).
        Each unit counts toward one property. Uses the most plentiful suitable material first.
        Returns {item: count} or None if the needs can't be met. `reserved` units are off limits."""
        left = {k: v - (reserved or {}).get(k, 0) for k, v in inventory.items()}
        chosen: dict[str, int] = {}
        for prop, n in sorted(needs.items(), key=lambda kv: kv[0]):
            for _ in range(n):
                options = [k for k, v in left.items() if v > 0 and prop in self.properties_of(k)]
                if not options:
                    return None
                pick = max(options, key=lambda k: (left[k], k))
                left[pick] -= 1
                chosen[pick] = chosen.get(pick, 0) + 1
        return chosen

    def full_cost(self, person: Person, recipe, material: str | None = None) -> dict | None:
        """Exact cost (with any material swapped in) plus the materials chosen for its property
        needs; None if they can't be met."""
        base = elements.cost_with(recipe, material)
        if not recipe.needs:
            return base
        extra = self.resolve_needs(person.inventory, recipe.needs, reserved=base)
        if extra is None:
            return None
        out = dict(base)
        for k, v in extra.items():
            out[k] = out.get(k, 0) + v
        return out

    def can_cross(self, person: Person) -> set:
        """Terrains this person can move onto although they aren't walkable (a raft, a canoe)."""
        out = set()
        for name, it in self.items.items():
            if it.travel and person.count(name) > 0:
                out.update(it.travel)
        if self.spec.get("designs"):                  # K1: something that floats
            from civsim.world import designs
            s = designs.strength(self, person, "floats")
            if s >= 1:
                out.update({"river", "lake", "ford"})
            if s >= 3:
                out.update({"ocean"})
        return out

    def gather_amount(self, person: Person, resource: str) -> int:
        mult = max([1] + [it.gather_bonus.get(resource, 1)
                          for name, it in self.items.items() if person.count(name) > 0])
        if "skills" in self.spec:                     # W2: the skilled bring back more, and fine tools help
            from civsim.world import skills
            sk = skills.RESOURCE_SKILL.get(resource, "foraging")
            mult += skills.yield_bonus(person, sk) + skills.fine_tool(self, person, resource)
        if self.spec.get("works"):                    # B1: lumber mills and docks
            from civsim.world import works
            mult += works.gather_bonus(self, person.pos, resource)
        if self.spec.get("designs"):                  # K1: tools people made themselves
            from civsim.world import designs
            mult += designs.gather_bonus(self, person, resource)
        return max(0, min(mult, person.space()))

    def buildings_near(self, pos: Pos, effect: str) -> list:
        """Buildings whose recipe has `effect` and whose radius covers `pos` (not while burning)."""
        out = []
        for b in self.buildings.values():
            if b.burning:
                continue
            eff = self.recipes[b.type].effects
            if effect in eff and self.distance(pos, b.pos) <= eff.get("radius", 0):
                out.append(b)
        return out

    def trade_range(self, a: Person, b: Person) -> int:
        """Offers normally reach 2 tiles; a market next to either party extends that."""
        from civsim.protocol.trade import OFFER_RANGE
        ranges = [self.recipes[x.type].effects["trade_range"]
                  for p in (a, b) for x in self.buildings_near(p.pos, "trade_range")]
        if self.spec.get("tech"):                      # T1: currency carries trade further
            from civsim.world import tech
            ranges += [OFFER_RANGE + max(tech.trade_bonus(self, a), tech.trade_bonus(self, b))]
        return max([OFFER_RANGE] + ranges)

    def add_offer(self, offer) -> None:
        self.offers[offer.id] = offer
        self._open_offers[offer.id] = offer

    def pending_offers(self) -> list:
        """Offers still awaiting a reply (the full history stays in `offers`)."""
        done = [oid for oid, o in self._open_offers.items() if o.status != "pending"]
        for oid in done:
            del self._open_offers[oid]
        return [o for _, o in sorted(self._open_offers.items())]

    def living_ids(self) -> list[str]:
        if self._living is None:
            self._living = sorted(pid for pid, p in self.people.items() if p.alive)
        return self._living

    def add_person(self, person: Person) -> None:
        """Someone joins the world mid-run (a birth or an arrival)."""
        self.people[person.id] = person
        self.experience[person.id] = Counter()
        self.last_events[person.id] = []
        self._living = None

    def kill(self, pid: str, cause: str) -> None:
        p = self.people[pid]
        p.alive = False
        self._living = None
        others = [o for o in self.living_ids()]
        self.emit("died", pid, {"cause": cause, "pos": list(p.pos), "age": self.turn - p.born_turn}, others)
        if self.spec.get("society"):
            from civsim.world import society
            society.inherit(self, pid)                # L5: their things and buildings go to their heirs
            graves = self.__dict__.setdefault("graves", [])   # D6: where they lie (the most recent 400)
            if not self.people[pid].__dict__.get("depth"):
                graves.append({"pos": list(p.pos), "name": p.name, "turn": self.turn})
                del graves[:-400]
        self.__dict__.setdefault("_dead_since", {})[pid] = self.turn   # (their bookkeeping is dropped later)
        for o in self.pending_offers():
            if pid in (o.from_id, o.to_id):
                o.status = "failed"

    def next_id(self, prefix: str) -> str:
        self._counter += 1
        return f"{prefix}{self._counter}"

    def emit(self, kind: str, actor: str | None = None, data: dict | None = None,
             involves: list[str] | None = None) -> Event:
        e = Event(self.turn, kind, actor, data or {}, list(involves or []))
        self._events.append(e)
        return e

    # ------------------------------------------------------------ turn API

    def observe(self, person_id: str, with_options: bool = True) -> dict:
        """What one person perceives. Pass with_options=False for minds that don't read the option list."""
        from civsim.protocol.observation import build_observation
        obs = build_observation(self, person_id, with_options)
        if self.spec.get("clock"):                     # C3: what happened while they were busy
            from civsim.world import activities
            back = activities.take_backlog(self.people[person_id])
            if back:
                seen = {id(e) for e in obs.get("last_events", ())}
                obs["last_events"] = [e for e in back if id(e) not in seen] + list(obs.get("last_events", []))
        return obs

    def validate(self, person: Person, action: Action) -> str | None:
        spec = ACTIONS.get(action.type)
        if spec is None:
            return f"unknown action '{action.type}'"
        if not person.alive:
            return "you are gone"
        if person.energy < spec.energy_cost:
            return f"too tired to {action.type} (energy {person.energy}, needs {spec.energy_cost})"
        return spec.validate(self, person, action.params)

    def intervene(self, cmd: dict) -> tuple[str | None, dict | None]:
        """A god-mode command from outside the world (civsim/world/god.py): (error, None) or (None, event)."""
        from civsim.world import god
        err = god.validate(self, cmd)
        if err:
            return err, None
        return None, god.apply(self, cmd)

    def submit(self, person_id: str, action: Action) -> str | None:
        """Queue one action for this turn. Returns an error string if it was rejected up front."""
        if person_id not in self.people or not self.people[person_id].alive:
            raise ValueError(f"no living person '{person_id}'")
        if person_id in self._pending or person_id in self._rejected_at_submit:
            raise ValueError(f"{person_id} already submitted an action this turn")
        err = self.validate(self.people[person_id], action)
        if err:
            self._rejected_at_submit.add(person_id)
            self._reject(person_id, action, err, "submit")
        else:
            self._pending[person_id] = action
        return err

    def resolve_turn(self) -> list[dict]:
        """Apply all queued actions in phase order, then end-of-turn upkeep. Returns this turn's events."""
        actions = {pid: self._pending.get(pid, Action("wait"))
                   for pid in self.living_ids() if pid not in self._rejected_at_submit}
        clocked = bool(self.spec.get("clock"))
        starting: dict = {}
        skilled = "skills" in self.spec
        done: list = []
        if clocked:                                    # C3: the busy carry on; a new action ends what they were doing
            from civsim.world import activities, body_clock
            for pid in list(actions):
                p = self.people[pid]
                if pid in self._pending:
                    if activities.current(p) is not None:
                        activities.end(self, p, "changed", self._pending[pid].type)
                    starting[pid] = self._pending[pid]
                elif activities.current(p) is not None:
                    nxt = activities.next_action(self, p)
                    if nxt is not None:
                        actions[pid] = nxt

        for type_name in PHASE_ORDER:
            spec = ACTIONS[type_name]
            batch = []
            for pid in sorted(actions):
                action = actions[pid]
                if action.type != type_name:
                    continue
                person = self.people[pid]
                err = self.validate(person, action)  # state may have changed since submit
                if err:
                    self._reject(pid, action, err, "resolve")
                    continue
                if clocked:
                    body_clock.spend(self, person, spec.energy_cost)
                else:
                    person.energy -= spec.energy_cost
                self.stats[pid][type_name]["ok"] += 1
                if skilled:
                    done.append((person, action))
                    if clocked and type_name in ("craft", "build"):
                        from civsim.world import skills
                        if not skills.work_turn(self, person, action):
                            continue                   # K1: still at work on it (it's made when the hours are in)
                if spec.batch_apply:
                    batch.append((person, action.params))
                else:
                    spec.apply(self, person, action.params)
            if batch:
                spec.batch_apply(self, batch)
        if done:
            from civsim.world import skills
            skills.after_actions(self, done)           # W1: practice
        for pid, action in sorted(starting.items()):   # C3: lasting actions that went through start their activity
            p = self.people[pid]
            if p.alive and (action.type in ("sleep", "travel") or activities.wanted_hours(self, action)) and not activities.current(p):
                if not any(e.kind == "action_rejected" and e.actor == pid and e.turn == self.turn for e in self._events):
                    activities.start(self, p, action)

        self._end_of_turn()            # upkeep first, so its events (starving, healed, ...) count too
        self._count_experience()
        self._discover()
        events = [e.to_dict() for e in self._events]
        mine: dict[str, list] = {pid: [] for pid in self.living_ids()}
        for e in events:
            for pid in {e["actor"], *e["involves"]}:
                if pid in mine:
                    mine[pid].append(e)
        self.last_events.update(mine)
        self._events = []
        self._living = None
        self._pending = {}
        self._rejected_at_submit = set()
        self.turn += 1
        return events

    def _forget_old(self, next_turn: int) -> None:
        """L1: drop the per-person bookkeeping of people dead a day or more (not part of the world's state: their
        experience, action counts and last events), and, in worlds with a "history" section, all but the newest
        finished trade offers."""
        dead = self.__dict__.get("_dead_since") or {}
        for pid, t in list(dead.items()):
            if next_turn - t >= self.day_length:
                gone = self.stats.pop(pid, None)
                if gone:                               # their action counts join the dead's total
                    total = self.stats[DEAD_STATS]
                    for kind, v in gone.items():
                        for k, n in v.items():
                            total[kind][k] += n
                for table in (self.experience, self.last_events):
                    table.pop(pid, None)
                del dead[pid]
        if self.spec.get("history"):                   # caches that grow with the land walked: start them over
            for cache, cap in (("_metres", CACHE_CAP), ("_temps", CACHE_CAP), ("neighbor_cache", 2 * CACHE_CAP)):
                c = self.__dict__.get(cache)
                if c is not None and len(c) > cap and (cache != "neighbor_cache" or hasattr(c, "_world")):
                    c.clear()                          # (only a cache that fills itself back in)
        days = (self.spec.get("history") or {}).get("art_days")
        if days and self.spec.get("designs"):
            from civsim.world import art
            art.fade(self, days)
        ruin_days = (self.spec.get("history") or {}).get("ruin_days")
        if ruin_days:
            self._decay(ruin_days)
        keep = (self.spec.get("history") or {}).get("offers")
        if keep:
            done = [oid for oid, o in sorted(self.offers.items(), key=lambda kv: (kv[1].created_turn, kv[0]))
                    if o.status != "pending"]
            for oid in done[:max(0, len(done) - keep)]:
                del self.offers[oid]

    def _decay(self, days: int) -> None:
        """L6: a building nobody has come within 2 tiles of for `days` days falls to ruin (great works and monuments,
        those costing more than 15 materials, last three times as long). Checked with the long-run upkeep."""
        from civsim.world import elements
        tended = self.__dict__.setdefault("_tended", {})
        spots = [self.people[p].pos for p in self.living_ids()]
        for bid in sorted(self.buildings):
            b = self.buildings[bid]
            if getattr(b, "old", False):             # strongholds of an older age have stood this long already
                continue
            if any(self.distance(b.pos, q) <= 2 for q in spots):
                tended[bid] = self.turn
                continue
            r = self.recipes.get(b.type)
            big = r is not None and (r.kind == "monument" or sum(r.cost.values()) > 15)
            if self.turn - tended.get(bid, b.built_turn) > days * self.day_length * (3 if big else 1):
                tended.pop(bid, None)
                elements.destroy(self, b, "fell_to_ruin")

    def _count_experience(self) -> None:
        """Per-person counters like 'gathered', 'gathered:berries', 'built:hut', 'trade_completed'."""
        for e in self._events:
            who = [e.actor]
            if e.kind == "trade_completed":
                who = [e.data["from"], e.data["to"]]
            what = e.data.get("resource") or e.data.get("item") or e.data.get("type")
            for pid in who:
                if pid in self.experience:
                    self.experience[pid][e.kind] += 1
                    if isinstance(what, str):
                        self.experience[pid][f"{e.kind}:{what}"] += 1

    def _discover(self) -> None:
        """Recipes with a `discover` rule are figured out by people whose experience meets it."""
        if self.spec.get("tech"):
            from civsim.world import tech
            tech.grant(self)                           # T4: knowing an idea is knowing how to make what it opens
        for pid in self.living_ids():
            p, exp = self.people[pid], self.experience[pid]
            for name in sorted(self.recipes):
                rule = self.recipes[name].discover
                if not rule or name in p.known_recipes:
                    continue
                if any(dep not in p.known_recipes for dep in rule.get("requires_known", [])):
                    continue
                if all(exp[key] >= n for key, n in rule.get("after", {}).items()):
                    p.known_recipes.add(name)
                    self.emit("discovered", pid, {"recipe": name})

    def _reject(self, pid: str, action: Action, err: str, stage: str) -> None:
        self.stats[pid][action.type if action.type in ACTIONS else "unknown"]["rejected"] += 1
        self.emit("action_rejected", pid, {"action": action.to_dict(), "error": err, "stage": stage})

    def _end_of_turn(self) -> None:
        for offer in self.pending_offers():
            if self.turn >= offer.expires_turn:
                offer.status = "expired"
                self.emit("offer_expired", offer.from_id, offer.to_dict(), [offer.to_id])
        next_turn = self.turn + 1
        from civsim.world import clock
        legacy = clock.legacy_tick(self)               # C2: systems written per turn tick once per legacy_minutes
        if legacy:
            elements.tick(self)
        if legacy and self.spec.get("climate"):
            from civsim.world import rooms
            rooms.tick(self)
        if legacy and self.spec.get("geo"):
            from civsim.world import height
            if height.enabled(self):
                height.tick(self)                    # T4: the cold of high places
        if self.spec.get("landmarks"):
            from civsim.world import landmarks
            landmarks.tick(self)                     # T6: who saw a remarkable place
        if self.spec.get("works"):
            from civsim.world import works
            works.tick(self)                         # B3: camps that grow into settlements
        if legacy and self.spec.get("caves"):
            from civsim.world import caves
            caves.tick(self)                         # T7: torches burn down; paintings are found
        if self.spec.get("designs"):
            from civsim.world import art
            art.tick(self)                           # K3: who came upon a work of art
        if legacy and self.spec.get("arcana"):
            from civsim.world import arcana
            arcana.tick(self)                        # A1-A5: powers burn, grow, mend; heirlooms grip; rituals fade
        if legacy and self.spec.get("strongholds"):
            from civsim.world import strongholds
            strongholds.tick(self)                   # held strongholds tended, or left to stand empty
        self._tick_bodies(next_turn)
        carts = [(n, it.carry) for n, it in sorted(self.items.items()) if it.carry]
        if carts:                                      # L6: a cart (or the like) lets you carry more while you have it
            for pid in self.living_ids():
                p = self.people[pid]
                want = max((c for n, c in carts if p.count(n) > 0), default=0)
                had = p.__dict__.get("_carry_bonus", 0)
                if want != had:
                    p.capacity += want - had
                    p.__dict__["_carry_bonus"] = want
        if legacy and self.spec.get("animals"):
            from civsim.world import animals
            animals.tick(self)
        if self.life:
            lifecycle.tick(self)
        if self.spec.get("chunks"):
            from civsim.world import dormancy
            dormancy.update(self)                    # W3: wake chunks people came near; idle ones sleep
        if self.spec.get("society"):
            from civsim.world import society
            society.tick(self, self._events)           # L5: standing, leaders at dawn, lapsed proposals
        if self.__dict__.get("party"):
            from civsim.world import party
            party.note(self, [e for e in self._events if e.turn == self.turn])   # H2: the quest log
        if self.spec.get("tech"):
            from civsim.world import tech
            tech.tick(self)                            # T3: each people's ideas and era, at dawn
        if self.spec.get("news"):
            from civsim.world import news
            news.tick(self)                            # N2: the day's happenings go up on the boards; who's there reads
        if self.turn % 100 == 0:
            self._forget_old(next_turn)                # L1: what only grows over a long run
        if self.spec.get("clock"):
            from civsim.world import activities, routine
            if routine.enabled(self):
                routine.tick(self)                     # C5: meals, shared or alone
                routine.spread(self)                   # E3: habits passed on and copied (at dawn)
            if (self.spec.get("day") or {}).get("work"):
                from civsim.world import work
                work.tick(self)                        # W3, W5: apprenticeships done; orders lapse
            if self.spec.get("projects"):
                from civsim.world import projects
                projects.tick(self)                    # K6: projects left untouched are given up
            if (self.spec.get("day") or {}).get("food"):
                from civsim.world import food
                food.tick(self)                        # K3: fields grow at dawn; raw food spoils
            if "skills" in self.spec and self.turn % self.day_length == 0:
                from civsim.world import skills
                skills.fade(self)                      # W1: skills unused for a month fade
            activities.tick(self)                      # C3: what people are busy with goes on
        if self.spec.get("commons"):
            from civsim.world import commons
            commons.tick(self)                         # B2: takings from each commons; it grows at dawn
        if (self.spec.get("parts") or {}).get("decay_days"):
            from civsim.world import build
            build.decay(self)                          # walls nobody roofed fall down
        if self.spec.get("villages"):
            from civsim.world import villages
            villages.tick(self)                        # daughter villages: crowded settlements, sites for new ones
        if not legacy:
            return
        if "ecology" in self.spec:
            ecology.tick(self, next_turn)
            return
        from civsim.world import dormancy
        for pos in dormancy.ticking_tiles(self):
            tile = self.tiles[pos]
            for res, cap in tile.max_resources.items():
                every = tile.regen_every.get(res, self.resource_types[res].regen_every)
                if every and next_turn % every == 0 and tile.resources.get(res, 0) < cap:
                    tile.resources[res] = tile.resources.get(res, 0) + 1

    def _tick_bodies(self, next_turn: int) -> None:
        rules = self.body
        if self.spec.get("clock"):
            from civsim.world import body_clock
            body_clock.tick(self)                      # C2/C4: hunger, healing and fatigue per hour
            return
        for pid in self.living_ids():
            p = self.people[pid]
            if not rules.hunger:                             # K0: hunger paused
                p.satiety = max(p.satiety, rules.heal_min_satiety)
                if p.health < rules.max_health and next_turn % rules.heal_every == 0:
                    p.health += 1
                continue
            p.hunger_acc += G.hunger_rate(p.genome) / rules.hunger_every
            if p.hunger_acc >= 1 - 1e-9:
                p.hunger_acc -= 1
                if p.satiety > 0:
                    p.satiety -= 1
                    if p.satiety == 0:
                        self.emit("hungry", pid, {"satiety": 0})
            if p.satiety == 0:
                p.health -= rules.starve_damage
                self.emit("starving", pid, {"health": max(p.health, 0)})
            elif (p.satiety >= rules.heal_min_satiety and p.health < rules.max_health
                  and next_turn % rules.heal_every == 0):
                p.health += 1
                self.emit("healed", pid, {"health": p.health})
            if p.health <= 0:
                p.health = 0
                self.kill(pid, "starvation")

    # ------------------------------------------------------------ state

    def snapshot(self) -> dict:
        return {
            "turn": self.turn,
            "seed": self.seed,
            "tiles": ([self.tiles.view(p).to_dict() for p in self.tiles.changed()] if self._lazy
                      else [self.tiles[p].to_dict() for p in sorted(self.tiles)]),
            "people": [self.people[p].to_dict() for p in sorted(self.people)],
            "buildings": [b.to_dict() for _, b in sorted(self.buildings.items())],
            "offers": [o.to_dict() for _, o in sorted(self.offers.items())],
            **({"animals": [a.to_dict() for _, a in sorted(self.animals.items()) if a.alive]}
               if self.spec.get("animals") else {}),
            **({"weather": self.weather.to_dict()} if self.weather is not None else {}),
            **({"parts": [p.to_dict() for _, p in sorted(self.placed.items(), key=lambda kv: kv[1].id)]}
               if self.shapes else {}),
            **({"roads": sorted([list(p) for p, n in self.__dict__.get("footfall", {}).items() if n >= 12]),
                "settlements": {k: dict(v) for k, v in sorted(self.__dict__.get("settlements", {}).items())}}
               if self.spec.get("works") else {}),
            **({"designs": {k: {kk: vv for kk, vv in d.items() if kk != "proposal"}
                            for k, d in sorted(self.__dict__.get("designs", {}).items())}}
               if self.spec.get("designs") else {}),
            **({"landwork": {k: dict(v) for k, v in sorted(self.__dict__.get("landwork", {}).items())}}
               if self.spec.get("designs") and self.spec.get("geo") else {}),
            **({"artworks": {k: {kk: vv for kk, vv in v.items() if kk != "seen_by"} | {"seen": len(v["seen_by"])}
                             for k, v in sorted(self.__dict__.get("artworks", {}).items())}}
               if self.spec.get("designs") else {}),
            **({"sites": {k: dict(v) for k, v in sorted(self.__dict__.get("sites", {}).items())}}
               if self.spec.get("monuments") else {}),
            **({"paintings": [dict(v) for _, v in sorted(self.__dict__.get("paintings", {}).items())]}
               if self.spec.get("caves") else {}),
            **({"graves": [dict(g) for g in self.__dict__["graves"]]} if self.__dict__.get("graves") else {}),
            **({"strongholds": __import__("civsim.world.strongholds", fromlist=["snapshot"]).snapshot(self)}
               if self.spec.get("strongholds") else {}),
            **({"party": __import__("civsim.world.party", fromlist=["snapshot"]).snapshot(self)}
               if self.__dict__.get("party") else {}),
            **({"ruins": {k: dict(v) for k, v in sorted(self.__dict__["ruins"].items())}}
               if self.__dict__.get("ruins") else {}),
            **(__import__("civsim.world.writing", fromlist=["snapshot"]).snapshot(self) if self.spec.get("writing") else {}),
            **(__import__("civsim.world.society", fromlist=["snapshot"]).snapshot(self) if self.spec.get("society") else {}),
            **({"summits": {k: dict(v) for k, v in sorted(self.__dict__["summits"].items())}}
               if self.__dict__.get("summits") else {}),
            **(__import__("civsim.world.arcana", fromlist=["snapshot"]).snapshot(self) if self.spec.get("arcana") else {}),
            **(__import__("civsim.world.tech", fromlist=["snapshot"]).snapshot(self) if self.spec.get("tech") else {}),
            **({"time": __import__("civsim.world.clock", fromlist=["view"]).view(self)} if self.spec.get("clock") else {}),
            **({"place_names": {k: {str(b): n for b, n in sorted(v.items())}
                                for k, v in sorted(self.__dict__.get("place_names", {}).items())}}
               if self.spec.get("landmarks") else {}),
        }

    def state_hash(self) -> str:
        blob = json.dumps(self.snapshot(), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(blob.encode()).hexdigest()[:16]
