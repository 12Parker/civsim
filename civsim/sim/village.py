"""V9: houses assembled from the Quaternius Medieval Village MegaKit (CC0), for the low-poly look.

The kit is modular (walls 2 m wide and 3 m tall, doors, windows, shutters, chimneys) and textured with photo-style
PBR maps (95 MB). We keep only the shapes: at pack time each house is put together from pieces, every piece's
material becomes a flat colour, and the house is stored as one small glTF with positions and indices only (the
viewer shades it flat). Roofs are our own: a simple gable prism with eaves (the kit's round-tile roofs are
2,000-6,000 triangles each), in a material named "roof" that the viewer tints with the band's colour. Window
glass is a material named "glass", which the viewer lights after dark.

    houses(gltf_folder) -> {model name: glTF dict with its buffer inlined}
"""
from __future__ import annotations

import base64
import json
import math
import struct
from pathlib import Path

# kit material -> (our material, flat colour)
MATERIALS = {
    "MI_Plaster": ("plaster", (0.89, 0.84, 0.72)),
    "MI_WoodTrim": ("wood", (0.36, 0.25, 0.17)),
    "MI_WoodTrim_Wear": ("wood_light", (0.47, 0.34, 0.22)),
    "MI_Brick": ("stone", (0.62, 0.58, 0.53)),
    "MI_UnevenBrick": ("brick", (0.66, 0.6, 0.53)),
    "MI_RedBrick": ("red_brick", (0.6, 0.33, 0.25)),
    "MI_RockTrim": ("rock", (0.55, 0.53, 0.5)),
    "MI_WindowGlass": ("glass", (0.24, 0.3, 0.36)),
    "MI_MetalOrnaments": ("metal", (0.25, 0.25, 0.27)),
    "MI_Vine": ("vine", (0.3, 0.5, 0.25)),
    "MI_RoundTiles": ("roof", (0.7, 0.32, 0.22)),
}
ROOF = ("roof", (0.7, 0.32, 0.22))
STOREY = 3.0                     # a kit wall's height (m)
PIECE = 2.0                      # a kit wall's width (m)

COMPONENTS = {5126: ("f", 4), 5123: ("H", 2), 5125: ("I", 4), 5121: ("B", 1)}


def _read(g: dict, raw: bytes, idx: int) -> list:
    acc = g["accessors"][idx]
    view = g["bufferViews"][acc["bufferView"]]
    fmt, size = COMPONENTS[acc["componentType"]]
    n = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}[acc["type"]]
    stride = view.get("byteStride") or size * n
    base = view.get("byteOffset", 0) + acc.get("byteOffset", 0)
    out = []
    for i in range(acc["count"]):
        vals = struct.unpack_from(f"<{n}{fmt}", raw, base + i * stride)
        out.append(vals if n > 1 else vals[0])
    return out


class Kit:
    """The kit's pieces, read once each: name -> [(our material, [(x, y, z)], [i, j, k, ...])]."""

    def __init__(self, folder: Path):
        self.folder = Path(folder)
        self.cache: dict[str, list] = {}

    def piece(self, name: str) -> list:
        if name not in self.cache:
            path = self.folder / f"{name}.gltf"
            g = json.loads(path.read_text())
            raw = (self.folder / Path(g["buffers"][0]["uri"]).name).read_bytes()
            parts = []
            for m in g["meshes"]:
                for p in m["primitives"]:
                    mat = g["materials"][p["material"]]["name"] if "material" in p else "MI_WoodTrim"
                    parts.append((MATERIALS.get(mat, ("wood", (0.4, 0.3, 0.2))), _read(g, raw, p["attributes"]["POSITION"]),
                                  _read(g, raw, p["indices"])))
            self.cache[name] = parts
        return self.cache[name]


class House:
    """Pieces placed by position and turn about the vertical; merged by material into one glTF."""

    def __init__(self, kit: Kit):
        self.kit = kit
        self.groups: dict[str, list] = {}       # material -> [positions, indices]
        self.colours: dict[str, tuple] = {}

    def add_mesh(self, material: tuple, verts: list, tris: list, at=(0.0, 0.0, 0.0), turn: float = 0.0):
        name, colour = material
        self.colours[name] = colour
        pos, idx = self.groups.setdefault(name, [[], []])
        c, s = math.cos(turn), math.sin(turn)
        start = len(pos)
        for x, y, z in verts:
            pos.append((at[0] + x * c + z * s, at[1] + y, at[2] - x * s + z * c))
        idx.extend(start + i for i in tris)

    def put(self, piece: str, at=(0.0, 0.0, 0.0), turn: float = 0.0):
        for material, verts, tris in self.kit.piece(piece):
            self.add_mesh(material, verts, tris, at, turn)

    def gable_roof(self, half_w: float, half_d: float, base: float, rise: float, eave: float = 0.45):
        """A ridge along x: two sloping planes (roof colour, with thickness) and two plaster gable ends."""
        w, d, t = half_w + eave, half_d + eave, 0.18
        top = base + rise
        drop = rise * eave / half_d                      # the eaves dip below the wall top
        v = [(-w, base - drop, d), (w, base - drop, d), (w, top, 0), (-w, top, 0),          # front slope
             (-w, base - drop, -d), (w, base - drop, -d)]                                    # back slope edge
        v += [(x, y + t, z) for x, y, z in v]                                                # upper face
        tri = [0, 1, 2, 0, 2, 3, 5, 4, 3, 5, 3, 2,                                            # undersides
               6, 8, 7, 6, 9, 8, 11, 8, 9, 11, 9, 10,                                         # tops (facing up)
               0, 6, 7, 0, 7, 1, 4, 5, 11, 4, 11, 10, 0, 4, 10, 0, 10, 6, 1, 7, 11, 1, 11, 5,   # rims
               3, 9, 10, 3, 10, 4, 2, 5, 11, 2, 11, 8, 0, 3, 9, 0, 9, 6, 1, 8, 2, 1, 7, 8]
        self.add_mesh(ROOF, v, tri)
        g = [(-half_w, base, half_d), (-half_w, base, -half_d), (-half_w, top - 0.05, 0),
             (half_w, base, half_d), (half_w, base, -half_d), (half_w, top - 0.05, 0)]
        self.add_mesh(MATERIALS["MI_Plaster"], g, [0, 2, 1, 3, 4, 5])
        beam = [(-w, top + t, -0.12), (w, top + t, -0.12), (w, top + t, 0.12), (-w, top + t, 0.12),
                (-w, top + t + 0.14, -0.12), (w, top + t + 0.14, -0.12), (w, top + t + 0.14, 0.12), (-w, top + t + 0.14, 0.12)]
        self.add_mesh(MATERIALS["MI_WoodTrim"], beam, [4, 6, 5, 4, 7, 6, 0, 1, 5, 0, 5, 4, 3, 7, 6, 3, 6, 2,
                                                       0, 4, 7, 0, 7, 3, 1, 2, 6, 1, 6, 5])

    def box(self, material: tuple, lo, hi):
        (x0, y0, z0), (x1, y1, z1) = lo, hi
        v = [(x0, y0, z0), (x1, y0, z0), (x1, y0, z1), (x0, y0, z1), (x0, y1, z0), (x1, y1, z0), (x1, y1, z1), (x0, y1, z1)]
        self.add_mesh(material, v, [4, 6, 5, 4, 7, 6, 0, 1, 5, 0, 5, 4, 3, 7, 6, 3, 6, 2, 0, 4, 7, 0, 7, 3, 1, 2, 6, 1, 6, 5,
                                    0, 2, 1, 0, 3, 2])

    def gltf(self) -> dict:
        """One mesh, a primitive per material; positions (float32) and indices (uint16 or uint32); no normals."""
        blob, accessors, views, prims, materials = bytearray(), [], [], [], []
        for name in sorted(self.groups):
            pos, idx = self.groups[name]
            materials.append({"name": name, "pbrMetallicRoughness": {"baseColorFactor": [*self.colours[name], 1.0],
                                                                     "metallicFactor": 0.0, "roughnessFactor": 0.9}})
            lo = [min(p[k] for p in pos) for k in range(3)]
            hi = [max(p[k] for p in pos) for k in range(3)]
            for data, kind, comp, target, extra in (
                    (struct.pack(f"<{len(pos) * 3}f", *[c for p in pos for c in p]), "VEC3", 5126, 34962, {"min": lo, "max": hi}),
                    (struct.pack(f"<{len(idx)}{'H' if len(pos) < 65536 else 'I'}", *idx), "SCALAR",
                     5123 if len(pos) < 65536 else 5125, 34963, {})):
                while len(blob) % 4:
                    blob.append(0)
                views.append({"buffer": 0, "byteOffset": len(blob), "byteLength": len(data), "target": target})
                blob += data
                accessors.append({"bufferView": len(views) - 1, "componentType": comp, "type": kind,
                                  "count": len(pos) if kind == "VEC3" else len(idx), **extra})
            prims.append({"attributes": {"POSITION": len(accessors) - 2}, "indices": len(accessors) - 1,
                          "material": len(materials) - 1})
        return {"asset": {"version": "2.0", "generator": "civsim village"}, "scene": 0, "scenes": [{"nodes": [0]}],
                "nodes": [{"mesh": 0, "name": "house"}], "meshes": [{"primitives": prims}], "materials": materials,
                "accessors": accessors, "bufferViews": views,
                "buffers": [{"byteLength": len(blob), "uri": "data:application/octet-stream;base64," + base64.b64encode(bytes(blob)).decode()}]}

    def triangles(self) -> int:
        return sum(len(i) for _, i in self.groups.values()) // 3


def walls(h: House, w: int, d: int, storey: int, plan: dict, corner: str = "Corner_Exterior_Wood"):
    """A storey of walls round a w x d (pieces) footprint. plan: side -> list of piece names, one per slot
    (front and back have w slots, sides d). Windows and doors get their frames, glass and shutters."""
    y = storey * STOREY
    hw, hd = w * PIECE / 2, d * PIECE / 2
    sides = {"front": (0.0, w, lambda i: (-hw + PIECE / 2 + i * PIECE, hd)),
             "back": (math.pi, w, lambda i: (hw - PIECE / 2 - i * PIECE, -hd)),
             "right": (math.pi / 2, d, lambda i: (hw, hd - PIECE / 2 - i * PIECE)),
             "left": (-math.pi / 2, d, lambda i: (-hw, -hd + PIECE / 2 + i * PIECE))}
    for side, (turn, n, at) in sides.items():
        for i in range(n):
            wall = plan[side][i % len(plan[side])]
            x, z = at(i)
            h.put(wall, (x, y, z), turn)
            for key, extras in INSERTS.items():
                if key in wall:
                    for e in extras:
                        h.put(e, (x, y, z), turn)
                    break
    for x, z in ((hw, hd), (-hw, hd), (hw, -hd), (-hw, -hd)):
        h.put(corner, (x, y, z))


INSERTS = {"Door_Round": ["Door_1_Round"], "Door_Flat": ["Door_1_Flat"],
           "Window_Wide_Round": ["Window_Wide_Round1", "WindowShutters_Wide_Round_Open"],
           "Window_Wide_Flat": ["Window_Wide_Flat1", "WindowShutters_Wide_Flat_Open"],
           "Window_Thin_Round": ["Window_Thin_Round1", "WindowShutters_Thin_Round_Open"]}

P = "Wall_Plaster_"
B = "Wall_UnevenBrick_"
DESIGNS = {
    # a one-room cottage: timber-framed plaster, a door, a window each side, a chimney
    "mk_cottage": dict(w=2, d=2, storeys=[{"front": [P + "Door_Round", P + "Window_Wide_Flat"], "back": [P + "WoodGrid", P + "Window_Thin_Round"],
                                            "right": [P + "Window_Thin_Round", P + "WoodGrid"], "left": [P + "WoodGrid", P + "Straight"]}],
                       rise=2.4, chimney=(1.4, -0.9)),
    # a two-storey town house: stone below, plaster above
    "mk_house": dict(w=3, d=2, storeys=[{"front": [B + "Window_Wide_Round", B + "Door_Round", B + "Window_Wide_Round"],
                                          "back": [B + "Straight", B + "Window_Wide_Round", B + "Straight"],
                                          "right": [B + "Window_Wide_Round", B + "Straight"], "left": [B + "Straight"]},
                                         {"front": [P + "Window_Wide_Flat", P + "WoodGrid", P + "Window_Wide_Flat"],
                                          "back": [P + "WoodGrid", P + "Window_Thin_Round", P + "WoodGrid"],
                                          "right": [P + "Window_Thin_Round", P + "WoodGrid"], "left": [P + "WoodGrid", P + "Window_Thin_Round"]}],
                     rise=2.6, chimney=(-2.0, -0.9)),
    # a manor for towns: long, two storeys, two chimneys
    "mk_manor": dict(w=4, d=3, storeys=[{"front": [B + "Window_Wide_Round", B + "Straight", B + "Door_Round", B + "Window_Wide_Round"],
                                          "back": [B + "Window_Wide_Round", B + "Straight"], "right": [B + "Straight", B + "Window_Wide_Round", B + "Straight"],
                                          "left": [B + "Straight", B + "Window_Wide_Round", B + "Straight"]},
                                         {"front": [P + "Window_Wide_Round", P + "WoodGrid"], "back": [P + "WoodGrid", P + "Window_Thin_Round"],
                                          "right": [P + "WoodGrid", P + "Window_Wide_Flat", P + "WoodGrid"],
                                          "left": [P + "Window_Wide_Flat", P + "WoodGrid", P + "WoodGrid"]}],
                     rise=3.2, chimney=(2.6, -1.4), chimney2=(-2.6, 1.4)),
    # a tavern: long, two doors, stone below and wide windows above, two chimneys
    "mk_tavern": dict(w=4, d=3, storeys=[{"front": [B + "Window_Wide_Round", B + "Door_Round", B + "Door_Round", B + "Window_Wide_Round"],
                                           "back": [B + "Straight", B + "Window_Wide_Round", B + "Window_Wide_Round", B + "Straight"],
                                           "right": [B + "Window_Wide_Round", B + "Straight", B + "Window_Wide_Round"],
                                           "left": [B + "Straight", B + "Window_Wide_Round", B + "Straight"]},
                                          {"front": [P + "Window_Wide_Flat", P + "Window_Wide_Flat", P + "Window_Wide_Flat", P + "Window_Wide_Flat"],
                                           "back": [P + "WoodGrid", P + "Window_Wide_Flat"], "right": [P + "Window_Thin_Round", P + "WoodGrid", P + "Window_Thin_Round"],
                                           "left": [P + "WoodGrid", P + "Window_Thin_Round", P + "WoodGrid"]}],
                      rise=3.0, chimney=(3.0, -1.6), chimney2=(-3.0, -1.6)),
    # a library: stone all the way up, tall thin windows for reading light
    "mk_library": dict(w=3, d=3, storeys=[{"front": [B + "Window_Wide_Round", B + "Door_Round", B + "Window_Wide_Round"],
                                            "back": [B + "Window_Wide_Round"], "right": [B + "Window_Wide_Round", B + "Straight"],
                                            "left": [B + "Straight", B + "Window_Wide_Round"]},
                                           {"front": [B + "Window_Wide_Round"], "back": [B + "Straight", B + "Window_Wide_Round"],
                                            "right": [B + "Window_Wide_Round"], "left": [B + "Window_Wide_Round", B + "Straight"]}],
                       rise=3.4, chimney=(2.0, 1.6)),
}


def build(kit: Kit, design: dict) -> House:
    h = House(kit)
    w, d = design["w"], design["d"]
    for k, plan in enumerate(design["storeys"]):
        walls(h, w, d, k, plan)
    top = len(design["storeys"]) * STOREY
    hw, hd = w * PIECE / 2, d * PIECE / 2
    h.box(MATERIALS["MI_RockTrim"], (-hw - 0.15, -0.6, -hd - 0.15), (hw + 0.15, 0.05, hd + 0.15))   # footing for slopes
    h.gable_roof(hw, hd, top, design["rise"])
    for key in ("chimney", "chimney2"):
        if key in design:
            x, z = design[key]
            h.put("Prop_Chimney2", (x, top - 0.6, z))
    return h


def houses(folder: Path) -> dict:
    kit = Kit(folder)
    return {name: build(kit, design).gltf() for name, design in DESIGNS.items()}


if __name__ == "__main__":                       # python -m civsim.sim.village <MegaKit glTF folder>: sizes
    import sys
    kit = Kit(Path(sys.argv[1]))
    for name, design in DESIGNS.items():
        h = build(kit, design)
        print(name, h.triangles(), "triangles", len(json.dumps(h.gltf())) // 1024, "KB")
