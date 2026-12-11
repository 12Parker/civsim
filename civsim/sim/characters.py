"""Animated people for the 3D viewer, from the KayKit Adventurers 2.0 pack (CC0, Kay Lousberg).

Every Medium character in the pack shares one 23-bone rig with identical bind poses (checked: the
inverse bind matrices of all 8 characters and the animation rig match exactly). So a person can be
assembled from parts of different characters: one outfit (body, arms, legs) and any head, all bound
to one skeleton, animated by the shared clips.

`pack` keeps only what the viewer uses and drops the rest (hats, helmets, guns, the mannequin in the
animation files, unused clips), compacting each glb's binary buffer:

    python -m civsim.sim.characters pack <unzipped KayKit_Adventurers_2.0_SOURCE folder>

It writes viewer/assets/characters/: one glb per source file, plus kit.json describing outfits,
heads and clips. The live server serves that folder; 3D replays embed it with --characters.

More clips come from KayKit Character Animations 1.1 (CC0, made for the same Medium rig), merged in with

    python -m civsim.sim.characters animations <unzipped KayKit_Character_Animations_1.1 folder>

which adds the clips in ANIMATION_CLIPS as Anim_*.glb files and lists them in kit.json.
Standard library only.
"""
from __future__ import annotations

import base64
import json
import struct
from pathlib import Path

KIT_DIR = Path(__file__).resolve().parents[2] / "viewer" / "assets" / "characters"
KIT = KIT_DIR / "kit.json"
PLACEHOLDER = "/*__CHARACTERS__*/null"

OUTFITS = ["Barbarian", "Druid", "Ranger", "Rogue", "Mage", "Knight", "Engineer"]   # body, arms and legs (Mage: only masters, A3; Knight and Engineer: V7)
HEADS = ["Barbarian", "Druid", "Ranger", "Rogue", "Mage", "Knight", "Engineer"]
PARTS = ("Body", "ArmLeft", "ArmRight", "LegLeft", "LegRight")
CLIPS = {   # file -> clips kept
    "Rig_Medium_General": ["Idle_A", "Idle_B", "Interact", "PickUp", "Use_Item", "Throw", "Hit_A",
                           "Death_A", "Spawn_Ground"],
    "Rig_Medium_MovementBasic": ["Walking_A", "Walking_C", "Running_A"],
}
# Work, rest and movement from KayKit Character Animations 1.1, for what people do in the sim
ANIMATION_CLIPS = {
    "Rig_Medium_Tools": ["Chopping", "Digging", "Pickaxing", "Hammering", "Sawing", "Working_A", "Working_B",
                         "Fishing_Cast", "Fishing_Idle", "Fishing_Reeling", "Fishing_Catch"],
    "Rig_Medium_Simulation": ["Sit_Floor_Down", "Sit_Floor_Idle", "Sit_Floor_StandUp", "Lie_Down", "Lie_Idle",
                              "Lie_StandUp", "Waving", "Cheering"],
    "Rig_Medium_MovementAdvanced": ["Sneaking", "Crouching"],
    "Rig_Medium_CombatRanged": ["Ranged_Bow_Release", "Ranged_Magic_Spellcasting"],
}
ANIMATION_CREDITS = "Work, rest and movement: KayKit Character Animations 1.1 by Kay Lousberg, CC0 1.0."
# M23: worn and carried. Accessories are skinned to the shared rig; props hang from the hand-slot bones.
ACCESSORIES = {"bear_hat": ("Barbarian", "Barbarian_BearHat"), "backpack": ("Druid", "Druid_Backpack"),
               "quiver": ("Ranger", "Ranger_Quiver"), "cape": ("Ranger", "Ranger_Cape")}
PROPS = {   # prop -> (model, scale, tint): no spear in the pack, so a long arrow scaled up stands in
    "axe": ("axe_1handed", 1.0, None), "axe_copper": ("axe_1handed", 1.0, "copper"), "spear": ("arrow_bow", 3.0, None),
    "knife": ("dagger", 1.0, None), "rod": ("druid_staff", 1.0, None), "bow": ("bow_withString", 1.0, None),
    "wand": ("wand", 1.0, None)}
ACCESSORY_TINT = {"cape": "hide"}                 # the Ranger's blue cape, worn as a hide cloak
STYLE_SUFFIXES = ("alt_A", "alt_B", "alt_C")     # band styles 1-3; style 0 is the outfit's own texture
CREDITS = ("People: KayKit Adventurers 2.0 by Kay Lousberg (www.kaylousberg.com), CC0 1.0. "
           "Outfits and heads mixed on the shared Medium rig.")


# ---------------------------------------------------------------- glb reading and writing

def read_glb(path: Path) -> tuple[dict, bytes]:
    b = Path(path).read_bytes()
    magic, version, total = struct.unpack("<4sII", b[:12])
    if magic != b"glTF" or version != 2:
        raise ValueError(f"{path}: not a glTF 2.0 binary")
    jlen, jtype = struct.unpack("<II", b[12:20])
    if jtype != 0x4E4F534A:
        raise ValueError(f"{path}: first chunk is not JSON")
    g = json.loads(b[20:20 + jlen])
    off = 20 + jlen
    binc = b""
    if off < total:
        blen, btype = struct.unpack("<II", b[off:off + 8])
        if btype != 0x004E4942:
            raise ValueError(f"{path}: second chunk is not BIN")
        binc = b[off + 8:off + 8 + blen]
    return g, binc


def write_glb(g: dict, binc: bytes) -> bytes:
    j = json.dumps(g, separators=(",", ":")).encode()
    j += b" " * (-len(j) % 4)
    binc += b"\x00" * (-len(binc) % 4)
    total = 12 + 8 + len(j) + (8 + len(binc) if binc else 0)
    out = struct.pack("<4sII", b"glTF", 2, total) + struct.pack("<II", len(j), 0x4E4F534A) + j
    if binc:
        out += struct.pack("<II", len(binc), 0x004E4942) + binc
    return out


def read_gltf(path: Path) -> tuple[dict, bytes]:
    """A .gltf with an external .bin and image files, as (json, one binary buffer) ready for write_glb."""
    path = Path(path)
    g = json.loads(path.read_text())
    if len(g.get("buffers", [])) != 1:
        raise ValueError(f"{path}: expected one buffer")
    binc = bytearray((path.parent / Path(g["buffers"][0]["uri"]).name).read_bytes())
    for im in g.get("images", []):
        if "uri" not in im:
            continue
        data = (path.parent / Path(im.pop("uri")).name).read_bytes()
        binc += b"\x00" * (-len(binc) % 4)
        g["bufferViews"].append({"buffer": 0, "byteOffset": len(binc), "byteLength": len(data)})
        binc += data
        im["bufferView"] = len(g["bufferViews"]) - 1
        im.setdefault("mimeType", "image/png")
    g["buffers"] = [{"byteLength": len(binc)}]
    return g, bytes(binc)


def compact(g: dict, binc: bytes, keep_meshes: set[str], keep_clips: set[str]) -> tuple[dict, bytes]:
    """Drop meshes and animations not named, then everything only they used, and repack the buffer."""
    g = json.loads(json.dumps(g))
    if any("sparse" in a for a in g.get("accessors", [])):
        raise ValueError("sparse accessors aren't supported")
    meshes = g.get("meshes", [])
    mesh_map = {}
    kept_meshes = []
    for i, m in enumerate(meshes):
        if m.get("name") in keep_meshes:
            mesh_map[i] = len(kept_meshes)
            kept_meshes.append(m)
    for node in g.get("nodes", []):
        if "mesh" in node:
            if node["mesh"] in mesh_map:
                node["mesh"] = mesh_map[node["mesh"]]
            else:
                node.pop("mesh")
                node.pop("skin", None)
    g["meshes"] = kept_meshes
    g["animations"] = [a for a in g.get("animations", []) if a.get("name") in keep_clips]
    if not g["animations"]:
        g.pop("animations")
    if not kept_meshes:
        g.pop("meshes")
        for k in ("materials", "textures", "images", "samplers"):
            g.pop(k, None)

    used_acc: list[int] = []

    def use(i):
        if i is not None and i not in used_acc:
            used_acc.append(i)
    for m in kept_meshes:
        for p in m["primitives"]:
            for a in p["attributes"].values():
                use(a)
            use(p.get("indices"))
            for t in p.get("targets", []):
                for a in t.values():
                    use(a)
    for s in g.get("skins", []):
        use(s.get("inverseBindMatrices"))
    for a in g.get("animations", []):
        for s in a["samplers"]:
            use(s["input"])
            use(s["output"])
    acc_map = {old: new for new, old in enumerate(sorted(used_acc))}
    accessors = [g["accessors"][old] for old in sorted(used_acc)]

    used_bv = sorted({a["bufferView"] for a in accessors if "bufferView" in a}
                     | {im["bufferView"] for im in g.get("images", []) if "bufferView" in im})
    views, new_bin, bv_map = [], bytearray(), {}
    for old in used_bv:
        bv = dict(g["bufferViews"][old])
        start, length = bv.get("byteOffset", 0), bv["byteLength"]
        new_bin += b"\x00" * (-len(new_bin) % 4)
        bv["byteOffset"] = len(new_bin)
        bv["buffer"] = 0
        new_bin += binc[start:start + length]
        bv_map[old] = len(views)
        views.append(bv)
    for a in accessors:
        if "bufferView" in a:
            a["bufferView"] = bv_map[a["bufferView"]]
    for im in g.get("images", []):
        if "bufferView" in im:
            im["bufferView"] = bv_map[im["bufferView"]]

    for m in kept_meshes:
        for p in m["primitives"]:
            p["attributes"] = {k: acc_map[v] for k, v in p["attributes"].items()}
            if "indices" in p:
                p["indices"] = acc_map[p["indices"]]
            if "targets" in p:
                p["targets"] = [{k: acc_map[v] for k, v in t.items()} for t in p["targets"]]
    for s in g.get("skins", []):
        if "inverseBindMatrices" in s:
            s["inverseBindMatrices"] = acc_map[s["inverseBindMatrices"]]
    for a in g.get("animations", []):
        for s in a["samplers"]:
            s["input"], s["output"] = acc_map[s["input"]], acc_map[s["output"]]
    g["accessors"], g["bufferViews"] = accessors, views
    g["buffers"] = [{"byteLength": len(new_bin)}]
    return g, bytes(new_bin)


# ---------------------------------------------------------------- the kit

def pack(src: Path, out_dir: Path = KIT_DIR) -> dict:
    src = Path(src)
    out_dir.mkdir(parents=True, exist_ok=True)
    files, outfits, heads = {}, {}, {}
    accessories = {}
    for acc, (owner, mesh) in ACCESSORIES.items():
        accessories[acc] = {"file": f"{owner}.glb", "mesh": mesh, "tint": ACCESSORY_TINT.get(acc)}
    for name in sorted(set(OUTFITS) | set(HEADS)):
        keep = {mesh for owner, mesh in ACCESSORIES.values() if owner == name}
        if name in OUTFITS:
            keep |= {f"{name}_{p}" for p in PARTS}
            outfits[name] = {"file": f"{name}.glb", "meshes": [f"{name}_{p}" for p in PARTS]}
        if name in HEADS:
            keep.add(f"{name}_Head")
            heads[name] = {"file": f"{name}.glb", "mesh": f"{name}_Head"}
        g, binc = read_glb(src / "Characters" / "gltf" / f"{name}.glb")
        missing = keep - {m["name"] for m in g.get("meshes", [])}
        if missing:
            raise ValueError(f"{name}.glb lacks {sorted(missing)}")
        files[f"{name}.glb"] = write_glb(*compact(g, binc, keep, set()))
    clips = {}
    for name, wanted in CLIPS.items():
        g, binc = read_glb(src / "Animations" / "gltf" / "Rig_Medium" / f"{name}.glb")
        missing = set(wanted) - {a["name"] for a in g.get("animations", [])}
        if missing:
            raise ValueError(f"{name}.glb lacks clips {sorted(missing)}")
        files[f"{name}.glb"] = write_glb(*compact(g, binc, set(), set(wanted)))
        for c in wanted:
            clips[c] = f"{name}.glb"
    props = {}
    for prop, (model, scale, tint) in PROPS.items():
        fname = f"prop_{model}.glb"
        if fname not in files:
            files[fname] = write_glb(*read_gltf(src / "Assets" / "gltf" / f"{model}.gltf"))
        props[prop] = {"file": fname, "scale": scale, "tint": tint}
    for name in OUTFITS:
        outfits[name]["styles"] = []
        for suffix in STYLE_SUFFIXES:
            png = f"{name.lower()}_texture_{suffix}.png"
            data = (src / "Textures" / png).read_bytes()
            if not data.startswith(b"\x89PNG"):
                raise ValueError(f"{png} is not a PNG")
            files[png] = data
            outfits[name]["styles"].append(png)
    for old in out_dir.glob("*"):                 # drop files a previous pack wrote that this one doesn't
        if old.suffix in (".glb", ".png") and old.name not in files and not old.name.startswith("Anim_"):
            old.unlink()
    for fname, data in files.items():
        (out_dir / fname).write_bytes(data)
    if KIT.exists() and out_dir == KIT_DIR:       # keep clips merged from the animations pack
        old = json.loads(KIT.read_text())
        extra = {c: f for c, f in old.get("clips", {}).items() if f.startswith("Anim_") and (out_dir / f).exists()}
        clips.update(extra)
        files.update({f: (out_dir / f).read_bytes() for f in set(extra.values())})
    kit = {"credits": CREDITS, "rig": "Medium", "outfits": outfits, "heads": heads, "clips": clips,
           "accessories": accessories, "props": props, "files": sorted(files)}
    (out_dir / "kit.json").write_text(json.dumps(kit, indent=1) + "\n")
    lic = src / "License.txt"
    if lic.exists():
        (out_dir / "KAYKIT_ADVENTURERS_LICENSE.txt").write_text(lic.read_text(errors="replace"))
    return kit


def add_animations(src: Path, out_dir: Path = KIT_DIR) -> dict:
    """Merge the clips in ANIMATION_CLIPS from KayKit Character Animations into an already packed kit."""
    src, kit_path = Path(src), out_dir / "kit.json"
    if not kit_path.exists():
        raise SystemExit("pack the characters first (python -m civsim.sim.characters pack ...)")
    kit = json.loads(kit_path.read_text())
    rig = read_glb(out_dir / kit["clips"]["Idle_A"])[0]
    bones = {n.get("name") for n in rig["nodes"]}
    for name, wanted in ANIMATION_CLIPS.items():
        g, binc = read_glb(src / "Animations" / "gltf" / "Rig_Medium" / f"{name}.glb")
        missing = set(wanted) - {a["name"] for a in g.get("animations", [])}
        if missing:
            raise ValueError(f"{name}.glb lacks clips {sorted(missing)}")
        targets = {g["nodes"][c["target"]["node"]]["name"] for a in g["animations"] if a["name"] in wanted
                   for c in a["channels"]}
        if targets - bones:                       # same rig, or the clips would move bones people don't have
            raise ValueError(f"{name}.glb animates bones our rig lacks: {sorted(targets - bones)}")
        fname = f"Anim_{name.removeprefix('Rig_Medium_')}.glb"
        (out_dir / fname).write_bytes(write_glb(*compact(g, binc, set(), set(wanted))))
        for c in wanted:
            kit["clips"][c] = fname
        if fname not in kit["files"]:
            kit["files"] = sorted(kit["files"] + [fname])
    if ANIMATION_CREDITS not in kit["credits"]:
        kit["credits"] += " " + ANIMATION_CREDITS
    kit_path.write_text(json.dumps(kit, indent=1) + "\n")
    lic = src / "License.txt"
    if lic.exists():
        (out_dir / "KAYKIT_ANIMATIONS_LICENSE.txt").write_text(lic.read_text(errors="replace"))
    return kit


def kit_js() -> str:
    """The kit with every glb inlined as base64, as a JS literal (for self-contained replays)."""
    if not KIT.exists():
        return "null"
    kit = json.loads(KIT.read_text())
    kit["data"] = {f: base64.b64encode((KIT_DIR / f).read_bytes()).decode() for f in kit["files"]}
    return json.dumps(kit, separators=(",", ":")).replace("</", "<\\/")


def fill(html: str, mode: str) -> str:
    """mode "embed": inline the kit (replays with --characters); "fetch": the page loads it from
    /assets/characters/ (live server); "none": pegs only. Without a packed kit it is always "none"."""
    if mode not in ("embed", "fetch", "none"):
        raise ValueError(f"unknown mode {mode}")
    if not KIT.exists() or mode == "none":
        return html.replace(PLACEHOLDER, "null")
    return html.replace(PLACEHOLDER, kit_js() if mode == "embed" else '"FETCH"')


# V10: tools in hand while working, from the other KayKit packs: (pack, path in its gltf folder, scale)
# (scales bring the hex pack's tiny unit tools up to the Adventurers' axe, 1.24 long)
TOOLS = {"t_hammer": ("hex", "units/neutral/hammer", 4.0), "t_shovel": ("hex", "units/neutral/shovel", 3.5),
         "t_spear": ("hex", "units/neutral/spear", 3.7), "t_torch": ("dungeon", "torch_lit", 0.9),
         "t_book": ("adv", "spellbook_open", 0.55)}


def add_tools(roots: dict[str, Path], out_dir: Path = KIT_DIR) -> dict:
    """Merge TOOLS into an already packed kit as props (each a small glb with its pack's texture inside)."""
    kit_path = out_dir / "kit.json"
    if not kit_path.exists():
        raise SystemExit("pack the characters first (python -m civsim.sim.characters pack ...)")
    kit = json.loads(kit_path.read_text())
    for name, (pack_name, rel, scale) in TOOLS.items():
        fname = f"tool_{Path(rel).name}.glb"
        (out_dir / fname).write_bytes(write_glb(*read_gltf(Path(roots[pack_name]) / f"{rel}.gltf")))
        kit["props"][name] = {"file": fname, "scale": scale, "tint": None}
        if fname not in kit["files"]:
            kit["files"] = sorted(kit["files"] + [fname])
    kit_path.write_text(json.dumps(kit, indent=1) + "\n")
    return kit


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description="Pack KayKit Adventurers characters for the 3D viewer.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("pack")
    p.add_argument("src", help="the unzipped KayKit_Adventurers_2.0_SOURCE folder")
    p.add_argument("-o", "--out", default=str(KIT_DIR))
    a = sub.add_parser("animations")
    a.add_argument("src", help="the unzipped KayKit_Character_Animations_1.1 folder")
    t = sub.add_parser("tools")
    for name in ("hex", "dungeon", "adv"):
        t.add_argument(f"--{name}", required=True, help=f"the {name} pack's gltf folder")
    args = ap.parse_args(argv)
    if args.cmd == "tools":
        kit = add_tools({"hex": args.hex, "dungeon": args.dungeon, "adv": args.adv})
        size = sum((KIT_DIR / f).stat().st_size for f in kit["files"] if f.startswith("tool_"))
        print(f"added {len(TOOLS)} tools in {size // 1024} KB")
        return
    if args.cmd == "animations":
        kit = add_animations(Path(args.src))
        added = [c for c, f in kit["clips"].items() if f.startswith("Anim_")]
        size = sum((KIT_DIR / f).stat().st_size for f in set(kit["clips"].values()) if f.startswith("Anim_"))
        print(f"added {len(added)} clips in {size // 1024} KB; the kit now has {len(kit['clips'])} clips")
        return
    kit = pack(Path(args.src), Path(args.out))
    total = sum((Path(args.out) / f).stat().st_size for f in kit["files"])
    print(f"wrote {args.out}: {len(kit['outfits'])} outfits, {len(kit['heads'])} heads, "
          f"{len(kit['clips'])} clips, {total // 1024} KB")


if __name__ == "__main__":
    main()
