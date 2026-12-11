"""A richer world generator: elevation, moisture, biomes, rivers, coasts and islands.

    python -m civsim.world.gen -o runs/frontier.json --seed 7 --width 32 --height 24 --founders 8

Elevation and moisture come from layered value noise. The land is shaped into a main continent
with a few islands offshore. Rivers run downhill from the hills to the sea, with fords every
few tiles so a river slows people down without walling them in for ever. Biomes follow
elevation and moisture: ocean, river, beach, grassland, dry scrub, forest, old forest, marsh,
hills (some with copper), and impassable peaks.

Materials carry properties (sharp, fibrous, buoyant, ...) that later milestones build on. Some
plants grow only in certain seasons, and not everything edible is safe: pale caps look like
mushrooms but make you sick, herbs heal. People have to learn which is which.
Ecology, seasons and the life cycle (families, children, ageing) are on.
"""
from __future__ import annotations

import json
import math
import random
from collections import deque
from pathlib import Path

from civsim.evo import genome as G
from civsim.protocol.geometry import get_grid

TEMPLATE = Path(__file__).resolve().parent / "base.json"   # the base recipes, items and body (once civsim/world/base.json)

TERRAIN = {
    "~": {"name": "ocean", "walkable": False, "buildable": False, "resources": {"fish": 4}},
    "r": {"name": "river", "walkable": False, "buildable": False, "resources": {"fish": 3}},
    "=": {"name": "ford", "walkable": True, "buildable": False, "resources": {"fish": 1, "reeds": 2}},
    "s": {"name": "beach", "walkable": True, "buildable": True, "resources": {"stone": 2, "reeds": 1}},
    "G": {"name": "grass", "walkable": True, "buildable": True, "resources": {"berries": 3, "roots": 2, "fiber": 1}},
    "D": {"name": "scrub", "walkable": True, "buildable": True, "resources": {"roots": 3, "flint": 1}},
    "F": {"name": "forest", "walkable": True, "buildable": False,
          "resources": {"wood": 6, "berries": 1, "fiber": 2, "mushrooms": 1}},
    "O": {"name": "old forest", "walkable": True, "buildable": False,
          "resources": {"wood": 9, "herbs": 1, "pale_caps": 2, "mushrooms": 1}},
    "M": {"name": "marsh", "walkable": True, "buildable": False, "resources": {"reeds": 5, "clay": 4, "herbs": 1}},
    "H": {"name": "hills", "walkable": True, "buildable": False, "resources": {"stone": 8, "flint": 3}},
    "C": {"name": "copper hills", "walkable": True, "buildable": False, "resources": {"stone": 6, "copper_ore": 3}},
    "P": {"name": "peaks", "walkable": False, "buildable": False, "resources": {}},
    "I": {"name": "island grove", "walkable": True, "buildable": True,
          "resources": {"berries": 5, "herbs": 2, "obsidian": 3, "wood": 3}},
}

# T1-T3 geography (--geo): terrain that only geo worlds have, merged in when one is made
GEO_TERRAIN = {
    "d": {"name": "open sea", "walkable": False, "buildable": False, "resources": {"fish": 2}},
    "l": {"name": "lake", "walkable": False, "buildable": False, "resources": {"fish": 4, "reeds": 1}},
    "W": {"name": "waterfall", "walkable": False, "buildable": False, "resources": {"fish": 1}},
    "A": {"name": "alpine meadow", "walkable": True, "buildable": False, "resources": {"herbs": 2, "fiber": 2, "berries": 1}},
    "T": {"name": "tundra", "walkable": True, "buildable": True, "resources": {"roots": 1, "fiber": 1, "stone": 1}},
    "K": {"name": "glacier", "walkable": False, "buildable": False, "resources": {}},
    "B": {"name": "taiga", "walkable": True, "buildable": False, "resources": {"wood": 7, "berries": 1, "mushrooms": 1}},
    "Y": {"name": "desert", "walkable": True, "buildable": True, "resources": {"stone": 1, "flint": 2}},
    "V": {"name": "hot springs", "walkable": True, "buildable": False, "resources": {"herbs": 3, "stone": 1}},
}
# B1-B2: buildings with uses and bridges, for geo worlds (works.py reads their effects)
WORKS_RECIPES = {
    "well": {"kind": "building", "cost": {"stone": 6, "wood": 2}, "requires_known": ["hut"], "spacing": 4,
             "effects": {"rest_heal": 1, "radius": 1},
             "description": "Clean water: resting within 1 tile also restores a point of health.",
             "discover": {"requires_known": ["hut"], "after": {"built": 2}}},
    "lumber_mill": {"kind": "building", "cost": {"wood": 10, "stone": 3}, "requires_known": ["stone_axe"], "spacing": 4,
                    "effects": {"gather_bonus": {"wood": 1}, "radius": 2},
                    "description": "Wood gathered within 2 tiles: one more each time.",
                    "discover": {"requires_known": ["stone_axe"], "after": {"gathered:wood": 60}}},
    "docks": {"kind": "building", "cost": {"wood": 8, "stone": 2}, "requires_known": ["fishing_rod"], "spacing": 4,
              "effects": {"gather_bonus": {"fish": 2}, "radius": 1,
                          "near": {"terrain": ["ocean", "lake", "river", "open sea"], "within": 1}},
              "description": "On a shore. Fish caught within 1 tile: two more each time.",
              "discover": {"requires_known": ["fishing_rod"], "after": {"gathered:fish": 25}}},
    "smithy": {"kind": "building", "cost": {"stone": 8, "wood": 4}, "requires_known": ["fire"], "spacing": 6,
               "effects": {"craft_refund": True, "radius": 1},
               "description": "Things made within 1 tile give back one of their biggest material.",
               "discover": {"requires_known": ["fire"], "after": {"crafted": 6}}},
    "watchtower": {"kind": "building", "cost": {"wood": 12, "stone": 4}, "requires_known": ["hut"], "spacing": 8,
                   "effects": {"sight_bonus": 4, "radius": 1},
                   "description": "Anyone within 1 tile sees 4 tiles further.",
                   "discover": {"requires_known": ["hut"], "after": {"built": 3, "moved": 300}}},
    "bridge": {"kind": "building", "cost": {"wood": 8, "stone": 2}, "requires_known": ["hut"],
               "effects": {"bridge": True},
               "description": "Built from the bank onto the next river or ford tile (build with a direction); "
                              "it can then be walked.",
               "discover": {"requires_known": ["hut"], "after": {"moved": 200, "built": 1}}},
}
# G2 of docs/realms-plan.md: the great works of towns (geo worlds), each with one clear use
GREAT_WORKS = {
    "windmill": {"kind": "building", "cost": {"wood": 10, "stone": 6, "fiber": 4}, "requires_known": ["hut"], "spacing": 6,
                 "effects": {"gather_bonus": {"berries": 1, "roots": 1}, "radius": 2},
                 "description": "Grinds what grows: berries and roots gathered within 2 tiles give one more.",
                 "discover": {"requires_known": ["hut"], "after": {"gathered:berries": 40}}},
    "watermill": {"kind": "building", "cost": {"wood": 12, "stone": 6}, "requires_known": ["hut"], "spacing": 6,
                  "effects": {"gather_bonus": {"berries": 1, "roots": 1, "reeds": 1}, "radius": 3,
                              "near": {"terrain": ["river"], "within": 1}},
                  "description": "On a river. Berries, roots and reeds gathered within 3 tiles give one more.",
                  "discover": {"requires_known": ["hut"], "after": {"gathered:roots": 30}}},
    "mine": {"kind": "building", "cost": {"wood": 8, "stone": 4}, "requires_known": ["stone_axe"], "spacing": 5,
             "effects": {"gather_bonus": {"stone": 2, "copper_ore": 1, "iron": 1, "tin": 1, "flint": 1}, "radius": 1,
                         "near": {"terrain": ["hills", "copper hills", "peaks"], "within": 1}},
             "description": "Beside hills. Stone, flint and ore dug within 1 tile give more.",
             "discover": {"requires_known": ["stone_axe"], "after": {"gathered:stone": 30}}},
    "tavern": {"kind": "building", "cost": {"wood": 14, "stone": 4}, "requires_known": ["hut"], "spacing": 8,
               "effects": {"rest_heal": 1, "hall": 4, "radius": 2},
               "description": "Rest within 2 tiles heals; a song or story performed here reaches everyone within 4.",
               "discover": {"requires_known": ["hut"], "after": {"talked": 15, "built": 2}}},
    "temple": {"kind": "building", "cost": {"stone": 14, "wood": 4}, "requires_known": ["hut"], "spacing": 10,
               "effects": {"power_place": True, "spell_free": True, "radius": 1},
               "description": "A place of power (for magic) and spells cast within 1 tile use nothing up.",
               "discover": {"requires_known": ["hut"], "after": {"built": 2, "landmark_seen": 2}}},
    "stables": {"kind": "building", "cost": {"wood": 12, "fiber": 4}, "requires_known": ["hut"], "spacing": 8,
                "effects": {"radius": 1},
                "description": "Horses are raised here (craft a horse within 1 tile). A rider covers open ground twice as fast.",
                "discover": {"requires_known": ["hut"], "after": {"moved": 300, "built": 1}}},
    "shipyard": {"kind": "building", "cost": {"wood": 16, "fiber": 4}, "requires_known": ["fishing_rod"], "spacing": 8,
                 "effects": {"radius": 1, "near": {"terrain": ["ocean", "open sea", "lake"], "within": 1}},
                 "description": "On a coast. Boats are built here (craft a boat within 1 tile): they cross open sea.",
                 "discover": {"requires_known": ["fishing_rod"], "after": {"gathered:fish": 20, "built": 1}}},
    "workshop": {"kind": "building", "cost": {"wood": 10, "stone": 4}, "requires_known": ["hut"], "spacing": 6,
                 "effects": {"design_bonus": 1, "radius": 1},
                 "description": "Things designed within 1 tile can be one step stronger.",
                 "discover": {"requires_known": ["hut"], "after": {"crafted": 6}}},
}
GREAT_RECIPES = {
    "horse": {"kind": "item", "station": "stables", "cost": {"roots": 4, "fiber": 2},
              "description": "Raised at a stables. Carry it to ride: two tiles a turn over open ground.",
              "discover": {"requires_known": ["stables"], "after": {"moved": 100}}},
    "boat": {"kind": "item", "station": "shipyard", "cost": {"wood": 6, "fiber": 3},
             "description": "Built at a shipyard. Carry it to cross rivers, lakes and the open sea.",
             "discover": {"requires_known": ["shipyard"], "after": {"gathered:fish": 10}}},
}
WRITING_RECIPES = {    # writing and libraries; climbing gear (asked for by the people of the realms)
    "library": {"kind": "building", "cost": {"wood": 12, "stone": 8}, "requires_known": ["hut"], "spacing": 8,
                "effects": {"library": True, "radius": 1},
                "description": "Shelves for books: shelve a book here and anyone next to the library can read it.",
                "discover": {"requires_known": ["hut"], "after": {"wrote": 1}}},
    "climbing_gear": {"kind": "item", "cost": {"fiber": 4, "stone": 2},     # (raw materials: a goal never waits on an item)
                      "description": "Twisted rope and stone spikes: climb faces up to 900 m, and climbing costs half the effort.",
                      "discover": {"requires_known": ["rope"], "after": {"climbed": 8}}},
}
GREAT_ITEMS = {"horse": {"properties": ["ridden"]},
               "climbing_gear": {"properties": ["climbing", "sturdy"]},
               "boat": {"travel": ["river", "ocean", "lake", "open sea"], "properties": ["buoyant", "sturdy"]}}
SHRINE = {"shrine": {"kind": "building", "cost": {"stone": 6, "essence": 2}, "spacing": 6,
                     "effects": {"spell_free": True, "radius": 2, "near": {"terrain": ["standing stones"], "within": 2}},
                     "description": "Within 2 tiles of standing stones. Spells cast within 2 tiles use nothing up.",
                     "discover": {"after": {"spell_cast": 3}}}}
GEO_HABITATS = {"deer": ["taiga", "alpine meadow", "tundra"], "rabbit": ["tundra", "desert"], "boar": ["taiga"],
                "wolf": ["taiga", "tundra", "alpine meadow"], "bear": ["taiga", "alpine meadow"]}
TERRAIN_ALL = {**TERRAIN, **GEO_TERRAIN}

RESOURCES = {
    "wood": {"regen_every": 8, "properties": ["fuel", "sturdy", "buoyant"]},
    "stone": {"regen_every": 0, "properties": ["hard", "heavy"]},
    "flint": {"regen_every": 0, "properties": ["hard", "sharp"]},
    "copper_ore": {"regen_every": 0, "properties": ["metal", "heavy"]},
    "obsidian": {"regen_every": 0, "properties": ["sharp", "hard", "glassy"]},
    "clay": {"regen_every": 0, "properties": ["moldable"]},
    "reeds": {"regen_every": 0, "properties": ["fibrous", "buoyant"]},
    "fiber": {"regen_every": 0, "properties": ["fibrous"]},
    "berries": {"food": True, "nutrition": 2, "regen_every": 5, "properties": ["edible"]},
    "roots": {"food": True, "nutrition": 2, "regen_every": 0, "properties": ["edible"]},
    "mushrooms": {"food": True, "nutrition": 3, "regen_every": 0, "properties": ["edible"]},
    "pale_caps": {"food": True, "nutrition": 1, "regen_every": 0, "properties": ["edible"],
                  "effects": {"health": -2}},
    "herbs": {"food": True, "nutrition": 1, "regen_every": 0, "properties": ["edible", "medicinal"],
              "effects": {"health": 1}},
    "meat": {"food": True, "nutrition": 5, "regen_every": 0, "properties": ["edible"]},
    "hide": {"regen_every": 0, "properties": ["flexible", "warm"]},
    "fish": {"food": True, "nutrition": 4, "regen_every": 4, "gather_from": "adjacent",
             "requires_tool": "fishing_rod", "properties": ["edible"]},
}

# ---------------------------------------------------------------- magic (--magic)

MAGIC_TERRAIN = {"L": {"name": "standing stones", "walkable": True, "buildable": False, "resources": {"essence": 3}}}
MAGIC_RESOURCES = {
    "essence": {"regen_every": 0, "properties": ["arcane"]},
    "glowcaps": {"food": True, "nutrition": 1, "regen_every": 0, "properties": ["arcane", "edible"]},
    "moonstone": {"regen_every": 0, "properties": ["arcane", "hard", "glassy"]},
}
MAGIC_ECOLOGY = {"essence": {"growth": 0.04, "spread": 0.0}, "glowcaps": {"growth": 0.1, "spread": 0.02, "seasons": ["autumn", "winter"]}}
SPELLS = {
    "mending": {"kind": "spell", "inventable": True, "cost": {}, "needs": {"arcane": 1, "medicinal": 1},
                "effects": {"heal": 2}, "description": "Heals 2 health, yours or someone's next to you."},
    "quickening": {"kind": "spell", "inventable": True, "cost": {}, "needs": {"arcane": 2, "edible": 1},
                   "effects": {"growth": {"berries": 2}, "radius": 1}, "description": "Berries spring up on the ground around you."},
    "beast_calming": {"kind": "spell", "inventable": True, "cost": {}, "needs": {"arcane": 1, "warm": 1},
                      "effects": {"calm": 40, "radius": 3}, "description": "Predators nearby keep their distance for a while."},
    "far_sight": {"kind": "spell", "inventable": True, "cost": {}, "needs": {"arcane": 2, "glassy": 1},
                  "effects": {"sight": 7}, "description": "Shows you the land for 7 tiles around."},
}

ANIMALS = {
    "deer": {"diet": "grazer", "habitat": ["grass", "forest", "scrub", "old forest"], "health": 3, "meat": 4,
             "hide": 1, "flees": 2, "herd": True, "lifespan": 500, "breed": 0.025, "capacity": 2, "start": 30,
             "dodge": 0.2},
    "rabbit": {"diet": "grazer", "habitat": ["grass", "scrub", "beach"], "health": 1, "meat": 1, "hide": 0,
               "flees": 1, "lifespan": 200, "breed": 0.03, "capacity": 2, "start": 40, "dodge": 0.35},
    "boar": {"diet": "grazer", "habitat": ["forest", "old forest", "marsh"], "health": 4, "meat": 5, "hide": 1,
             "flees": 0, "lifespan": 500, "breed": 0.012, "capacity": 1, "start": 12, "bold": 0.05, "attack": 1,
             "dodge": 0.1},
    "wolf": {"diet": "predator", "prey": ["deer", "rabbit"], "habitat": ["forest", "old forest", "hills", "grass", "scrub"],
             "health": 4, "meat": 2, "hide": 1, "lifespan": 600, "breed": 0.012, "capacity": 2, "start": 8,
             "attack": 2, "hunt_range": 4, "bold": 0.08, "hunger_every": 4, "max_satiety": 10, "catch": 0.45,
             "dodge": 0.3},
}

ECOLOGY = {
    "berries": {"growth": 0.12, "spread": 0.03, "seasons": ["spring", "summer", "autumn"]},
    "roots": {"growth": 0.1, "spread": 0.02},
    "mushrooms": {"growth": 0.15, "spread": 0.03, "seasons": ["autumn"]},
    "pale_caps": {"growth": 0.15, "spread": 0.03, "seasons": ["autumn"]},
    "herbs": {"growth": 0.08, "spread": 0.02, "seasons": ["spring", "summer"]},
    "fiber": {"growth": 0.08, "spread": 0.02},
    "reeds": {"growth": 0.1, "spread": 0.02},
    "fish": {"growth": 0.12, "spread": 0.05},
    "wood": {"growth": 0.04, "spread": 0.0},
}

INVENTIONS = {        # hidden until someone combines materials with the right qualities
    "raft": {"kind": "item", "inventable": True, "cost": {}, "needs": {"buoyant": 3, "fibrous": 1},
             "description": "Logs or reeds lashed together. Carry it to cross rivers and the sea."},
    "spear": {"kind": "item", "inventable": True, "cost": {}, "needs": {"sharp": 1, "sturdy": 1, "fibrous": 1},
              "description": "A sharp point bound to a shaft. Catches fish from the shore without a rod."},
    "canoe": {"kind": "item", "inventable": True, "cost": {}, "needs": {"buoyant": 3, "sharp": 1, "sturdy": 1},
              "requires_known": ["raft"],
              "description": "A hollowed log. Crosses water and doubles the fish you catch."},
    "copper_axe": {"kind": "item", "inventable": True, "cost": {}, "needs": {"metal": 2, "sturdy": 1},
                   "requires_known": ["fire"],
                   "description": "Smelted copper on a handle. Triples wood, doubles stone."},
    "bow": {"kind": "item", "inventable": True, "cost": {}, "needs": {"flexible": 1, "sturdy": 1, "fibrous": 1},
            "description": "Bent wood and a gut string. Hunting is far more likely to succeed."},
    "granary": {"kind": "building", "inventable": True, "cost": {}, "needs": {"moldable": 4, "sturdy": 2},
                "spacing": 3, "effects": {"owner_capacity": 10},
                "description": "Clay store. Its owner can carry 10 more things."},
}

NEW_RECIPES = {
    "flint_knife": {"kind": "item", "cost": {"flint": 1, "wood": 1},
                    "description": "Cuts fiber and reeds twice as fast."},
    "rope": {"kind": "item", "cost": {"fiber": 3}, "description": "Twisted fiber, strong enough to tie things together."},
}
NEW_ITEMS = {
    "flint_knife": {"gather_bonus": {"fiber": 2, "reeds": 2}, "properties": ["sharp"]},
    "rope": {"properties": ["fibrous", "sturdy"]},
    "raft": {"travel": ["river", "ocean"], "properties": ["buoyant"]},
    "spear": {"enables": ["fish"], "properties": ["sharp", "sturdy"], "hunt_bonus": 0.3},
    "bow": {"properties": ["sturdy"], "hunt_bonus": 0.45},
    "canoe": {"travel": ["river", "ocean"], "gather_bonus": {"fish": 2}, "properties": ["buoyant", "sturdy"]},
    "copper_axe": {"gather_bonus": {"wood": 3, "stone": 2}, "properties": ["sharp", "metal", "sturdy"], "hunt_bonus": 0.2},
}
# L6: the bronze and iron ages, and medicine (gen --ages): each tier discovered from the one before
AGES_RECIPES = {
    "bronze": {"kind": "item", "station": "smelter", "cost": {"copper": 1, "tin": 1}, "makes": 1,
               "description": "Smelt copper with tin into bronze, harder than either.",
               "discover": {"requires_known": ["copper"], "after": {"gathered:tin": 2}}},
    "bronze_axe": {"kind": "item", "cost": {"bronze": 2, "wood": 1},
                   "description": "A bronze head on a handle: four times the wood, three times the stone and ore.",
                   "discover": {"requires_known": ["bronze"], "after": {"crafted:bronze": 1}}},
    "wrought_iron": {"kind": "item", "station": "smelter", "cost": {"iron": 2, "charcoal": 3}, "makes": 1,
                     "description": "Iron worked hot with charcoal: tougher than bronze.",
                     "discover": {"requires_known": ["bronze_axe"], "after": {"gathered:iron": 2}}},
    "iron_axe": {"kind": "item", "cost": {"wrought_iron": 2, "wood": 1},
                 "description": "An iron head: five times the wood, four times the stone and ore.",
                 "discover": {"requires_known": ["wrought_iron"], "after": {"crafted:wrought_iron": 1}}},
    "cart": {"kind": "item", "station": "workbench", "cost": {"planks": 4, "rope": 2},
             "description": "Planks on wheels: carry 10 more things while you have it.",
             "discover": {"requires_known": ["planks"], "after": {"crafted:planks": 2}}},
    "sailboat": {"kind": "item", "station": "shipyard", "cost": {"boat": 1, "cloth": 3, "rope": 2},
                 "description": "A boat with a sail: two tiles a turn over water, to reach far shores.",
                 "discover": {"requires_known": ["boat", "cloth"], "after": {"crafted:boat": 1}}},
    "bronze_sword": {"kind": "item", "station": "smithy", "cost": {"bronze": 3, "leather": 1},
                     "description": "A bronze blade with a leather grip: a weapon, best held ready.",
                     "discover": {"requires_known": ["bronze_axe"], "after": {"crafted:bronze_axe": 1}}},
    "iron_sword": {"kind": "item", "station": "smithy", "cost": {"wrought_iron": 3, "leather": 1},
                   "description": "An iron blade: the best weapon there is, best held ready.",
                   "discover": {"requires_known": ["iron_axe"], "after": {"crafted:iron_axe": 1}}},
    "shield": {"kind": "item", "station": "workbench", "cost": {"planks": 3, "leather": 1},
               "description": "Planks bound with leather: held in the off hand, beasts wound you 2 less.",
               "discover": {"requires_known": ["planks"], "after": {"crafted:planks": 2, "hunted": 2}}},
    "poultice": {"kind": "item", "cost": {"herbs": 2, "cloth": 1}, "makes": 2,
                 "description": "Herbs bound in cloth: use one (eat) to heal 3.",
                 "discover": {"requires_known": ["cloth"], "after": {"gathered:herbs": 6}}},
}
AGES_ITEMS = {
    "bronze": {"properties": ["metal", "sturdy"]},
    "bronze_axe": {"gather_bonus": {"wood": 4, "stone": 3, "copper_ore": 2, "tin": 2, "iron": 2},
                   "properties": ["sharp", "metal", "sturdy"], "hunt_bonus": 0.3},
    "wrought_iron": {"properties": ["metal", "sturdy"]},
    "iron_axe": {"gather_bonus": {"wood": 5, "stone": 4, "copper_ore": 3, "tin": 3, "iron": 3},
                 "properties": ["sharp", "metal", "sturdy"], "hunt_bonus": 0.4},
    "poultice": {"heal": 3},
    "bronze_sword": {"properties": ["sharp", "metal"], "hunt_bonus": 0.45},
    "iron_sword": {"properties": ["sharp", "metal"], "hunt_bonus": 0.55},
    "shield": {"properties": ["sturdy"], "guards": 2},
    "cart": {"carry": 10, "properties": ["sturdy"]},
    "sailboat": {"travel": ["river", "ocean", "lake", "open sea"], "properties": ["buoyant", "sturdy", "sailing"]},
}
SPACING = {"market": 5, "storehouse": 3, "fire": 2}
STARTING_RECIPES = ("stone_axe", "fishing_rod", "fire", "flint_knife", "basket", "rope")


# ---------------------------------------------------------------- noise

def _value_noise(rng: random.Random, width: int, height: int, octaves: int = 4) -> dict:
    """Layered value noise in [0, 1] over the map, smooth at large scales and detailed at small ones."""
    out = {(x, y): 0.0 for y in range(height) for x in range(width)}
    total = 0.0
    for o in range(octaves):
        cells = 2 ** (o + 1)
        amp = 0.5 ** o
        lattice = {(i, j): rng.random() for i in range(cells + 2) for j in range(cells + 2)}
        for (x, y) in out:
            fx, fy = x / max(1, width - 1) * cells, y / max(1, height - 1) * cells
            i, j = int(fx), int(fy)
            tx, ty = fx - i, fy - j
            tx, ty = tx * tx * (3 - 2 * tx), ty * ty * (3 - 2 * ty)        # smoothstep
            a = lattice[(i, j)] * (1 - tx) + lattice[(i + 1, j)] * tx
            b = lattice[(i, j + 1)] * (1 - tx) + lattice[(i + 1, j + 1)] * tx
            out[(x, y)] += amp * (a * (1 - ty) + b * ty)
        total += amp
    return {p: v / total for p, v in out.items()}


def _shape_land(elev: dict, width: int, height: int) -> dict:
    """Lower the edges so the land forms a continent surrounded by sea."""
    cx, cy = (width - 1) / 2, (height - 1) / 2
    return {(x, y): v * 0.7 + 0.5 - 0.6 * math.hypot((x - cx) / (width / 2), (y - cy) / (height / 2)) ** 2
            for (x, y), v in elev.items()}


def _ranks(values: dict, among=None) -> dict:
    """Each value's percentile (0..1) among `among` (default: all)."""
    keys = sorted(among if among is not None else values, key=lambda p: (values[p], p))
    n = max(1, len(keys) - 1)
    return {p: i / n for i, p in enumerate(keys)}


# ---------------------------------------------------------------- the map

SEA_SHARE, HILL_SHARE, PEAK_SHARE = 0.38, 0.16, 0.04


def _biomes(elev: dict, moist: dict, rng: random.Random, grid, width: int, height: int, islands: int) -> tuple[dict, dict]:
    """Returns (symbols, elevation 0..1 with sea level at 0). Shares are percentiles, so every map
    has a similar mix whatever the noise."""
    er = _ranks(elev)
    land = {p for p, r in er.items() if r >= SEA_SHARE}
    # Islands: small blobs in open water, well away from the coast.
    open_sea = [p for p in elev if p not in land and all(q not in land for q in grid.within(p, 3, width, height))
                and 1 <= p[0] < width - 1 and 1 <= p[1] < height - 1]
    rng.shuffle(open_sea)
    made = 0
    isles: set = set()
    for c in open_sea:
        if made >= islands:
            break
        if any(q in land for q in grid.within(c, 3, width, height)):
            continue
        blob = [q for q in grid.within(c, 1, width, height) if rng.random() < 0.8] + [c]
        land.update(blob)
        isles.update(blob)
        for q in blob:
            elev[q] = max(elev[q], 0.0)
        made += 1
    lr = _ranks(elev, land)
    mr = _ranks(moist, land)
    sym = {}
    for p in elev:
        if p not in land:
            sym[p] = "~"
            continue
        e, m = lr[p], mr[p]
        if p in isles:
            sym[p] = "I"
        elif e >= 1 - PEAK_SHARE:
            sym[p] = "P"
        elif e >= 1 - HILL_SHARE - PEAK_SHARE:
            sym[p] = "C" if rng.random() < 0.18 else "H"
        elif m > 0.86 and e < 0.35:
            sym[p] = "M"
        elif m > 0.8:
            sym[p] = "O"
        elif m > 0.52:
            sym[p] = "F" if rng.random() < 0.8 else "G"
        elif m < 0.16:
            sym[p] = "D"
        else:
            sym[p] = "G"
    for p, s in list(sym.items()):                           # beaches where land meets the sea
        if s in "GDF" and any(sym.get(q) == "~" for q in grid.neighbors(p)) and rng.random() < 0.6:
            sym[p] = "s"
    height01 = {p: (lr[p] if p in land else 0.0) for p in elev}
    return sym, height01


def _rivers(sym: dict, elev: dict, rng: random.Random, grid, count: int, ford_every: int = 4) -> list[list]:
    sources = [p for p, s in sym.items() if s in "HC" and any(sym.get(q) not in ("H", "C", "P", None)
                                                            for q in grid.neighbors(p))]
    rng.shuffle(sources)
    rivers = []
    for src in sources[:count * 3]:
        if len(rivers) >= count:
            break
        path, cur, seen = [], src, {src}
        while True:
            nbrs = [q for q in grid.neighbors(cur) if q in sym and q not in seen and sym[q] != "P"]
            if not nbrs:
                break
            nxt = min(nbrs, key=lambda q: (elev[q] + rng.uniform(0, 0.02), q))
            if sym[nxt] in ("~", "r"):
                path.append(nxt)
                break
            path.append(nxt)
            seen.add(nxt)
            cur = nxt
            if len(path) > 60:
                break
        if len(path) >= 4 and sym.get(path[-1]) in ("~", "r"):
            rivers.append(path[:-1])
    for path in rivers:
        for i, p in enumerate(path):
            if sym[p] in ("~", "r"):
                continue
            sym[p] = "=" if i % ford_every == ford_every - 1 else "r"
            for q in grid.neighbors(p):                       # river banks: marsh and clay
                if sym.get(q) in ("G", "D") and rng.random() < 0.25:
                    sym[q] = "M"
    return rivers


def _components(walk: set, grid) -> list[set]:
    comps, seen = [], set()
    for start in sorted(walk):
        if start in seen:
            continue
        comp, queue = {start}, deque([start])
        while queue:
            p = queue.popleft()
            for q in grid.neighbors(p):
                if q in walk and q not in comp:
                    comp.add(q)
                    queue.append(q)
        seen |= comp
        comps.append(comp)
    return sorted(comps, key=len, reverse=True)


# Materials with innate properties, weather and fire (M15). Real-world priors: wood and reeds burn,
# stone and clay don't; stone is strong but cold, reeds are warm but flimsy.
MATERIALS = {
    "wood": {"flammability": 0.6, "strength": 4, "insulation": 1.0, "density": 0.6},
    "stone": {"flammability": 0.0, "strength": 10, "insulation": 0.7, "density": 2.6},
    "clay": {"flammability": 0.0, "strength": 6, "insulation": 1.0, "density": 1.8},
    "reeds": {"flammability": 0.9, "strength": 2, "insulation": 1.3, "density": 0.3},
    "fiber": {"flammability": 0.9, "strength": 1, "insulation": 1.3, "density": 0.3},
}
BUILDING_MATERIALS = {
    "hut": ["wood", "stone", "clay", "reeds"],
    "storehouse": ["wood", "stone", "clay"],
    "market": ["wood", "stone"],
    "farm": ["wood", "reeds"],
}


# Parts (M17): a material in a shape. "from" lists the materials (and units) a shape can be made of.
SHAPES = {
    "log": {"from": {"wood": 2}, "fits": ["ground", "edge", "top"]},
    "block": {"from": {"stone": 2, "clay": 2}, "fits": ["ground", "edge"]},
    "panel": {"from": {"wood": 2, "reeds": 3}, "fits": ["edge", "top"]},
    "thatch": {"from": {"reeds": 2, "fiber": 2}, "fits": ["ground", "top"]},
    "cord": {"from": {"fiber": 2, "reeds": 2}, "fits": []},
    "lump": {"from": {"clay": 1}, "fits": ["ground", "edge"]},
}


def add_parts(spec: dict) -> dict:
    """Let people shape materials into parts and place them in tile slots (alongside buildings)."""
    have = set(spec["resources"])
    shapes = {}
    for name, cfg in SHAPES.items():
        src = {m: n for m, n in cfg["from"].items() if m in have}
        if src:
            shapes[name] = {"from": src, "fits": list(cfg["fits"])}
    spec["parts"] = {"shapes": shapes, "top_needs_edges": 2}
    return spec


# The build grid (M29): Valheim-style pieces in up to 4 storeys. "from": the materials a piece can be
# made of (units each); "fits": the slots it goes in. Support losses per material: "up" when held from
# below, "side" when held from beside. Stone stacks well but can't span; wood spans; reeds hold little.
GRID_SHAPES = {
    "post": {"from": {"wood": 2, "stone": 3}, "fits": ["centre"]},
    "floor": {"from": {"wood": 3, "stone": 4, "reeds": 3, "clay": 3}, "fits": ["floor"]},
    "wall": {"from": {"wood": 3, "stone": 4, "clay": 3, "reeds": 3}, "fits": ["wall"]},
    "door": {"from": {"wood": 3, "reeds": 3}, "fits": ["wall"]},
    "roof": {"from": {"reeds": 3, "wood": 3, "fiber": 4, "stone": 5}, "fits": ["roof"]},
    "stairs": {"from": {"wood": 4, "stone": 5}, "fits": ["centre"]},
    "hearth": {"from": {"stone": 4, "clay": 4}, "fits": ["centre"]},
    "bed": {"from": {"fiber": 3, "reeds": 3, "hide": 2}, "fits": ["centre"]},
    "chest": {"from": {"wood": 4}, "fits": ["centre"]},
}
SUPPORT = {
    "wood": {"up": 0.1, "side": 0.2}, "stone": {"up": 0.05, "side": 0.45}, "clay": {"up": 0.15, "side": 0.35},
    "reeds": {"up": 0.35, "side": 0.45}, "fiber": {"up": 0.4, "side": 0.5}, "hide": {"up": 0.4, "side": 0.5},
}


# Stations and processing chains (M31). Refined materials are resources nobody gathers: they're crafted.
STATIONS = {
    "workbench": {"from": {"wood": 4}, "fits": ["centre"]},
    "kiln": {"from": {"clay": 6, "stone": 6}, "fits": ["centre"]},
    "rack": {"from": {"wood": 3}, "fits": ["centre"]},
    "smelter": {"from": {"stone": 8}, "fits": ["centre"]},
    "loom": {"from": {"wood": 4}, "fits": ["centre"]},
}
REFINED = {   # name -> resource properties, material row, support losses
    "planks": (["fuel", "sturdy", "buoyant"], {"flammability": 0.6, "strength": 6, "insulation": 1.0, "density": 0.5},
               {"up": 0.08, "side": 0.12}),
    "charcoal": (["fuel"], None, None),
    "bricks": (["hard", "heavy"], {"flammability": 0.0, "strength": 9, "insulation": 1.2, "density": 1.9},
               {"up": 0.05, "side": 0.3}),
    "leather": (["sturdy", "fibrous"], {"flammability": 0.4, "strength": 3, "insulation": 1.4, "density": 0.9},
                {"up": 0.35, "side": 0.45}),
    "cloth": (["fibrous", "soft"], {"flammability": 0.8, "strength": 1, "insulation": 1.5, "density": 0.4},
              {"up": 0.4, "side": 0.5}),
    "copper": (["metal", "hard"], None, None),
}
CHAINS = {   # recipe -> station, cost, how many it makes, how people come to know it
    "planks": {"station": "workbench", "cost": {"wood": 2}, "makes": 3,
               "description": "Saw wood into planks: they span further than logs.",
               "discover": {"after": {"gathered:wood": 20}}},
    "charcoal": {"station": "fire", "cost": {"wood": 3}, "makes": 2,
                 "description": "Burn wood slowly into charcoal, a hot fuel for kilns and smelting.",
                 "discover": {"after": {"gathered:wood": 30}}},
    "bricks": {"station": "kiln", "cost": {"clay": 2, "charcoal": 1}, "makes": 3,
               "description": "Fire clay into bricks: strong, warm, and they don't burn.",
               "discover": {"requires_known": ["charcoal"], "after": {"gathered:clay": 6}}},
    "leather": {"station": "rack", "cost": {"hide": 1}, "makes": 1,
                "description": "Dry and work a hide into leather for warm beds.",
                "discover": {"after": {"hunted": 2}}},
    "cloth": {"station": "loom", "cost": {"fiber": 3}, "makes": 1,
              "description": "Weave fibre into cloth.", "discover": {"after": {"gathered:fiber": 15}}},
    "copper": {"station": "smelter", "cost": {"copper_ore": 2, "charcoal": 2}, "makes": 1,
               "description": "Smelt copper ore with charcoal into copper.",
               "discover": {"requires_known": ["charcoal"], "after": {"gathered:copper_ore": 4}}},
}
REFINED_PIECES = {   # what refined materials can be made into (units each)
    "planks": {"floor": 3, "wall": 3, "door": 3, "roof": 3, "chest": 3, "stairs": 4, "post": 2},
    "bricks": {"wall": 4, "floor": 4, "hearth": 3, "post": 3},
    "leather": {"bed": 2},
    "cloth": {"bed": 2},
}


def add_stations(spec: dict) -> dict:
    """Stations, refined materials and the chains between them (needs the build grid)."""
    have = set(spec["resources"])
    for name, (props, mat, loss) in REFINED.items():
        spec["resources"].setdefault(name, {"regen_every": 0, "properties": props})
        if mat and "materials" in spec:
            spec["materials"].setdefault(name, dict(mat))
        if loss:
            spec["parts"]["support"].setdefault(name, dict(loss))
    shapes = spec["parts"]["shapes"]
    for name, cfg in STATIONS.items():
        src = {m: n for m, n in cfg["from"].items() if m in have}
        if src:
            shapes[name] = {"from": src, "fits": list(cfg["fits"])}
    for material, pieces in REFINED_PIECES.items():
        for piece, n in pieces.items():
            if piece in shapes:
                shapes[piece]["from"][material] = n
    for name, cfg in CHAINS.items():
        if all(m in spec["resources"] for m in cfg["cost"]):
            spec["recipes"][name] = {"kind": "item", **{k: v for k, v in cfg.items()}}
    return spec


def add_build(spec: dict, levels: int = 4) -> dict:
    """The build grid: pieces from the shapes above in up to `levels` storeys (replaces M17 parts)."""
    have = set(spec["resources"])
    shapes = {}
    for name, cfg in GRID_SHAPES.items():
        src = {m: n for m, n in cfg["from"].items() if m in have}
        if src:
            shapes[name] = {"from": src, "fits": list(cfg["fits"])}
    spec["parts"] = {"levels": levels, "shapes": shapes,
                     "support": {m: dict(v) for m, v in SUPPORT.items() if m in have}}
    spec["climate"] = {"cold": {}, "soak": {}}     # M30: winter nights hurt the unsheltered; rain soaks
    return add_stations(spec)


def add_fire(spec: dict) -> dict:
    """Give a world the material table, weather and fire, and let its buildings take a material."""
    spec["materials"] = {k: dict(v) for k, v in MATERIALS.items() if k in spec["resources"]}
    spec["weather"] = {}
    spec["fire"] = {}
    for name, opts in BUILDING_MATERIALS.items():
        r = spec["recipes"].get(name)
        if r and "wood" in r.get("cost", {}):
            opts = [m for m in opts if m in spec["materials"]]
            spec["recipes"][name] = {**r, "material": {"slot": "wood", "options": opts}}
    return spec


BASE_AREA = 32 * 24        # the size the defaults were tuned on; bigger maps scale rivers, islands, animals


def generate(seed: int = 1, width: int = 32, height: int = 24, founders: int = 12, rivers: int | None = None,
             islands: int | None = None, name: str | None = None, life: dict | None = None, animals: bool = True,
             magic: bool = False, fire: bool = False, parts: bool = False, bands: int = 1,
             build: bool = False, lifecycle: bool = True, animal_scale: float = 1.0, chunked: bool = False,
             dormant: bool = False, geo: bool = False, shape: str = "plates", hunger: bool = True,
             create: bool = False, active_margin: int = 1, arcana: bool = False, peoples: bool = False,
             day_length: int | None = None, society: bool = False, ages: bool = False, longrun: bool = False, tech: bool = False, tech_scale: float = 1.0, day: bool = False, minutes_per_turn: int = 15,
             strongholds: bool = False, commons: bool = False, villages: bool = False) -> dict:
    """bands > 1 places that many founding bands (each of `founders` people) in camps far apart."""
    rng = random.Random(seed)
    ratio = width * height / BASE_AREA
    rivers = round(3 * ratio ** 0.75) if rivers is None else rivers
    islands = round(3 * ratio ** 0.75) if islands is None else islands
    grid = get_grid("hex")
    base = json.loads(TEMPLATE.read_text())
    chunk_params = None
    chunked = chunked or geo                      # T1: geography is always chunked
    if chunked:                                   # W2: terrain is a pure function of the seed, chunk by chunk
        from civsim.world import chunkgen
        if geo:
            from civsim.world import geo as geography
            chunk_params = geography.build(seed, width, height, shape)
        else:
            chunk_params = chunkgen.params(seed, width, height)
        trows, erows = chunkgen.rows(chunk_params)
        sym = {(x, y): trows[y][x] for y in range(height) for x in range(width)}
        elev = {(x, y): int(erows[y][x]) / 9 for y in range(height) for x in range(width)}
        walk = {p for p, s_ in sym.items() if TERRAIN_ALL[s_]["walkable"]}
        comps = _components(walk, grid)
        main = comps[0] if comps else set()
        camp_land = sorted(p for p in main if sym[p] == "G")
        if len(camp_land) < 4 * founders * bands or not {"F", "H"} <= {sym[p] for p in main}:
            raise ValueError("no playable map from this seed; try another")
    for _ in range(0 if chunked else 30):
        raw = _shape_land(_value_noise(rng, width, height), width, height)
        moist = _value_noise(rng, width, height, octaves=3)
        sym, elev = _biomes(raw, moist, rng, grid, width, height, islands)
        _rivers(sym, elev, rng, grid, rivers)
        walk = {p for p, s in sym.items() if TERRAIN[s]["walkable"]}
        comps = _components(walk, grid)
        main = comps[0] if comps else set()
        camp_land = sorted(p for p in main if sym[p] == "G")
        kinds = {sym[p] for p in main}
        if len(camp_land) >= 4 * founders * bands and {"F", "H"} <= kinds and len(main) >= 0.3 * width * height:
            break
    else:
        if not chunked:
            raise ValueError("no playable map came out; try another seed or a bigger size")

    # Camp: where a band would settle. Mostly food within walking distance, then varied surroundings.
    edible = {k for k, r in RESOURCES.items() if r.get("food") and not r.get("effects", {}).get("health", 0) < 0
              and not r.get("requires_tool")}

    def appeal(p):
        near = [q for q in grid.within(p, 4, width, height) if q in main]
        food = sum(n for q in near for k, n in TERRAIN.get(sym[q], {"resources": {}})["resources"].items() if k in edible)
        return food + 3 * len({sym[q] for q in grid.within(p, 3, width, height)}) + rng.random()
    if bands <= 1:
        centres = [max(camp_land, key=appeal)]
    else:                                         # good spots, far apart: one per band
        ranked = sorted(camp_land, key=appeal, reverse=True)
        sep = max(8, min(width, height) // 3)
        while True:                               # far apart; closer only if they don't all fit (R4: many bands)
            centres = []
            for p in ranked:
                if all(grid.distance(p, c) >= sep for c in centres):
                    centres.append(p)
                    if len(centres) == bands:
                        break
            if len(centres) == bands or sep <= 8:
                break
            sep = max(8, int(sep * 0.8))
        if len(centres) < bands:
            raise ValueError(f"room for only {len(centres)} bands on this map; try fewer or a bigger map")
    total = founders * len(centres)
    people, buildings, used = [], [], set()
    for b, centre in enumerate(centres):
        near = [p for p in sorted(camp_land, key=lambda p: (grid.distance(centre, p), p)) if p not in used]
        camp = near[:founders]
        used.update(camp)
        band = []
        for pos in camp:
            i = len(people)
            g = G.clamp({**G.random_genome(rng, 0.5), "hue": i / total})
            person = {"id": f"p{i}", "name": _name(rng, {p["name"] for p in people}), "pos": list(pos),
                      "traits": G.describe(g), "genome": g, "inventory": {},
                      "known_recipes": ["hut", STARTING_RECIPES[i % len(STARTING_RECIPES)]],
                      "age": int((100 + rng.randrange(0, 60)) / g["metabolism"]) + 1}
            if len(centres) > 1:
                person["band"] = b
            people.append(person)
            band.append(person)
        for p in band:                                   # a founding band: they know and trust each other
            p["acquaintances"] = {o["id"]: 0.75 for o in band if o is not p}
        # A starting camp: a hut and a fire on open grass at the centre.
        taken = {tuple(x["pos"]) for x in buildings}
        spots = [p for p in sorted(camp_land, key=lambda p: (grid.distance(centre, p), p))
                 if sym[p] == "G" and p not in taken]
        buildings += [{"type": "hut", "pos": list(spots[0]), "owner": band[0]["id"]},
                      {"type": "fire", "pos": list(spots[1]), "owner": band[1 % len(band)]["id"]}]

    if peoples and len(centres) > 1:              # R2: each band a people, shaped by the land round its camp
        people_of = _peoples(centres, sym, grid, width, height)
    changed: dict = {}
    if magic:                                     # a few standing stones, away from the camp
        stones = [p for p in sorted(main) if sym[p] in "GHD" and all(grid.distance(p, c) >= 6 for c in centres)]
        rng.shuffle(stones)
        magic_stones = stones[:4]
        for p in stones[:4]:
            sym[p] = "L"
            changed[f"{p[0]},{p[1]}"] = {"terrain": "L"}

    rows = ["".join(sym[(x, y)] for x in range(width)) for y in range(height)]
    elev_rows = ["".join("0" if sym[(x, y)] in "~" else str(max(1, min(9, 1 + int(elev[(x, y)] * 8.99))))
                         for x in range(width)) for y in range(height)]
    terrain, resources, ecology_spec = dict(TERRAIN), dict(RESOURCES), dict(ECOLOGY)
    if geo:
        terrain.update(GEO_TERRAIN)
        # T4: mountains are an undertaking, not a wall: peaks and glaciers can be climbed (cliffs still stop you)
        terrain["P"] = {**terrain["P"], "walkable": True}
        terrain["K"] = {**terrain["K"], "walkable": True}
    recipes = {**{n: ({**r, "spacing": SPACING[n]} if n in SPACING else r) for n, r in base["recipes"].items()},
               **NEW_RECIPES, **INVENTIONS}
    if magic:
        terrain.update(MAGIC_TERRAIN)
        terrain["O"] = {**terrain["O"], "resources": {**terrain["O"]["resources"], "glowcaps": 1}}
        terrain["C"] = {**terrain["C"], "resources": {**terrain["C"]["resources"], "moonstone": 1}}
        resources.update(MAGIC_RESOURCES)
        ecology_spec.update(MAGIC_ECOLOGY)
        recipes.update(SPELLS)
    spec = {
        "name": name or f"frontier-{seed}", "grid": "hex", "seed": seed, "day_length": day_length or base.get("day_length", 10),
        "map": rows, "elevation": elev_rows, "terrain": terrain,
        "resources": resources, "recipes": recipes,
        "items": {**base["items"], **NEW_ITEMS}, "body": base["body"],
        "ecology": ecology_spec, "seasons": {"days_per_season": 3, "amplitude": 0.5},
        # always a copy: worlds fill defaults into their animal table, which must not leak into later maps
        **({"animals": {k: {**json.loads(json.dumps(v)),
                            **({"start": max(1, round(v["start"] * ratio * animal_scale))}
                               if ratio * animal_scale != 1 else {})}
                        for k, v in ANIMALS.items()}} if animals else {}),
        **({"magic": True} if magic else {}),
        **({"geo": True} if geo else {}),
        "life": {"lifespan": 900, "mutation_sigma": 0.12, "min_satiety": 5, "apprentice_rate": 0.01,
                 **(life or {})},
        "people": people, "buildings": buildings,
    }
    if geo and "animals" in spec:                 # T3: animals live in the new biomes too
        for k, extra in GEO_HABITATS.items():
            if k in spec["animals"]:
                spec["animals"][k]["habitat"] = spec["animals"][k]["habitat"] + extra
    if day_length and "life" in spec:              # L4: lives in days, so they keep their length (10-turn days)
        L = spec["life"]
        spec["life"] = {**L, "in_days": True, "lifespan": L.get("lifespan", 700) / 10,
                        "adult_age": L.get("adult_age", 100) / 10, "cooldown": L.get("cooldown", 60) / 10}
    if longrun:                                   # L1: keep only so much history (for runs of months)
        spec["history"] = {"offers": 500, "art_days": 120, "ruin_days": 40}
    if society:                                   # L5: inheritance, standing and leaders, customs
        spec["society"] = {"inherit": True, "leaders": True, "customs": True, "relations": True, "market": True}
        if "life" in spec:                        # children grow up knowing some of their parents' recipes
            spec["life"] = {**spec["life"], "upbringing": 3}
        spec["news"] = {"keep": 40, "read": 5, "days": 8, "notices": True}   # N2: boards in settlements; B3: notices
    if not lifecycle:                             # no births, ageing or old-age deaths: a fixed cast
        spec.pop("life", None)
    if chunked:                                   # the map lives in the seed; only changes are stored
        spec.pop("map")
        spec.pop("elevation")
        spec["chunks"] = chunk_params
        if dormant:                               # W3: chunks nobody is near go to sleep
            spec["chunks"].update(active_margin=active_margin, dormant_after=20, lazy=True)   # W5: sleeping chunks drop their tiles
        spec["delta"] = changed
    if create:                                    # K1-K4: open crafting, tinkering, monuments, art
        spec["designs"] = True
        spec["monuments"] = True
        from civsim.world.monuments import BLUEPRINTS
        for bp, b in BLUEPRINTS.items():
            spec["recipes"][bp] = {"kind": "monument", "cost": {}, "effects": dict(b["effects"]),
                                   "description": b["description"]}
    if not hunger:                                # K0: hunger paused, to see what people make with the time
        spec["body"] = {**spec["body"], "hunger": False}
    if geo:                                       # B1-B3: buildings with uses, bridges, roads, settlements
        spec["recipes"].update(json.loads(json.dumps(WORKS_RECIPES)))
        spec["recipes"].update(json.loads(json.dumps({**GREAT_WORKS, **GREAT_RECIPES})))      # G2
        if create:                                # books, libraries, climbing gear and summits (creative worlds)
            spec["recipes"].update(json.loads(json.dumps(WRITING_RECIPES)))
            spec["writing"] = True
        for name, it in GREAT_ITEMS.items():
            spec["items"].setdefault(name, json.loads(json.dumps(it)))
        if magic:
            spec["recipes"].update(json.loads(json.dumps(SHRINE)))
        spec["works"] = True
    if geo:                                       # T6: the world's remarkable places
        from civsim.world import landmarks
        map_rows = ["".join(sym[(x, y)] for x in range(width)) for y in range(height)]
        spec["landmarks"] = landmarks.pick(chunk_params, map_rows, grid)
        from civsim.world import caves, geo as geography     # T7: a world below
        names = {s_: t["name"] for s_, t in spec["terrain"].items()}
        spec["caves"] = caves.generate(seed, map_rows, names, width, height, grid,
                                       lambda p: geography.height_m(chunk_params, p[0], p[1]))
        mouths = [{"kind": "cave mouth", "pos": list(m), "size": s["size"], "wonder": 0.5}
                  for s in spec["caves"]["systems"] for m in s["mouths"]]
        for k, w_ in enumerate(mouths + spec["caves"].pop("wonders"), len(spec["landmarks"]) + 1):
            spec["landmarks"].append({**w_, "id": f"lm{k}"})
        spec["resources"].update(json.loads(json.dumps(caves.CAVE_RESOURCES)))
        spec["recipes"].update(json.loads(json.dumps(caves.TORCH)))
        if peoples and len(centres) > 1:          # R2-R3: peoples; ruins and roads of an older age
            add_peoples(spec, people_of)
            add_ruins(spec, seed, centres, grid, width, height, map_rows, names)
        if arcana:                                # A1-A5: lodes, talent, places of power
            add_arcana(spec, seed, magic_stones if magic else [])
            if peoples and spec.get("peoples"):
                spec["arcana"]["leaning"] = {b: p["lode"] for b, p in spec["peoples"].items()}
                _hoards(spec, seed)
        if strongholds:                           # castles, keeps, watchtowers, dungeons standing from the start
            add_strongholds(spec, seed, centres, grid, width, height, map_rows, names)
    if fire:
        add_fire(spec)
    if parts:
        add_parts(spec)
    if build:
        add_build(spec)
    if ages and "copper" in spec.get("recipes", {}) and {"tin", "iron"} <= set(spec.get("resources", {})):
        spec["recipes"].update(json.loads(json.dumps(AGES_RECIPES)))      # L6: bronze, iron, medicine (needs
        spec.setdefault("items", {}).update(json.loads(json.dumps(AGES_ITEMS)))   # the M31 chains and cave ores)
        spec["equip"] = True                                              # B2: swords and shields are held
    if tech:                                                              # T1-T4: ideas, eras, what they open
        from civsim.world.tech import add_tech
        add_tech(spec, insight_scale=tech_scale)
    if day:                                                               # C1-C7: real days (docs/day-plan.md)
        from civsim.world.day import add_day
        add_day(spec, minutes_per_turn)
    if commons:                                                           # B2: shared stocks that can collapse
        spec["commons"] = {"resources": [r for r in ("fish", "wood") if r in spec["resources"]],
                           "growth": 0.3, "collapse": 0.2, "min_tiles": 3, "max_tiles": 80}
    if villages and spec.get("works"):                                    # daughter villages from crowded homes
        spec["villages"] = {"crowd": 20, "near": 10, "far": 24, "gap_days": 8}
        if (spec.get("parts") or {}).get("levels"):
            spec["parts"]["decay_days"] = 10                              # walls nobody roofed fall down
    return spec


PEOPLES = {     # R2: what the land round a camp makes of a people
    "forest folk": {"land": ("forest", "old forest", "taiga"), "knows": ("stone_axe", "basket"), "lode": "copper",
                    "character": "quiet, patient people of the deep woods who keep the old ways"},
    "hill folk": {"land": ("hills", "copper hills"), "knows": ("stone_axe", "flint_knife"), "lode": "iron",
                  "character": "stubborn, fair-dealing people of the hills, good with stone"},
    "river folk": {"land": ("river", "lake", "marsh", "ford"), "knows": ("fishing_rod", "basket"), "lode": "silver",
                   "character": "open-handed traders and fishers who live by the water"},
    "mountain delvers": {"land": ("peaks", "glacier", "alpine meadow"), "knows": ("stone_axe", "rope"), "lode": "tin",
                         "character": "curious, tireless people of the high places and the deep caves"},
    "coast folk": {"land": ("ocean", "beach", "open sea"), "knows": ("fishing_rod", "rope"), "lode": "gold",
                   "character": "restless sea-wanderers, generous to strangers"},
    "steppe riders": {"land": ("grass", "scrub", "desert", "tundra"), "knows": ("flint_knife", "rope"), "lode": "ember",
                      "character": "free, far-roaming people of the open plains"},
}


def _peoples(centres, sym, grid, width, height) -> list:
    """Which people each band is: the kind whose land is most of what's around its camp (each kind once while
    there are kinds left)."""
    names = {s: t["name"] for s, t in TERRAIN_ALL.items()}
    scores = []
    for c in centres:
        around = [names.get(sym[p], "") for p in grid.within(c, 10, width, height) if p in sym]
        n = max(1, len(around))
        scores.append({k: sum(1 for t in around if t in v["land"]) / n for k, v in PEOPLES.items()})
    out, taken = [None] * len(centres), []
    for b in sorted(range(len(centres)), key=lambda b: -max(scores[b].values())):
        free = [k for k in PEOPLES if k not in taken] or list(PEOPLES)
        kind = max(free, key=lambda k: (scores[b][k], k))
        out[b] = kind
        taken.append(kind)
    return out


def add_peoples(spec: dict, people_of: list) -> None:
    from civsim.mind.naming import place_name
    spec["peoples"] = {}
    for b, kind in enumerate(people_of):
        p = PEOPLES[kind]
        name = place_name(b, f"people-{b}", "people")
        spec["peoples"][str(b)] = {"kind": kind, "name": name, "character": p["character"], "lode": p["lode"]}
        for person in spec["people"]:
            if person.get("band") == b:
                person["traits"] = list(person["traits"]) + [f"one of the {kind}"]
                person["known_recipes"] = sorted(set(person["known_recipes"]) | {r for r in p["knows"] if r in spec["recipes"]})


RUIN_KINDS = ("ruined hall", "fallen tower", "barrow", "broken circle")
LORE = {"ruined hall": "the hall of {old}, where {n} winters of feasts were held before the fire",
        "fallen tower": "the tower {old} raised to watch for something that never came",
        "barrow": "where the {old} buried their kings, with what they carried",
        "broken circle": "stones the {old} set up to count the long nights; half have fallen"}


def add_ruins(spec, seed, centres, grid, width, height, rows, names) -> None:
    """R3: what an older age left: ruins on open ground away from the camps, a landmark each with a line of
    lore, and the old roads that joined them (already worn, so they are roads from the start)."""
    rng = random.Random(seed * 104729 + 11)
    open_ground = ("grass", "scrub", "hills", "tundra", "desert", "alpine meadow")
    cands = [(x, y) for y in range(4, height - 4, 3) for x in range(4, width - 4, 3)
             if names.get(rows[y][x]) in open_ground and all(grid.distance((x, y), c) >= 15 for c in centres)]
    rng.shuffle(cands)
    want = max(4, width * height // 25000)
    sites = []
    for p in cands:
        if all(grid.distance(p, q) >= 25 for q in sites):
            sites.append(p)
        if len(sites) >= want:
            break
    from civsim.mind.naming import place_name
    k0 = len(spec.get("landmarks", []))
    for i, p in enumerate(sites):
        kind = RUIN_KINDS[rng.randrange(len(RUIN_KINDS))]
        old = place_name(90 + i % 7, f"old-{i}", "people")
        spec.setdefault("landmarks", []).append({
            "id": f"lm{k0 + i + 1}", "kind": "ruins", "about": kind, "pos": list(p), "size": 1, "wonder": 0.6,
            "lore": LORE[kind].format(old=f"{old} folk" if kind != "barrow" else old, n=rng.randint(40, 300))})
    roads: set = set()
    joined = [sites[0]] if sites else []
    for p in sites[1:]:                            # each ruin to the nearest one already joined: a tree of old roads
        q = min(joined, key=lambda j: (grid.distance(p, j), j))
        joined.append(p)
        if grid.distance(p, q) > 80:
            continue
        steps = max(abs(q[0] - p[0]), abs(q[1] - p[1])) * 2 or 1
        for s in range(steps + 1):
            t = (round(p[0] + (q[0] - p[0]) * s / steps), round(p[1] + (q[1] - p[1]) * s / steps))
            if names.get(rows[t[1]][t[0]]) in open_ground + ("forest", "old forest", "taiga", "beach", "marsh"):
                roads.add(t)
    spec["old_roads"] = [list(t) for t in sorted(roads)]


HOARD_FORMS = ("blade", "ring", "crown", "cup", "horn", "torc")

STRONGHOLD_KINDS = ("castle", "keep", "watchtower", "dungeon")
STRONGHOLD_LORE = {
    "castle": "the castle of the {old} folk, empty since {n} winters ago, its gate still standing",
    "keep": "a walled keep the {old} folk held against the wild; the tower still sees far",
    "watchtower": "a watchtower the {old} folk kept a fire on, to warn of what came over the hills",
    "dungeon": "a stair the {old} folk cut down into the rock; {rooms} halls lie below, they say",
}
STRONGHOLD_WORDS = {"castle": ("Castle", "Hold", "Gate"), "keep": ("Keep", "Ward", "Fastness"),
                    "watchtower": ("Watch", "Beacon", "Lookout"), "dungeon": ("Delve", "Deeps", "Barrow-halls")}
ROOM_KINDS = (("guardroom", 1, None), ("storeroom", 1, None), ("crypt", 1, None), ("armoury", 1, None),
              ("collapsed hall", 3, "rubble"), ("flooded passage", 2, "water"), ("shrine", 1, None))
ROOM_GOODS = {"guardroom": ("spear", "stone_axe", "flint_knife", "rope"), "storeroom": ("rope", "basket", "planks", "cloth"),
              "crypt": ("silver", "gold", "crystal", "moonstone"), "armoury": ("bronze_axe", "copper_axe", "bow", "spear"),
              "collapsed hall": ("stone", "copper_ore", "tin", "flint"), "flooded passage": ("crystal", "ochre", "tin"),
              "shrine": ("crystal", "moonstone", "essence", "ochre")}
TEACHABLE = ("bronze", "bronze_axe", "wrought_iron", "iron_axe", "boat", "sailboat", "cart", "poultice", "climbing_gear",
             "copper", "bricks", "rope", "bow", "torch")


def add_strongholds(spec, seed, centres, grid, width, height, rows, names) -> None:
    """Strongholds of an older age on open, dry ground: one of each kind within reach of the camps (8-22 tiles from
    one, so people come upon them early) and more across the land; each a landmark with lore, a dungeon a chain of
    rooms with goods, carvings that teach a recipe, and a hoard at the bottom."""
    from civsim.mind.naming import place_name
    from civsim.world import strongholds
    rng = random.Random(seed * 15485863 + 29)
    for name, r in strongholds.RECIPES.items():
        spec["recipes"].setdefault(name, json.loads(json.dumps(r)))
    ground = ("grass", "scrub", "hills", "tundra", "desert", "alpine meadow")     # open: no trees in the courtyard
    taken = {tuple(p["pos"]) for p in spec["people"]} | {tuple(b["pos"]) for b in spec.get("buildings", [])} \
        | {tuple(lm["pos"]) for lm in spec.get("landmarks", [])}
    ok = lambda p: 3 <= p[0] < width - 3 and 3 <= p[1] < height - 3 and names.get(rows[p[1]][p[0]]) in ground \
        and all(grid.distance(p, t) >= 3 for t in taken)
    def ring(c, r):
        import math
        qs = [(x, y) for y in range(c[1] - r - 1, c[1] + r + 2) for x in range(c[0] - r - 1, c[0] + r + 2)
              if grid.distance((x, y), c) == r]
        return sorted(qs, key=lambda q: math.atan2(q[1] - c[1], q[0] - c[0]))

    sites: list = []

    def place(kind, p) -> bool:
        walls = []
        if kind == "keep":                                     # a tower inside a ring of walls, open on one side
            walls = [q for i, q in enumerate(ring(p, 2)) if i % 2 == 0][:-1]
            if not all(ok(q) or q in taken for q in walls):
                return False
            walls = [q for q in walls if ok(q)]
        if not ok(p) or any(grid.distance(p, tuple(s["pos"])) < 12 for s in sites):
            return False
        r = 2 if kind in ("castle", "keep") else 1          # the walls and yard stand on open ground too
        if not all(names.get(rows[q[1]][q[0]]) in ground for d in range(1, r + 1) for q in ring(p, d)):
            return False
        i = len(sites)
        old = place_name(80 + i % 9, f"stronghold-{i}", "people")
        word = STRONGHOLD_WORDS[kind][rng.randrange(3)]
        s = {"id": f"s{i + 1}", "kind": kind, "pos": list(p), "name": f"{old} {word}", "walls": [list(q) for q in walls]}
        if kind == "dungeon":
            n = rng.randint(3, 6)
            rooms = []
            teach = [t for t in TEACHABLE if t in spec["recipes"]]
            for k in range(n):
                rk, work, hazard = ROOM_KINDS[rng.randrange(len(ROOM_KINDS))]
                goods = [g for g in ROOM_GOODS[rk] if g in spec["resources"] or g in spec["items"]]
                room = {"kind": rk, "work": work, **({"hazard": hazard} if hazard else {}),
                        "items": {g: rng.randint(1, 3) for g in rng.sample(goods, min(2, len(goods)))} if goods else {}}
                if teach and rng.random() < 0.35:
                    room["teaches"] = teach[rng.randrange(len(teach))]
                rooms.append(room)
            rooms[-1]["kind"] = "vault"
            if spec.get("arcana", {}).get("lodes"):
                lodes = sorted(spec["arcana"]["lodes"])
                rooms[-1]["hoard"] = {"lode": lodes[rng.randrange(len(lodes))],
                                      "name": f"the {HOARD_FORMS[rng.randrange(len(HOARD_FORMS))]} of {old}"}
            rooms[-1]["items"] = {g: rng.randint(2, 4) for g in ("gold", "silver") if g in spec["resources"]}
            s["rooms"] = rooms
        lid = f"lm{len(spec.setdefault('landmarks', [])) + 1}"
        spec["landmarks"].append({"id": lid, "kind": "stronghold", "about": f"an old {kind}", "pos": list(p),
                                  "size": 1, "wonder": {"castle": 0.85, "keep": 0.7, "watchtower": 0.5, "dungeon": 0.65}[kind],
                                  "lore": STRONGHOLD_LORE[kind].format(old=old, n=rng.randint(60, 400),
                                                                       rooms=len(s.get("rooms", [])))})
        s["landmark"] = lid
        sites.append(s)
        taken.update({p, *walls})
        return True

    for c_i, c in enumerate(centres):                          # one within reach of each camp, kinds in turn
        kind = STRONGHOLD_KINDS[c_i % len(STRONGHOLD_KINDS)]
        cands = [(x, y) for y in range(c[1] - 22, c[1] + 23) for x in range(c[0] - 22, c[0] + 23)
                 if 8 <= grid.distance((x, y), c) <= 22]
        rng.shuffle(cands)
        next((q for q in cands if place(kind, q)), None)
    want = len(sites) + max(4, width * height // 30000)
    cands = [(x, y) for y in range(4, height - 4, 3) for x in range(4, width - 4, 3)
             if all(grid.distance((x, y), c) >= 15 for c in centres)]
    rng.shuffle(cands)
    for q in cands:
        if len(sites) >= want:
            break
        place(STRONGHOLD_KINDS[len(sites) % len(STRONGHOLD_KINDS)], q)
    spec["strongholds"] = {"sites": sites, "lapse_days": 20}


def _hoards(spec: dict, seed: int) -> None:
    """R3 + A5: some barrows still hold what their kings carried: a thing of power, found by whoever stands there first."""
    from civsim.world import arcana
    rng = random.Random(seed * 7907 + 5)
    lodes = sorted(arcana.LODES)
    for lm in spec.get("landmarks", []):
        if lm.get("kind") == "ruins" and lm.get("about") == "barrow" and rng.random() < 0.6:
            lode, form = lodes[rng.randrange(len(lodes))], HOARD_FORMS[rng.randrange(len(HOARD_FORMS))]
            old = lm["lore"].split("where the ")[-1].split(" buried")[0]
            lm["hoard"] = {"lode": lode, "name": f"the {form} of the {old}"}


def add_arcana(spec: dict, seed: int, magic_stones: list) -> None:
    """Magic with hard rules (civsim/world/arcana.py): the seven lodes as resources (iron on peaks, ember at hot
    springs, iron, silver and gold deep in the caves), who may have a talent, and the places of power."""
    from civsim.world import arcana
    for name, r in arcana.RESOURCES.items():
        spec["resources"].setdefault(name, json.loads(json.dumps(r)))
    t = spec["terrain"]
    if "P" in t:
        t["P"] = {**t["P"], "resources": {**t["P"].get("resources", {}), "iron": 2}}
    if "V" in t:
        t["V"] = {**t["V"], "resources": {**t["V"].get("resources", {}), "ember": 2}}
    if "H" in t:                                  # hills hold a little iron and tin too
        t["H"] = {**t["H"], "resources": {**t["H"].get("resources", {}), "iron": 1, "tin": 1}}
    if spec.get("caves"):
        rng = random.Random(seed * 7919 + 3)       # its own stream: the caves themselves are unchanged
        mouths = [tuple(m) for m in spec["caves"]["entrances"]]
        for key in sorted(spec["caves"]["cells"]):
            x, y = (int(v) for v in key.split(","))
            deep = min(abs(x - m[0]) + abs(y - m[1]) for m in mouths) > 8
            r = rng.random()
            cell = spec["caves"]["cells"][key]
            if r < 0.06:
                cell["iron"] = rng.randint(2, 3)
            elif deep and r < 0.09:
                cell["silver"] = rng.randint(1, 2)
            elif deep and r < 0.105:
                cell["gold"] = 1
    spec["arcana"] = {"lodes": json.loads(json.dumps(arcana.LODES)), "talent": dict(arcana.TALENT),
                      "nodes": arcana.pick_nodes(spec.get("landmarks", []), magic_stones)}


def _name(rng: random.Random, used: set) -> str:
    from civsim.world.lifecycle import SYLLABLES
    while True:
        n = "".join(rng.choice(SYLLABLES) for _ in range(rng.choice((2, 2, 3)))).capitalize()
        if n not in used:
            return n


def ascii_map(spec: dict) -> str:
    """The map as text, with hex rows offset, for a quick look in the terminal."""
    return "\n".join((" " if y % 2 else "") + " ".join(row) for y, row in enumerate(spec["map"]))


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description="Generate a world with biomes, rivers, coasts and islands.")
    ap.add_argument("-o", "--out", required=True)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--width", type=int, default=32)
    ap.add_argument("--height", type=int, default=24)
    ap.add_argument("--founders", type=int, default=12)
    ap.add_argument("--rivers", type=int, default=None, help="default: 3, scaled up with the map's area")
    ap.add_argument("--islands", type=int, default=None, help="default: 3, scaled up with the map's area")
    ap.add_argument("--no-life", action="store_true", help="no births, ageing or old-age deaths (a fixed cast)")
    ap.add_argument("--animal-scale", type=float, default=1.0, help="multiply starting animal numbers")
    ap.add_argument("--dormant", action="store_true", help="with --chunked: chunks nobody is near go to sleep and keep only their changes (W3, W5)")
    ap.add_argument("--geo", action="store_true",
                    help="T1-T3 geography: plates, ranges, erosion, lakes and rivers that flow, climate (implies --chunked)")
    ap.add_argument("--shape", default="plates", choices=["plates", "continent"],
                    help="with --geo: plates by seed (one continent, a strait or an archipelago), or always one continent")
    ap.add_argument("--no-hunger", action="store_true", help="K0: hunger paused (nobody needs to eat)")
    ap.add_argument("--society", action="store_true", help="L5: inheritance, leaders and customs")
    ap.add_argument("--ages", action="store_true", help="L6: bronze and iron tools, and medicine")
    ap.add_argument("--tech", action="store_true", help="T1: ideas in six eras that open what people can make (docs/tech-plan.md)")
    ap.add_argument("--tech-scale", type=float, default=1.0, help="T7: how much insight ideas take (2 = twice as slow)")
    ap.add_argument("--day", action="store_true", help="C1-C7: real days of 15-minute turns, sleep, meals, routines, skills (docs/day-plan.md)")
    ap.add_argument("--minutes-per-turn", type=int, default=15, help="C1: minutes of world time a turn (with --day)")
    ap.add_argument("--rules-from", default=None, help="E5: the best rules in an archive from civsim.evo.rules (with --day)")
    ap.add_argument("--founders-from", default=None, help="E5: founders' genes from civsim.evo.search ga output")
    ap.add_argument("--longrun", action="store_true", help="L1: bounded history for runs of months")
    ap.add_argument("--day-length", type=int, default=None,
                    help="turns in a day (default 10); night keeps the same share, so longer days mean more to do in each")
    ap.add_argument("--active-margin", type=int, default=1,
                    help="with --dormant: chunks around each person kept awake (0 for very big worlds: K6)")
    ap.add_argument("--peoples", action="store_true",
                    help="R2-R3 (with --bands and --geo): each band a people shaped by its land; ruins and old roads")
    ap.add_argument("--villages", action="store_true", help="crowded settlements send people out to found daughter "
                    "villages; unroofed walls fall down (needs --geo)")
    ap.add_argument("--commons", action="store_true", help="B2: lakes and woods as commons that can collapse, with limits by custom")
    ap.add_argument("--strongholds", action="store_true",
                    help="(with --geo) castles, keeps, watchtowers and dungeons of an older age standing from the start")
    ap.add_argument("--arcana", action="store_true",
                    help="A1-A5: magic with hard rules: lodes, talent, places of power, rituals, heirlooms (docs/realms-plan.md)")
    ap.add_argument("--create", action="store_true",
                    help="K1-K4: open crafting (designs), tinkering, monuments and art (docs/creation-plan.md)")
    ap.add_argument("--chunked", action="store_true", help="terrain from the seed, chunk by chunk; the file keeps only changes (W2)")
    ap.add_argument("--build", action="store_true", help="the build grid: pieces in up to 4 storeys (M29)")
    ap.add_argument("--bands", type=int, default=1, help="founding bands, each of --founders people, far apart")
    ap.add_argument("--show", action="store_true", help="print the map")
    ap.add_argument("--no-animals", action="store_true")
    ap.add_argument("--magic", action="store_true", help="standing stones, arcane materials and spells")
    ap.add_argument("--fire", action="store_true", help="materials with properties, weather and fire")
    ap.add_argument("--parts", action="store_true", help="shape materials into parts and place them in tile slots")
    args = ap.parse_args(argv)
    spec = generate(args.seed, args.width, args.height, args.founders, args.rivers, args.islands,
                    name=Path(args.out).stem, animals=not args.no_animals, magic=args.magic, fire=args.fire, parts=args.parts, bands=args.bands, build=args.build,
                    lifecycle=not args.no_life, animal_scale=args.animal_scale, chunked=args.chunked,
                    dormant=args.dormant, geo=args.geo, shape=args.shape, hunger=not args.no_hunger, create=args.create, arcana=args.arcana, peoples=args.peoples,
                    active_margin=args.active_margin, day_length=args.day_length, society=args.society, ages=args.ages, longrun=args.longrun, tech=args.tech, tech_scale=args.tech_scale, day=args.day, minutes_per_turn=args.minutes_per_turn,
                    strongholds=args.strongholds, commons=args.commons, villages=args.villages)
    if args.rules_from or args.founders_from:                 # E5: start from what evolution found
        from civsim.world.day import from_archive
        from_archive(spec, args.rules_from, args.founders_from)
    Path(args.out).write_text(json.dumps(spec, indent=1) + "\n")
    if "chunks" in spec:
        from civsim.world import chunkgen
        spec = chunkgen.expand(spec)
    if args.show:
        print(ascii_map(spec))
    counts = {}
    for row in spec["map"]:
        for c in row:
            counts[spec["terrain"][c]["name"]] = counts.get(spec["terrain"][c]["name"], 0) + 1
    print(f"wrote {args.out}: {args.width}x{args.height} hexes, {args.bands} band(s) of {args.founders}; "
          + ", ".join(f"{k} {v}" for k, v in sorted(counts.items(), key=lambda kv: -kv[1])))


if __name__ == "__main__":
    main()
