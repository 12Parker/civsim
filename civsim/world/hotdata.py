"""Reload a running world's rules data from its world file (dev; Cataclysm DDA and Luanti reload their JSON).

Tune a recipe's cost, an item's bonus or the body's hunger in the world file, and the running world takes it at
the next turn, without a restart or losing the run:

    curl -s -X POST -H 'Content-Type: application/json' -d '{"reload_data": true}' http://127.0.0.1:8768/control
    python -m civsim.sim.server --data runs/dev --world X.json --backend rule --watch-data     # reload on save

Only the data sections below are swapped; the map, people and everything that has happened stay. Changing an entry
is fine; removing one the world still uses (a resource on a tile or in a pack, a recipe someone knows or a building
stands as, an item someone carries, a material something is made of) is refused, and the world stays as it was, so
an accepted reload can't stop the simulation. Like a god command, a reload counts as an intervention: the run is
then reproduced from its log, not its seed.
"""
from __future__ import annotations

import json
from pathlib import Path

from civsim.body.items import load_items
from civsim.body.person import BodyRules
from civsim.world import elements
from civsim.world.recipes import load_recipes
from civsim.world.resources import load_resources

SECTIONS = ("recipes", "items", "resources", "body", "materials")


def _changes(old: dict, new: dict) -> dict:
    out = {}
    added = sorted(set(new) - set(old))
    removed = sorted(set(old) - set(new))
    changed = sorted(k for k in set(old) & set(new) if old[k] != new[k])
    for name, ks in (("added", added), ("removed", removed), ("changed", changed)):
        if ks:
            out[name] = ks
    return out


def reload(world, source) -> dict:
    """Swap the data sections from `source` (a world file path or a spec dict). Returns what changed, by section.
    Raises ValueError (and changes nothing) if the new data doesn't load."""
    spec = json.loads(Path(source).read_text()) if not isinstance(source, dict) else source
    if spec.get("name") and world.spec.get("name") and spec["name"] != world.spec["name"]:
        raise ValueError(f"that file is the world '{spec['name']}', but this run is '{world.spec['name']}'")
    new = {k: spec.get(k, {} if k != "body" else None) for k in SECTIONS}
    # parse everything first, so a broken file leaves the world as it was
    recipes = load_recipes(new["recipes"]) if new["recipes"] else world.recipes
    items = load_items(new["items"] or {})
    resources = load_resources(new["resources"]) if new["resources"] else world.resource_types
    body = BodyRules.from_spec(new["body"])
    materials = elements.load_materials(new["materials"] or {})
    for r in recipes.values():
        for m in elements.material_options(r):
            if m not in materials:
                raise ValueError(f"recipe {r.name} offers material {m}, missing from the materials table")
    in_use = still_used(world, recipes, items, resources, materials)
    if in_use:
        raise ValueError("the new file drops what the world still uses: " + "; ".join(in_use))
    report = {}
    for k in SECTIONS:
        old = world.spec.get(k)
        if (old or {}) != (new[k] or {}):
            report[k] = _changes(old or {}, new[k] or {}) if isinstance(new[k] or {}, dict) else {"changed": [k]}
    if not report:
        return {}
    world.recipes, world.items, world.resource_types, world.body, world.materials = (recipes, items, resources, body,
                                                                                    materials)
    world.spec = {**world.spec, **{k: v for k, v in new.items() if v is not None}}
    world.interventions = getattr(world, "interventions", 0) + 1
    return report


def still_used(world, recipes: dict, items: dict, resources: dict, materials: dict) -> list[str]:
    """What the running world refers to that the new tables would no longer define."""
    from civsim.world.invariants import _tiles_held
    gone_res = set(world.resource_types) - set(resources)
    gone_rec = set(world.recipes) - set(recipes)
    gone_items = set(world.items) - set(items)
    gone_mat = set(world.materials) - set(materials)
    out = []
    if gone_res:
        used = set()
        for pos in _tiles_held(world):
            t = world.tiles.view(pos) if hasattr(world.tiles, "view") else world.tiles[pos]
            used |= (set(t.resources) | set(t.max_resources) | set(t.regen_every)) & gone_res
        for tt in world.terrain_types.values():
            used |= set(tt.resources) & gone_res
        for p in world.people.values():
            used |= set(p.inventory) & gone_res
        for r in recipes.values():
            used |= set(r.cost) & gone_res
        if used:
            out.append(f"resources {sorted(used)} (on tiles, in terrain, packs or recipe costs)")
    if gone_rec:
        used = {b.type for b in world.buildings.values()} & gone_rec
        used |= {r for p in world.people.values() for r in p.known_recipes} & gone_rec
        used |= {item for p in world.people.values() for item in p.inventory} & gone_rec
        used |= {q for r in recipes.values() for q in r.requires_known} & gone_rec
        if used:
            out.append(f"recipes {sorted(used)} (built, known, carried or required)")
    if gone_items:
        used = {item for p in world.people.values() for item in p.inventory} & gone_items
        if used:
            out.append(f"items {sorted(used)} (carried)")
    if gone_mat:
        used = {b.material for b in world.buildings.values() if b.material} & gone_mat
        used |= {pt.material for pt in getattr(world, "placed", {}).values()} & gone_mat
        if used:
            out.append(f"materials {sorted(used)} (buildings or parts made of them)")
    return out
