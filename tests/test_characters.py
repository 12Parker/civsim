"""M21: animated people from the KayKit Adventurers 2.0 pack (CC0), packed into a kit."""
import json
import struct

import pytest

from civsim.sim import characters as C
from civsim.sim.replay import VIEWER_3D, write_html


def kit():
    return json.loads(C.KIT.read_text())


def ibms(path):
    g, binc = C.read_glb(path)
    skin = g["skins"][0]
    acc = g["accessors"][skin["inverseBindMatrices"]]
    bv = g["bufferViews"][acc["bufferView"]]
    start = bv.get("byteOffset", 0) + acc.get("byteOffset", 0)
    vals = struct.unpack(f"<{16 * acc['count']}f", binc[start:start + 64 * acc["count"]])
    return {g["nodes"][j]["name"]: vals[16 * i:16 * i + 16] for i, j in enumerate(skin["joints"])}


def test_kit_lists_outfits_heads_and_clips_and_is_credited():
    k = kit()
    assert set(k["outfits"]) == set(C.OUTFITS) and set(k["heads"]) == set(C.HEADS)
    assert {"Idle_A", "Walking_A", "PickUp", "Throw", "Death_A"} <= set(k["clips"])
    assert "CC0" in k["credits"]
    assert (C.KIT_DIR / "KAYKIT_ADVENTURERS_LICENSE.txt").read_text().count("CC0") >= 1
    total = sum((C.KIT_DIR / f).stat().st_size for f in k["files"])
    assert total < 5_000_000


def test_packed_files_hold_exactly_the_kept_meshes_and_clips():
    k = kit()
    for name in sorted(set(C.OUTFITS) | set(C.HEADS)):
        g, binc = C.read_glb(C.KIT_DIR / f"{name}.glb")
        meshes = {m["name"] for m in g["meshes"]}
        want = ({f"{name}_{p}" for p in C.PARTS} if name in C.OUTFITS else set()) | {f"{name}_Head"}
        want |= {mesh for owner, mesh in C.ACCESSORIES.values() if owner == name}
        assert meshes == want, name
        assert len(binc) >= g["buffers"][0]["byteLength"]
        for bv in g["bufferViews"]:                       # every view lies inside the packed buffer
            assert bv["byteOffset"] + bv["byteLength"] <= len(binc)
    for f in {v for v in k["clips"].values()}:
        g, _ = C.read_glb(C.KIT_DIR / f)
        want = C.ANIMATION_CLIPS["Rig_Medium_" + f[5:-4]] if f.startswith("Anim_") else C.CLIPS[f[:-4]]
        assert "meshes" not in g and {a["name"] for a in g["animations"]} == set(want)


def test_every_part_shares_one_bind_pose():
    """What makes mixing heads and outfits safe: identical inverse bind matrices for every bone."""
    base = ibms(C.KIT_DIR / "Barbarian.glb")
    for name in sorted(set(C.OUTFITS) | set(C.HEADS)):
        other = ibms(C.KIT_DIR / f"{name}.glb")
        assert set(other) == set(base)
        assert max(abs(a - b) for bone in base for a, b in zip(base[bone], other[bone])) < 1e-6, name


def _tiny():
    """Two one-triangle meshes and one animation, in one buffer."""
    tri = struct.pack("<9f", 0, 0, 0, 1, 0, 0, 0, 1, 0)
    times, values = struct.pack("<2f", 0, 1), struct.pack("<6f", 0, 0, 0, 1, 1, 1)
    binc = tri + tri + times + values
    g = {"asset": {"version": "2.0"}, "scenes": [{"nodes": [0, 1]}],
         "nodes": [{"name": "A", "mesh": 0}, {"name": "B", "mesh": 1}],
         "meshes": [{"name": "A", "primitives": [{"attributes": {"POSITION": 0}}]},
                    {"name": "B", "primitives": [{"attributes": {"POSITION": 1}}]}],
         "accessors": [{"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3"},
                       {"bufferView": 1, "componentType": 5126, "count": 3, "type": "VEC3"},
                       {"bufferView": 2, "componentType": 5126, "count": 2, "type": "SCALAR"},
                       {"bufferView": 3, "componentType": 5126, "count": 2, "type": "VEC3"}],
         "bufferViews": [{"buffer": 0, "byteOffset": 0, "byteLength": 36},
                         {"buffer": 0, "byteOffset": 36, "byteLength": 36},
                         {"buffer": 0, "byteOffset": 72, "byteLength": 8},
                         {"buffer": 0, "byteOffset": 80, "byteLength": 24}],
         "buffers": [{"byteLength": len(binc)}],
         "animations": [{"name": "Wave", "channels": [{"sampler": 0, "target": {"node": 1, "path": "translation"}}],
                         "samplers": [{"input": 2, "output": 3}]}]}
    return g, binc


def test_compact_keeps_named_meshes_and_repacks_the_buffer():
    g, binc = _tiny()
    g2, b2 = C.compact(g, binc, {"B"}, set())
    assert [m["name"] for m in g2["meshes"]] == ["B"] and "animations" not in g2
    assert "mesh" not in g2["nodes"][0] and g2["nodes"][1]["mesh"] == 0
    assert len(b2) == 36 and b2 == binc[36:72]
    g3, b3 = C.compact(g, binc, set(), {"Wave"})
    assert "meshes" not in g3 and g3["animations"][0]["samplers"][0] == {"input": 0, "output": 1}
    assert b3 == binc[72:104]


def test_glb_round_trip(tmp_path):
    g, binc = _tiny()
    p = tmp_path / "t.glb"
    p.write_bytes(C.write_glb(g, binc))
    g2, b2 = C.read_glb(p)
    assert g2 == g and b2[:len(binc)] == binc
    (tmp_path / "bad.glb").write_bytes(b"nope" + p.read_bytes()[4:])
    with pytest.raises(ValueError, match="not a glTF"):
        C.read_glb(tmp_path / "bad.glb")


def test_fill_modes(monkeypatch, tmp_path):
    html = "const C = /*__CHARACTERS__*/null;"
    assert C.fill(html, "none") == "const C = null;"
    assert C.fill(html, "fetch") == 'const C = "FETCH";'
    embedded = C.fill(html, "embed")
    assert '"data":{' in embedded and "Rig_Medium_General.glb" in embedded
    with pytest.raises(ValueError):
        C.fill(html, "maybe")
    monkeypatch.setattr(C, "KIT", tmp_path / "none.json")
    assert C.fill(html, "embed") == "const C = null;"


def test_replays_embed_people_only_on_request(tmp_path):
    replay = {"meta": {}, "frames": []}
    plain = write_html(replay, tmp_path / "a.html", VIEWER_3D).read_text()
    assert "const CHARACTERS = null;" in plain
    full = write_html(replay, tmp_path / "b.html", VIEWER_3D, characters=True).read_text()
    assert "const CHARACTERS = {" in full
    assert len(full) - len(plain) < 6_500_000          # 4.3 MB kit (work and rest clips; Mage, Knight, Engineer) as base64


def test_joint_order_differs_so_heads_are_bound_by_bone_name():
    """Same bones, different order per file: a head's skin weights index its own file's list, so binding
    it to another character's skeleton as-is tears it off (seen live). The viewer must remap by name."""
    orders = {}
    for name in sorted(set(C.OUTFITS) | set(C.HEADS)):
        g, _ = C.read_glb(C.KIT_DIR / f"{name}.glb")
        orders[name] = [g["nodes"][j]["name"] for j in g["skins"][0]["joints"]]
    assert len({tuple(o) for o in orders.values()}) > 1           # the trap is real
    assert all(sorted(o) == sorted(orders["Barbarian"]) for o in orders.values())
    viewer = VIEWER_3D.read_text()
    assert "src.skeleton.bones.map((b) => byName[b.name])" in viewer


def test_read_gltf_inlines_the_buffer_and_images(tmp_path):
    g, binc = _tiny()
    (tmp_path / "t.bin").write_bytes(binc)
    g["buffers"] = [{"uri": "t.bin", "byteLength": len(binc)}]
    g["images"] = [{"uri": "t.png"}]
    (tmp_path / "t.png").write_bytes(b"\x89PNG\r\n\x1a\nxx")
    (tmp_path / "t.gltf").write_text(json.dumps(g))
    g2, b2 = C.read_gltf(tmp_path / "t.gltf")
    assert "uri" not in g2["buffers"][0] and g2["buffers"][0]["byteLength"] == len(b2)
    view = g2["bufferViews"][g2["images"][0]["bufferView"]]
    assert b2[view["byteOffset"]:view["byteOffset"] + view["byteLength"]] == b"\x89PNG\r\n\x1a\nxx"
    assert b2[:len(binc)] == binc and g2["images"][0]["mimeType"] == "image/png"


def test_kit_has_props_accessories_and_styles():
    k = kit()
    assert set(k["accessories"]) == set(C.ACCESSORIES) and set(k["props"]) == set(C.PROPS) | set(C.TOOLS)
    assert k["props"]["spear"]["scale"] == 3.0 and k["props"]["axe_copper"]["tint"] == "copper"
    assert k["accessories"]["cape"]["tint"] == "hide"
    for p in k["props"].values():
        g, _ = C.read_glb(C.KIT_DIR / p["file"])
        assert g["meshes"] and g["images"]
    for name, (owner, mesh) in C.ACCESSORIES.items():
        g, _ = C.read_glb(C.KIT_DIR / f"{owner}.glb")
        assert mesh in {m["name"] for m in g["meshes"]}
    on_disk = {f.name for f in C.KIT_DIR.iterdir() if f.suffix in (".glb", ".png")}
    assert on_disk == set(k["files"])                    # no stale files from older packs


# ---------------------------------------------------------------- KayKit Character Animations (work and rest)

def test_animation_clips_are_merged_into_the_kit():
    k = kit()
    for name, clips in C.ANIMATION_CLIPS.items():
        fname = f"Anim_{name.removeprefix('Rig_Medium_')}.glb"
        assert fname in k["files"] and (C.KIT_DIR / fname).exists(), fname
        assert all(k["clips"][c] == fname for c in clips)
    assert C.ANIMATION_CREDITS in k["credits"]
    assert "CC0" in (C.KIT_DIR / "KAYKIT_ANIMATIONS_LICENSE.txt").read_text()


def test_merged_clips_only_move_bones_people_have():
    rig, _ = C.read_glb(C.KIT_DIR / kit()["clips"]["Idle_A"])
    bones = {n.get("name") for n in rig["nodes"]}
    for f in {f for f in kit()["clips"].values() if f.startswith("Anim_")}:
        g, _ = C.read_glb(C.KIT_DIR / f)
        targets = {g["nodes"][ch["target"]["node"]]["name"] for a in g["animations"] for ch in a["channels"]}
        assert targets <= bones, (f, targets - bones)


def test_add_animations_needs_a_packed_kit_and_the_same_rig(tmp_path):
    with pytest.raises(SystemExit):
        C.add_animations(tmp_path / "nowhere", tmp_path)


def test_a_repack_keeps_the_merged_clips():
    import inspect
    src = inspect.getsource(C.pack)
    assert 'startswith("Anim_")' in src                        # not deleted, and kept in kit.json


def test_the_viewer_picks_clips_from_what_people_do():
    page = VIEWER_3D.read_text()
    for clip in ("Chopping", "Pickaxing", "Digging", "Fishing_Cast", "Fishing_Idle", "Sit_Floor_Down", "Lie_Down",
                 "Hammering", "Sawing", "Sneaking", "Waving", "Cheering", "Ranged_Magic_Spellcasting"):
        assert f'"{clip}"' in page, clip
        assert clip in kit()["clips"], clip                    # every clip the viewer asks for is in the kit
    assert "Sit_Floor_Idle: \"Sit_Floor_StandUp\"" in page   # people get up before doing something else
    assert 'timeOfDay(f.turn).word === "night"' in page          # lie down at night, sit by day


def test_tools_in_hand_for_the_task():
    # V10 of docs/visual-plan.md: hammer, shovel, spear, torch and book from the other KayKit packs; a pickaxe drawn
    k = json.loads((C.KIT_DIR / "kit.json").read_text())
    for name in C.TOOLS:
        assert name in k["props"] and (C.KIT_DIR / k["props"][name]["file"]).exists(), name
    page = (C.KIT_DIR.parents[1] / "world3d.html").read_text()
    for needle in ("function taskTools(act, p, culture)", "KIT.props.t_pick = { scene: pickaxe()",
                   "a.culture = taskTools(act, p, p.culture);"):
        assert needle in page, needle
