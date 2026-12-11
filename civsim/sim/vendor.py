"""three.js, vendored (H0 of docs/detail-plan.md): pinned in viewer/vendor/three, never fetched from a CDN.

The 3D viewer loads three.js through an import map built at page load by a small loader script:
- live server: the files are served as they are under /vendor/three/;
- a replay page: the files are embedded, gzipped and base64-encoded, and loaded from blob URLs. A blob URL can't
  be the base of a relative import, so relative imports between the files are rewritten to names in the import
  map when they're embedded.

Saved replays then keep working whatever happens to a CDN, and work offline.
"""
from __future__ import annotations

import base64
import gzip
import json
import re
from pathlib import Path

VERSION = "0.187.0"
DIR = Path(__file__).resolve().parents[2] / "viewer" / "vendor" / "three"
PLACEHOLDER = "/*__THREE__*/null"

# path inside the package -> the name the viewer's import map gives it
FILES = {
    "build/three.webgpu.js": "three",
    "build/three.core.js": "civsim-three/core",
    "build/three.tsl.js": "three/tsl",
    "examples/jsm/controls/OrbitControls.js": "three/addons/controls/OrbitControls.js",
    "examples/jsm/loaders/GLTFLoader.js": "three/addons/loaders/GLTFLoader.js",
    "examples/jsm/utils/SkeletonUtils.js": "three/addons/utils/SkeletonUtils.js",
    "examples/jsm/utils/BufferGeometryUtils.js": "three/addons/utils/BufferGeometryUtils.js",
    # H1: sky, cascaded shadows and ambient occlusion for the walk view
    "examples/jsm/objects/SkyMesh.js": "three/addons/objects/SkyMesh.js",
    "examples/jsm/csm/CSMShadowNode.js": "three/addons/csm/CSMShadowNode.js",
    "examples/jsm/csm/CSMFrustum.js": "three/addons/csm/CSMFrustum.js",
    "examples/jsm/tsl/display/GTAONode.js": "three/addons/tsl/display/GTAONode.js",
    "examples/jsm/tsl/display/BloomNode.js": "three/addons/tsl/display/BloomNode.js",      # V1: glow
    "examples/jsm/loaders/HDRLoader.js": "three/addons/loaders/HDRLoader.js",
}
# other names the addons use for files above; the page maps them to the same URL, so each file loads once
ALIASES = {"three/webgpu": "three"}

_REL = re.compile(r"""(\bfrom\s*)(['"])(\.{1,2}/[^'"]+)\2""")


def _named(path: str, source: str) -> str:
    """Rewrite relative imports in one file to import-map names."""
    def sub(m):
        target = (Path(path).parent / m.group(3)).as_posix()
        parts = []
        for p in target.split("/"):
            if p == "..":
                parts.pop()
            elif p != ".":
                parts.append(p)
        target = "/".join(parts)
        if target not in FILES:
            raise ValueError(f"{path} imports {m.group(3)}, which isn't vendored")
        return f"{m.group(1)}{m.group(2)}{FILES[target]}{m.group(2)}"
    return _REL.sub(sub, source)


def embedded() -> dict:
    """{import-map name: base64 of the gzipped file}, for a self-contained page."""
    out = {}
    for path, name in FILES.items():
        text = _named(path, (DIR / path).read_text())
        out[name] = base64.b64encode(gzip.compress(text.encode(), 9, mtime=0)).decode()
    return out


def fill(html: str, mode: str) -> str:
    """mode "embed": put the files in the page; "serve": the page fetches them from /vendor/three/."""
    if mode == "embed":
        blob = json.dumps(embedded(), separators=(",", ":"))
    else:
        blob = '"SERVE"'
    return html.replace(PLACEHOLDER, blob)


# Q1, Q4, Q7 of docs/quality-plan.md: served live and loaded on demand, never embedded in replays (Rapier is 4.2 MB):
# the three.js Inspector (MIT, its core without the extensions), Rapier (Apache-2.0), Tweakpane (MIT)
VENDOR = DIR.parent
LIVE_ONLY = sorted(["three/" + p.relative_to(DIR).as_posix() for p in (DIR / "examples/jsm/inspector").rglob("*.js")]) \
    + ["rapier/rapier.mjs", "tweakpane/tweakpane.min.js"]


def served() -> dict:
    """{url path: bytes} for the live server; only these exact paths are served."""
    out = {f"/vendor/three/{path}": (DIR / path).read_bytes() for path in FILES}
    for path in LIVE_ONLY:
        if (VENDOR / path).exists():
            out[f"/vendor/{path}"] = (VENDOR / path).read_bytes()
    return out
