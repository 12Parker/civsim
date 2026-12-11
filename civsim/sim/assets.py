"""Model assets for the 3D viewer: CC0 glTF models packed into one self-contained JSON bundle.

The bundle is embedded in 3D replay pages and served to the live viewer, so pages stay single files
and work offline (apart from three.js itself). Wild trees, stumps and rocks came first (M16); buildings in
each band's colour, furniture and stacks of made materials followed, from three KayKit packs.

    python -m civsim.sim.assets pack --hex <Medieval Hexagon Assets/gltf> --res <ResourceBits Assets/gltf> \
        --dungeon <Dungeon Assets/gltf> --forest <Forest Nature gltf> --animals <Ultimate Animals glTF> \
        --village <Medieval Village MegaKit glTF> -o viewer/assets/nature.json

Bundle layout: {"credits": str, "textures": {pack: base64 png}, "texture_of": {model name: pack},
                "kinds": {kind: [model name, ...]}, "models": {name: glTF JSON}, "blobs": {id: base64 bytes}}
Each model's buffer is split by buffer view and every view's bytes are stored once in "blobs" (V9): a building's
four band colours share their shapes and differ only in texture coordinates, so most of their bytes are shared.
A view names its bytes with "blob"; `model_bytes` (and the viewer) put a model's buffer back together.
In each model the image URI is the placeholder "TEXTURE"; the viewer swaps in its pack's texture.
For buildings, variant k of a kind is band k's colour.
"""
from __future__ import annotations

import base64
import json
from pathlib import Path

ASSETS_DIR = Path(__file__).resolve().parents[2] / "viewer" / "assets"
BUNDLE = ASSETS_DIR / "nature.json"
PLACEHOLDER = "/*__ASSETS__*/null"
TEXTURE_URI = "TEXTURE"

COLOURS = ("blue", "red", "green", "yellow")       # band 0, 1, 2, 3

# kind -> [(pack, path inside the pack's gltf folder), ...]
KINDS = {
    # KayKit Medieval Hexagon Pack 1.0 (CC0, Kay Lousberg)
    "tree": [("hex", "decoration/nature/tree_single_A"), ("hex", "decoration/nature/tree_single_B")],
    "stump": [("hex", "decoration/nature/tree_single_A_cut"), ("hex", "decoration/nature/tree_single_B_cut")],
    "rock": [("hex", f"decoration/nature/rock_single_{c}") for c in "ABCDE"],
    "b_hut": [("hex", f"buildings/{c}/building_tent_{c}") for c in COLOURS],
    "b_storehouse": [("hex", f"buildings/{c}/building_home_A_{c}") for c in COLOURS],
    "b_granary": [("hex", f"buildings/{c}/building_windmill_{c}") for c in COLOURS],
    "b_market": [("hex", f"buildings/{c}/building_market_{c}") for c in COLOURS],
    "b_farm": [("hex", "buildings/neutral/building_grain")],
    # B1-B2 (geo worlds): one colour each, to keep the bundle small
    "b_well": [("hex", "buildings/blue/building_well_blue")],
    "b_lumber_mill": [("hex", "buildings/blue/building_lumbermill_blue")],
    "b_docks": [("hex", "buildings/blue/building_docks_blue")],
    "b_smithy": [("hex", f"buildings/{c}/building_blacksmith_{c}") for c in COLOURS],   # V5: in the band's colour
    "b_watchtower": [("hex", f"buildings/{c}/building_watchtower_{c}") for c in COLOURS],   # V5: in the band's colour
    "b_shrine": [("hex", "buildings/blue/building_shrine_blue")],
    "b_bridge": [("hex", "buildings/neutral/building_bridge_A")],
    # K4: monuments (one colour each) and the scaffolding of sites being built
    "b_castle": [("hex", f"buildings/{c}/building_castle_{c}") for c in COLOURS],   # V5: in the band's colour
    "b_tower": [("hex", f"buildings/{c}/building_tower_A_{c}") for c in COLOURS],
    "b_great_hall": [("hex", f"buildings/{c}/building_townhall_{c}") for c in COLOURS],   # V5: in the band's colour
    "b_town_wall": [("hex", "buildings/neutral/wall_straight")],
    "scaffold": [("hex", "buildings/neutral/building_scaffolding")],
    "crate": [("hex", "decoration/props/crate_A_small")],
    "sack": [("hex", "decoration/props/sack")],
    "barrel": [("hex", "decoration/props/barrel")],
    # KayKit Resource Bits 1.0 (CC0): what stations make, stacked beside them
    "stack_planks": [("res", "Wood_Planks_Stack_Small")],
    "stack_bricks": [("res", "Stone_Bricks_Stack_Small")],
    "stack_copper": [("res", "Copper_Bars_Stack_Small")],
    "stack_cloth": [("res", "Textiles_Stack_Small")],
    "stack_wood": [("res", "Wood_Log_A")],
    "stack_stone": [("res", "Stone_Chunks_Small")],
    # KayKit Dungeon Pack 1.1 (CC0): furniture for build-grid pieces
    "f_bed": [("dungeon", "bed_frame")],
    "f_chest": [("dungeon", "chest")],
    "f_workbench": [("dungeon", "table_medium")],
    "f_rack": [("dungeon", "shelf_small")],
    "f_candle": [("dungeon", "candle_lit")],
    # G1-G6: great works, construction stages, ruins, town walls, flags, life in town (Medieval Hexagon EXTRA)
    "b_watermill": [("hex", "buildings/blue/building_watermill_blue")],
    "b_mine": [("hex", "buildings/blue/building_mine_blue")],
    "b_tavern": [("village", "@mk_tavern")],                                  # V9: MegaKit, roof in the band's colour
    "b_temple": [("hex", f"buildings/{c}/building_church_{c}") for c in COLOURS],   # V5: in the band's colour
    "b_stables": [("hex", f"buildings/{c}/building_stables_{c}") for c in COLOURS],   # V5: in the band's colour
    "b_shipyard": [("hex", "buildings/blue/building_shipyard_blue")],
    "b_workshop": [("hex", f"buildings/{c}/building_workshop_{c}") for c in COLOURS],   # V5: in the band's colour
    "b_mage_tower": [("hex", "buildings/blue/building_tower_B_blue")],
    "b_lighthouse": [("hex", "buildings/red/building_tower_B_red")],
    "b_library": [("village", "@mk_library")],                             # writing; V9: MegaKit, stone
    "stage": [("hex", f"buildings/neutral/building_stage_{c}") for c in "ABC"],
    "ruin": [("hex", "buildings/neutral/building_destroyed")],
    "wall": [("hex", "buildings/neutral/wall_straight"), ("hex", "buildings/neutral/wall_straight_gate")],
    "fence": [("hex", "buildings/neutral/fence_wood_straight"), ("hex", "buildings/neutral/fence_wood_straight_gate")],   # V5: fields
    "flag": [("hex", f"decoration/props/flag_{c}") for c in COLOURS],
    "cart": [("hex", "units/neutral/cart")],
    "haybale": [("hex", "decoration/props/haybale")],
    "trough": [("hex", "decoration/props/trough")],
    "boat": [("hex", "decoration/props/boat")],
    "horse": [("hex", "units/neutral/horse_A")],
    # V3: KayKit Forest Nature Pack (CC0): trees, bare trees, bushes and rocks, by kind of land
    "f_pine": [("forest", f"Tree_4_{v}_Color1") for v in "ABC"],
    "f_leafy": [("forest", f"Tree_{n}_{v}_Color1") for n, v in (("1", "A"), ("1", "B"), ("1", "C"), ("2", "A"), ("2", "B"), ("2", "C"))],
    "f_wide": [("forest", f"Tree_3_{v}_Color1") for v in "ABC"],
    "f_tree_bare": [("forest", f"Tree_Bare_{n}_{v}_Color1") for n in "12" for v in "ABC"],
    "f_bush": [("forest", f"Bush_{n}_{v}_Color1") for n, v in (("1", "A"), ("1", "C"), ("2", "A"), ("2", "C"), ("3", "A"), ("4", "A"), ("4", "C"))],
    "f_rock": [("forest", f"Rock_{n}_{v}_Color1") for n, v in (("1", "A"), ("1", "D"), ("2", "A"), ("2", "E"), ("3", "A"), ("3", "F"), ("3", "K"))],
    "f_grass": [("forest", f"Grass_{n}_{v}_Color1") for n in "12" for v in "AC"],
    # V6: Quaternius Ultimate Animated Animals (CC0), as static models
    "a_deer": [("animals", "Deer")],
    "a_stag": [("animals", "Stag")],
    "a_wolf": [("animals", "Wolf")],
    "a_fox": [("animals", "Fox")],
    "a_horse": [("animals", "Horse")],
    # Q6: Gobkit (CC0) for the realms' species that had no model, and farm animals for later
    "a_boar": [("gobkit", "gobkit-animalB-pack/Boar")],
    "a_rabbit": [("gobkit", "gobkit-animal006-pack/Hare")],
    "a_goat": [("gobkit", "gobkit-animalB-pack/Goat")],
    "a_sheep": [("gobkit", "gobkit-farm-pack/Sheep")],
    # V9: houses put together from the Quaternius Medieval Village MegaKit (CC0) at pack time (civsim/sim/village.py);
    # one model each, roofs tinted with the band's colour in the viewer
    "b_cottage": [("village", "@mk_cottage")],
    "b_house": [("village", "@mk_house")],
    "b_manor": [("village", "@mk_manor")],
    # U2-U5: underground (Dungeon Pack) and ore in cave walls (Resource Bits)
    "d_torch": [("dungeon", "torch_mounted")],
    "d_torch_held": [("dungeon", "torch_lit")],
    "d_rubble": [("dungeon", "rubble_half"), ("dungeon", "rubble_large")],
    "d_column": [("dungeon", "column"), ("dungeon", "pillar")],
    "d_chest": [("dungeon", "chest_gold")],
    # strongholds of an older age: a dungeon's stair, its pillars, and banners in the band's colour when held
    "d_pillar": [("dungeon", "pillar_decorated")],
    "d_stairs": [("dungeon", "stairs_narrow")],
    "d_banner": [("dungeon", f"banner_patternA_{c}") for c in COLOURS],
    "d_relic": [("dungeon", "sword_shield_broken")],
    # dungeon interiors: floors and what each kind of room holds
    "d_floor": [("dungeon", "floor_tile_large")],
    "d_floor_rough": [("dungeon", "floor_dirt_large_rocky")],
    "d_barrel": [("dungeon", "barrel_large")],
    "d_crates": [("dungeon", "crates_stacked")],
    "d_shelves": [("dungeon", "shelves")],
    "d_table": [("dungeon", "table_long_broken")],
    "d_coins": [("dungeon", "coin_stack_large")],
    "d_arms": [("dungeon", "sword_shield")],
    "d_candles": [("dungeon", "candle_triple")],
    "ore_tin": [("res", "Silver_Nugget_Medium")],
    "ore_copper": [("res", "Copper_Nuggets")],
    "ore_iron": [("res", "Iron_Nuggets")],
    "ore_silver": [("res", "Silver_Nuggets")],
    "ore_gold": [("res", "Gold_Nuggets")],
}
TEXTURES = {"hex": "hexagons_medieval.png", "res": "resource_bits_texture.png", "dungeon": "dungeon_texture.png",
            "forest": "forest_texture.png", "animals": None, "village": None,       # animals: solid colours, no texture
            "gobkit": "*"}                         # Q6: every Gobkit model brings its own texture (in its .glb)
STATIC = {"animals", "gobkit"}                      # packs whose rigs and animations are stripped (drawn instanced)
CREDITS = ("Houses built from the Medieval Village MegaKit and animals from Ultimate Animated Animals by Quaternius "
           "(quaternius.com), CC0 1.0. Models: KayKit Medieval Hexagon Pack 1.0, Resource Bits 1.0, Dungeon Pack 1.1 and Forest Nature Pack 1.0 by Kay Lousberg "
           "(www.kaylousberg.com), CC0 1.0, https://kaylousberg.com/game-assets. Boar, hare, goat and sheep from Gobkit "
           "(gobkit.com), CC0 1.0.")


def find_texture(root: Path, name: str) -> Path:
    """Each pack keeps its texture sheet somewhere near its gltf folder; look there and one or two levels up."""
    for base in (root, root.parent, root.parent.parent):
        found = sorted(base.rglob(name))
        if found:
            return found[0]
    raise FileNotFoundError(f"{name} not found near {root}")


def inline_glb(glb_path: Path) -> tuple[dict, bytes | None]:
    """Q6: a binary glTF as JSON with its buffer inlined, its one texture as the placeholder, and that texture's PNG."""
    import struct
    b = glb_path.read_bytes()
    if b[:4] != b"glTF":
        raise ValueError(f"{glb_path} is not a .glb")
    jlen = struct.unpack_from("<I", b, 12)[0]
    g = json.loads(b[20:20 + jlen])
    off = 20 + jlen
    blen, btype = struct.unpack_from("<I4s", b, off)
    if btype != b"BIN\0":
        raise ValueError(f"{glb_path}: no binary chunk")
    raw = b[off + 8:off + 8 + blen]
    png = None
    images = g.get("images", [])
    if len(images) > 1:
        raise ValueError(f"{glb_path}: expected at most one texture")
    for im in images:
        v = g["bufferViews"][im.pop("bufferView")]
        png = raw[v.get("byteOffset", 0):v.get("byteOffset", 0) + v["byteLength"]]
        im.pop("mimeType", None)
        im["uri"] = TEXTURE_URI
    g["buffers"] = [{"byteLength": len(raw), "uri": "data:application/octet-stream;base64," + base64.b64encode(raw).decode()}]
    return g, png


def inline_model(gltf_path: Path) -> dict:
    """A glTF with its .bin buffers inlined as data URIs and its single texture as a placeholder."""
    g = json.loads(gltf_path.read_text())
    for buf in g.get("buffers", []):
        uri = buf.get("uri", "")
        if uri and not uri.startswith("data:"):
            src = gltf_path.parent / Path(uri).name          # never leave the source folder
            data = src.read_bytes()
            if len(data) != buf["byteLength"]:
                raise ValueError(f"{src}: expected {buf['byteLength']} bytes, got {len(data)}")
            buf["uri"] = "data:application/octet-stream;base64," + base64.b64encode(data).decode()
    images = g.get("images", [])
    if len(images) > 1:
        raise ValueError(f"{gltf_path}: expected at most one texture")
    for im in images:
        im.pop("bufferView", None)
        im["uri"] = TEXTURE_URI
    return g


def strip_rig(g: dict) -> dict:
    """V6: a skinned, animated glTF as a static model: no animations, no skin, and only the vertex data its meshes
    still use, in one compact buffer."""
    raw = base64.b64decode(g["buffers"][0]["uri"].split(",", 1)[1])
    g.pop("animations", None)
    g.pop("skins", None)
    for n in g.get("nodes", []):
        n.pop("skin", None)
    used = []
    for m in g["meshes"]:
        for p in m["primitives"]:
            for k in ("JOINTS_0", "WEIGHTS_0"):
                p["attributes"].pop(k, None)
            used += list(p["attributes"].values()) + ([p["indices"]] if "indices" in p else [])
    new_acc, new_views, blob, remap = [], [], bytearray(), {}
    for a in sorted(set(used)):
        acc = dict(g["accessors"][a])
        view = g["bufferViews"][acc["bufferView"]]
        start = view.get("byteOffset", 0)
        chunk = raw[start:start + view["byteLength"]]
        while len(blob) % 4:
            blob.append(0)
        new_views.append({k: v for k, v in {"buffer": 0, "byteOffset": len(blob), "byteLength": len(chunk),
                                            "byteStride": view.get("byteStride"), "target": view.get("target")}.items()
                          if v is not None})
        blob += chunk
        acc["bufferView"] = len(new_views) - 1
        remap[a] = len(new_acc)
        new_acc.append(acc)
    for m in g["meshes"]:
        for p in m["primitives"]:
            p["attributes"] = {k: remap[v] for k, v in p["attributes"].items()}
            if "indices" in p:
                p["indices"] = remap[p["indices"]]
    g["accessors"], g["bufferViews"] = new_acc, new_views
    g["buffers"] = [{"byteLength": len(blob), "uri": "data:application/octet-stream;base64," + base64.b64encode(bytes(blob)).decode()}]
    return g


def share_buffers(models: dict) -> dict:
    """V9: replace each model's inlined buffer with references to shared blobs, one per buffer view."""
    import hashlib
    blobs = {}
    for g in models.values():
        bufs = g.get("buffers", [])
        if len(bufs) != 1 or not bufs[0].get("uri", "").startswith("data:") or not g.get("bufferViews"):
            continue
        raw = base64.b64decode(bufs[0]["uri"].split(",", 1)[1])
        for v in g.get("bufferViews", []):
            chunk = raw[v.get("byteOffset", 0):v.get("byteOffset", 0) + v["byteLength"]]
            bid = hashlib.sha1(chunk).hexdigest()[:16]
            blobs.setdefault(bid, base64.b64encode(chunk).decode())
            v["blob"] = bid
            v.pop("byteOffset", None)
        g["buffers"] = [{"byteLength": 0, "shared": True}]
    return blobs


def model_bytes(bundle: dict, name: str) -> tuple[dict, bytes]:
    """A model as plain glTF JSON (views laid out in one buffer, 4-byte aligned) and that buffer's bytes."""
    g = json.loads(json.dumps(bundle["models"][name]))
    if not g.get("buffers") or not g["buffers"][0].get("shared"):
        uri = g["buffers"][0]["uri"] if g.get("buffers") else ""
        return g, base64.b64decode(uri.split(",", 1)[1]) if uri else b""
    blob = bytearray()
    for v in g["bufferViews"]:
        while len(blob) % 4:
            blob.append(0)
        v["byteOffset"] = len(blob)
        blob += base64.b64decode(bundle["blobs"][v.pop("blob")])
    g["buffers"] = [{"byteLength": len(blob)}]
    return g, bytes(blob)


def pack(roots: dict[str, Path], out: Path = BUNDLE, kinds: dict = KINDS, textures: dict = TEXTURES) -> dict:
    """roots: pack name -> its gltf folder. Models are inlined; each pack's texture is stored once."""
    models, texture_of, used, built, own = {}, {}, set(), {}, {}
    for entries in kinds.values():
        for pack_name, rel in entries:
            name = Path(rel).name.lstrip("@")
            if rel.startswith("@"):                        # V9: assembled from a modular kit
                from civsim.sim import village
                built = built or village.houses(roots[pack_name])
                models[name] = built[name]
                texture_of[name] = pack_name
                continue
            if textures.get(pack_name) == "*":         # one texture per model, from the .glb itself
                models[name], png = inline_glb(roots[pack_name] / f"{rel}.glb")
                if png is not None:
                    if not png.startswith(b"\x89PNG"):
                        raise ValueError(f"{rel}: its texture is not a PNG")
                    own[f"{pack_name}:{name}"] = base64.b64encode(png).decode()
                    texture_of[name] = f"{pack_name}:{name}"
            else:
                models[name] = inline_model(roots[pack_name] / f"{rel}.gltf")
                texture_of[name] = pack_name
                used.add(pack_name)
            if pack_name in STATIC:
                models[name] = strip_rig(models[name])
    tex = dict(own)
    for pack_name in sorted(p for p in used if textures.get(p) and textures[p] != "*"):
        png = find_texture(roots[pack_name], textures[pack_name]).read_bytes()
        if not png.startswith(b"\x89PNG"):
            raise ValueError(f"{textures[pack_name]} is not a PNG")
        tex[pack_name] = base64.b64encode(png).decode()
    blobs = share_buffers(models)
    bundle = {"credits": CREDITS, "textures": tex, "texture_of": texture_of,
              "kinds": {k: [Path(rel).name.lstrip("@") for _, rel in v] for k, v in kinds.items()}, "models": models, "blobs": blobs}
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(bundle, separators=(",", ":")))
    return bundle


def bundle_js() -> str:
    """The bundle as a JS literal for the viewer's placeholder, or null when there is none."""
    if not BUNDLE.exists():
        return "null"
    return BUNDLE.read_text().replace("</", "<\\/")


def fill(html: str) -> str:
    return html.replace(PLACEHOLDER, bundle_js())


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description="Pack glTF models into the 3D viewer's asset bundle.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("pack")
    for name in TEXTURES:
        p.add_argument(f"--{name}", required=True, help=f"the {name} pack's gltf folder")
    p.add_argument("-o", "--out", default=str(BUNDLE))
    args = ap.parse_args(argv)
    b = pack({name: Path(getattr(args, name)) for name in TEXTURES}, Path(args.out))
    size = Path(args.out).stat().st_size
    print(f"wrote {args.out}: {len(b['models'])} models, {size // 1024} KB")


if __name__ == "__main__":
    main()
