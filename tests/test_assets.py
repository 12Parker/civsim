"""M16: CC0 model assets for the 3D viewer, packed into one self-contained bundle."""
import base64
import json

import pytest

from civsim.sim import assets
from civsim.sim.replay import PLACEHOLDER, VIEWER, VIEWER_3D, write_html


def test_vendored_bundle_is_self_contained_and_credited():
    b = json.loads(assets.BUNDLE.read_text())
    assert "CC0" in b["credits"] and "Kay Lousberg" in b["credits"] and "Quaternius" in b["credits"]
    assert set(b["textures"]) == {"hex", "res", "dungeon", "forest"} | {f"gobkit:{n}" for n in ("Boar", "Hare", "Goat", "Sheep")}   # (animals: no texture; Q6: Gobkit models each their own)
    assert "Gobkit" in b["credits"]
    assert all(base64.b64decode(t).startswith(b"\x89PNG") for t in b["textures"].values())
    assert {"tree", "stump", "rock", "b_hut", "b_storehouse", "b_farm", "f_bed", "stack_planks"} <= set(b["kinds"])
    assert set(b["kinds"]) == set(assets.KINDS)
    for kind in ("b_hut", "b_storehouse", "b_granary", "b_market"):          # one variant per band colour
        assert [n.rsplit("_", 1)[1] for n in b["kinds"][kind]] == list(assets.COLOURS)
    for names in b["kinds"].values():
        for name in names:
            g = b["models"][name]
            assert b["texture_of"][name] in b["textures"] or not g.get("images")      # untextured (animals) need none
            assert g["buffers"][0].get("shared") and all(v["blob"] in b["blobs"] for v in g["bufferViews"])
            assert all(im["uri"] == assets.TEXTURE_URI for im in g.get("images", []))
    assert (assets.ASSETS_DIR / "KAYKIT_LICENSE.txt").exists()
    assert assets.BUNDLE.stat().st_size < 11_000_000     # V9: shared buffers took it from 15.3 to 9.5 MB


def _tiny_model(folder, name="cube", data=b"\x00" * 12, byte_length=12):
    (folder / f"{name}.bin").write_bytes(data)
    (folder / f"{name}.gltf").write_text(json.dumps({
        "asset": {"version": "2.0"}, "buffers": [{"uri": f"{name}.bin", "byteLength": byte_length}],
        "images": [{"uri": "tex.png", "mimeType": "image/png"}]}))
    (folder / "tex.png").write_bytes(b"\x89PNG\r\n\x1a\nrest")


def test_pack_inlines_buffers_and_stores_each_packs_texture_once(tmp_path):
    a, c = tmp_path / "a", tmp_path / "c"
    a.mkdir(), c.mkdir()
    _tiny_model(a), _tiny_model(a, "ball"), _tiny_model(c, "chair")
    out = tmp_path / "bundle.json"
    b = assets.pack({"a": a, "c": c}, out, kinds={"rock": [("a", "cube"), ("a", "ball")], "f_chair": [("c", "chair")]},
                    textures={"a": "tex.png", "c": "tex.png"})
    g, raw = assets.model_bytes(b, "cube")
    assert raw == b"\x00" * 12
    assert g["images"][0]["uri"] == "TEXTURE"
    assert b["kinds"] == {"rock": ["cube", "ball"], "f_chair": ["chair"]}
    assert b["texture_of"] == {"cube": "a", "ball": "a", "chair": "c"} and set(b["textures"]) == {"a", "c"}
    assert json.loads(out.read_text()) == b


def test_pack_rejects_truncated_buffers_and_non_png(tmp_path):
    _tiny_model(tmp_path, byte_length=99)
    with pytest.raises(ValueError, match="expected 99 bytes"):
        assets.pack({"a": tmp_path}, tmp_path / "b.json", kinds={"rock": [("a", "cube")]}, textures={"a": "tex.png"})
    _tiny_model(tmp_path)
    (tmp_path / "tex.png").write_bytes(b"GIF89a")
    with pytest.raises(ValueError, match="not a PNG"):
        assets.pack({"a": tmp_path}, tmp_path / "b.json", kinds={"rock": [("a", "cube")]}, textures={"a": "tex.png"})


def test_buffer_uris_cannot_leave_the_source_folder(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    (tmp_path / "secret.bin").write_bytes(b"x" * 4)
    (src / "evil.gltf").write_text(json.dumps({"buffers": [{"uri": "../secret.bin", "byteLength": 4}]}))
    with pytest.raises(FileNotFoundError):
        assets.inline_model(src / "evil.gltf")


def test_3d_pages_embed_the_bundle_and_the_2d_page_does_not(tmp_path):
    assert assets.PLACEHOLDER in VIEWER_3D.read_text()
    replay = {"meta": {}, "frames": []}
    page3d = write_html(replay, tmp_path / "w.html", VIEWER_3D).read_text()
    assert assets.PLACEHOLDER not in page3d and PLACEHOLDER not in page3d
    assert '"kinds":{"tree"' in page3d and "tree_single_A" in page3d
    page2d = write_html(replay, tmp_path / "v.html", VIEWER).read_text()
    assert "tree_single_A" not in page2d


def test_missing_bundle_falls_back_to_primitives(monkeypatch, tmp_path):
    monkeypatch.setattr(assets, "BUNDLE", tmp_path / "none.json")
    assert assets.fill("const A = /*__ASSETS__*/null;") == "const A = null;"


def test_replays_know_each_persons_band_so_buildings_take_its_colour():
    from civsim.sim.replay import FrameBuilder
    from civsim.world.gen import generate
    from civsim.world.world import World
    spec = json.loads(json.dumps(generate(seed=8, width=64, height=48, founders=3, bands=2)))
    fb = FrameBuilder(spec, 1, World(json.loads(json.dumps(spec)), seed=1).snapshot())
    bands = {p["id"]: p["band"] for p in spec["people"]}
    assert {pid: fb.people[pid]["band"] for pid in bands} == bands and set(bands.values()) == {0, 1}
    mum, dad = [pid for pid, b in bands.items() if b == 1][:2]
    fb.add_person("kid", "Kid", None, 1, [mum, dad])
    assert fb.people["kid"]["band"] == 1


def test_animals_are_packed_without_their_rigs():
    from civsim.sim import assets
    b = json.loads(assets.BUNDLE.read_text())
    deer = b["models"][b["kinds"]["a_deer"][0]]
    assert "animations" not in deer and "skins" not in deer
    assert all("JOINTS_0" not in p["attributes"] for m in deer["meshes"] for p in m["primitives"])
    assert len(json.dumps(deer)) < 400_000


def test_shared_buffers_store_each_views_bytes_once():
    # V9: the band colours of a building differ only in texture coordinates
    one = {"bufferViews": [{"buffer": 0, "byteOffset": 0, "byteLength": 4}, {"buffer": 0, "byteOffset": 4, "byteLength": 3}],
           "buffers": [{"byteLength": 7, "uri": "data:application/octet-stream;base64," + base64.b64encode(b"AAAABBB").decode()}]}
    two = json.loads(json.dumps(one))
    two["buffers"][0]["uri"] = "data:application/octet-stream;base64," + base64.b64encode(b"AAAACCC").decode()
    models = {"one": one, "two": two}
    blobs = assets.share_buffers(models)
    assert len(blobs) == 3                                              # AAAA once, BBB, CCC
    bundle = {"models": models, "blobs": blobs}
    g, raw = assets.model_bytes(bundle, "two")
    assert raw == b"AAAACCC" and [v["byteOffset"] for v in g["bufferViews"]] == [0, 4]


def test_megakit_houses_are_small_and_tinted_by_band():
    b = json.loads(assets.BUNDLE.read_text())
    for kind in ("b_cottage", "b_house", "b_manor"):
        g, raw = assets.model_bytes(b, b["kinds"][kind][0])
        names = {m["name"] for m in g["materials"]}
        assert {"roof", "glass", "plaster"} <= names, names
        assert all(set(p["attributes"]) == {"POSITION"} for p in g["meshes"][0]["primitives"])   # shaded flat
        assert len(raw) < 300_000
    page = (assets.ASSETS_DIR.parent / "world3d.html").read_text()
    assert "function tintRoof(g, band)" in page and "lightWindows(night)" in page and "function glb(g)" in page
    assert "R?.people?.[pid]?.band" in page                             # bands come from the replay's people
