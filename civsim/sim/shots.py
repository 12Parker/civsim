"""Screenshot tests for the 3D viewer (three.js's own e2e screenshots, Godot's rendering tests): the same staged
pictures each run, compared with approved ones, so a shader or lighting change that turns forests black is caught by
a command instead of by eye.

    python -m civsim.sim.shots                 # ~1-2 min: headless Chrome (WebGPU on this Mac) on the pinned world
                                               #   -> runs/shots/<time>/*.png, compared with runs/shots/baseline/
    python -m civsim.sim.shots approve         # the last run becomes the baseline (after looking at it)
    python -m civsim.sim.shots --open          # also open the report (a page with each shot, baseline and diff)

The page (`/3d?shots=1`) freezes its clock and seeds its randomness, stages each shot (time of day, season,
weather, camera) on the pinned world (`bench pin`; the server paused), waits until terrain and decor stop building,
and posts each picture to the server. Baselines belong to this machine and GPU, so they live in runs/ (not
committed). A shot has changed when more than --tolerance (default 0.5%) of its pixels moved by more than 32 levels in
any channel; the report shows where, in red.
"""
from __future__ import annotations

import argparse
import base64
import json
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import uuid
import zlib
from pathlib import Path

OUT = Path("runs/shots")
BASE = OUT / "baseline"
NAMES = ("town_noon", "town_night", "town_rain", "forest_autumn", "winter_above")


class ShotStore:
    """In the server: pictures by run (the last few runs only)."""
    KEEP = 3

    def __init__(self):
        self.runs: dict[str, dict] = {}
        self._lock = threading.Lock()

    def add(self, cmd: dict) -> dict:
        run = str(cmd.get("run", ""))[:40]
        if not run:
            raise ValueError("a shot needs a run")
        with self._lock:
            r = self.runs.setdefault(run, {"shots": {}, "done": False, "renderer": None})
            if cmd.get("done"):
                r["done"], r["renderer"] = True, cmd.get("renderer")
            else:
                name, png = str(cmd.get("name", ""))[:60], cmd.get("png", "")
                if not name or not isinstance(png, str) or not png.startswith("data:image/png;base64,"):
                    raise ValueError("a shot needs a name and a PNG data URL")
                r["shots"][name] = base64.b64decode(png.split(",", 1)[1])
            while len(self.runs) > self.KEEP:
                self.runs.pop(next(iter(self.runs)))
        return {"ok": True}

    def listing(self, run: str) -> dict:
        r = self.runs.get(run) or {"shots": {}, "done": False, "renderer": None}
        return {"names": sorted(r["shots"]), "done": r["done"], "renderer": r["renderer"]}

    def get(self, run: str, name: str) -> bytes | None:
        return (self.runs.get(run) or {"shots": {}})["shots"].get(name)


# ------------------------------------------------------------ PNG, standard library only

def png_read(data: bytes) -> tuple[int, int, int, bytearray]:
    """(width, height, channels, pixels) for an 8-bit, non-interlaced greyscale, RGB or RGBA PNG."""
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("not a PNG")
    pos, idat, w = 8, [], 0
    while pos < len(data):
        n, kind = struct.unpack(">I4s", data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + n]
        if kind == b"IHDR":
            w, h, depth, ctype, _, _, interlace = struct.unpack(">IIBBBBB", body)
            if depth != 8 or interlace or ctype not in (0, 2, 6):
                raise ValueError(f"unsupported PNG (depth {depth}, colour type {ctype}, interlace {interlace})")
            ch = {0: 1, 2: 3, 6: 4}[ctype]
        elif kind == b"IDAT":
            idat.append(body)
        elif kind == b"IEND":
            break
        pos += 12 + n
    raw = zlib.decompress(b"".join(idat))
    stride = w * ch
    out = bytearray(h * stride)
    prev = bytearray(stride)
    for y in range(h):
        f = raw[y * (stride + 1)]
        line = bytearray(raw[y * (stride + 1) + 1:(y + 1) * (stride + 1)])
        if f == 1:
            for i in range(ch, stride):
                line[i] = (line[i] + line[i - ch]) & 255
        elif f == 2:
            for i in range(stride):
                line[i] = (line[i] + prev[i]) & 255
        elif f == 3:
            for i in range(stride):
                line[i] = (line[i] + ((line[i - ch] if i >= ch else 0) + prev[i]) // 2) & 255
        elif f == 4:
            for i in range(stride):
                a = line[i - ch] if i >= ch else 0
                b, c = prev[i], (prev[i - ch] if i >= ch else 0)
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                line[i] = (line[i] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
        out[y * stride:(y + 1) * stride] = line
        prev = line
    return w, h, ch, out


def png_write(w: int, h: int, rgb: bytes) -> bytes:
    raw = b"".join(b"\x00" + rgb[y * w * 3:(y + 1) * w * 3] for y in range(h))

    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))


def compare(a: bytes, b: bytes, level: int = 32) -> dict:
    """How two pictures differ: the share of pixels that moved by more than `level` in any channel, the mean
    difference, and a diff picture (the baseline in grey, changed pixels in red)."""
    wa, ha, ca, pa = png_read(a)
    wb, hb, cb, pb = png_read(b)
    if (wa, ha) != (wb, hb):
        return {"size_changed": [[wa, ha], [wb, hb]], "changed": 1.0, "mean": 255.0, "diff": None}
    n, changed, total = wa * ha, 0, 0
    out = bytearray(n * 3)
    for i in range(n):
        ia, ib = i * ca, i * cb
        ra, ga, ba_ = (pa[ia], pa[ia + 1], pa[ia + 2]) if ca >= 3 else (pa[ia],) * 3
        rb, gb, bb = (pb[ib], pb[ib + 1], pb[ib + 2]) if cb >= 3 else (pb[ib],) * 3
        d = max(abs(ra - rb), abs(ga - gb), abs(ba_ - bb))
        total += d
        if d > level:
            changed += 1
            out[i * 3:i * 3 + 3] = b"\xff\x20\x20"
        else:
            g = (ra * 3 + ga * 6 + ba_) // 10 // 3 + 150
            out[i * 3:i * 3 + 3] = bytes((g, g, g))
    return {"changed": changed / n, "mean": total / n, "diff": png_write(wa, ha, bytes(out)), "size": [wa, ha]}


# ------------------------------------------------------------ running

def take(url: str, chrome: str, size: str, quality: str, timeout: float, visible: bool) -> tuple[dict, str | None]:
    from civsim.sim import bench
    rid = uuid.uuid4().hex[:8]
    bench._control(url, {"paused": True})
    profile = tempfile.mkdtemp(prefix="civsim-shots-")
    args = [chrome, f"--user-data-dir={profile}", "--no-first-run", "--no-default-browser-check", "--enable-unsafe-webgpu",
            "--disable-background-timer-throttling", "--disable-renderer-backgrounding",
            "--disable-backgrounding-occluded-windows", f"--window-size={size.replace('x', ',')}",
            "--force-device-scale-factor=1", f"{url}/3d?shots=1&nowelcome&run={rid}&quality={quality}"]
    if not visible:
        args.insert(1, "--headless=new")
    proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    t0, listing = time.time(), None
    try:
        while time.time() - t0 < timeout:
            time.sleep(2)
            with urllib.request.urlopen(f"{url}/shots?run={rid}", timeout=5) as r:
                listing = json.load(r)
            if listing["done"]:
                break
            if proc.poll() is not None:
                raise SystemExit("Chrome closed before the shots were taken")
        else:
            raise SystemExit(f"no shots after {timeout:.0f} s (got {listing and listing['names']})")
        shots = {}
        for name in listing["names"]:
            with urllib.request.urlopen(f"{url}/shot?run={rid}&name={name}", timeout=10) as r:
                shots[name] = r.read()
        return shots, listing.get("renderer")
    finally:
        proc.terminate()
        try:
            proc.wait(10)
        except subprocess.TimeoutExpired:
            proc.kill()
        shutil.rmtree(profile, ignore_errors=True)


def check(run_dir: Path, base: Path = BASE, tolerance: float = 0.005) -> tuple[list[dict], int]:
    rows, bad = [], 0
    for png in sorted(run_dir.glob("*.png")):
        if png.name.endswith(".diff.png"):
            continue
        ref = base / png.name
        if not ref.exists():
            rows.append({"name": png.stem, "status": "new"})
            continue
        c = compare(ref.read_bytes(), png.read_bytes())
        if c["diff"]:
            (run_dir / f"{png.stem}.diff.png").write_bytes(c["diff"])
        moved = c["changed"] > tolerance
        bad += moved
        rows.append({"name": png.stem, "status": "CHANGED" if moved else "same", "changed_pct": round(100 * c["changed"], 3),
                     "mean": round(c["mean"], 2)})
    return rows, bad


def report_html(run_dir: Path, rows: list[dict], base: Path = BASE) -> Path:
    cells = []
    for r in rows:
        n = r["name"]
        rel_base = Path("..") / base.name / f"{n}.png"
        cells.append(f"<h2>{n}: {r['status']}" + (f" ({r['changed_pct']}% of pixels)" if "changed_pct" in r else "") + "</h2>"
                     f"<div class=row><figure><img src='{n}.png'><figcaption>this run</figcaption></figure>"
                     + (f"<figure><img src='{rel_base}'><figcaption>baseline</figcaption></figure>"
                        f"<figure><img src='{n}.diff.png'><figcaption>changed in red</figcaption></figure>" if r["status"] != "new" else "")
                     + "</div>")
    page = ("<!doctype html><meta charset=utf-8><title>civsim shots</title><style>body{font:14px system-ui;margin:16px;"
            "background:#f4f3ef}.row{display:flex;gap:8px;flex-wrap:wrap}figure{margin:0}img{max-width:min(32vw,640px);"
            "border:1px solid #ccc}h2{font-size:15px;margin:18px 0 6px}</style>" + "".join(cells))
    out = run_dir / "report.html"
    out.write_text(page)
    return out


def main(argv=None) -> int:
    from civsim.sim import bench
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["approve"]:
        runs = sorted(p for p in OUT.glob("2*") if p.is_dir())
        if not runs:
            raise SystemExit("no runs to approve")
        BASE.mkdir(parents=True, exist_ok=True)
        for png in runs[-1].glob("*.png"):
            if not png.name.endswith(".diff.png"):
                shutil.copy2(png, BASE / png.name)
        print(f"baseline <- {runs[-1]}")
        return 0
    ap = argparse.ArgumentParser(description="Screenshot tests for the 3D viewer.")
    ap.add_argument("--url", default="", help="a running server instead of one of its own from the pinned world")
    ap.add_argument("--chrome", default=bench.CHROME)
    ap.add_argument("--size", default="1280x800")
    ap.add_argument("--quality", default="medium", choices=("low", "medium", "high"))
    ap.add_argument("--tolerance", type=float, default=0.005, help="share of pixels allowed to move (default 0.5%%)")
    ap.add_argument("--timeout", type=float, default=300)
    ap.add_argument("--visible", action="store_true")
    ap.add_argument("--open", action="store_true", help="open the report when done")
    a = ap.parse_args(argv)
    if ":8766" in a.url:
        raise SystemExit("not on the live run (8766): leave --url out to use a server of its own")
    own = None if a.url else bench.OwnServer(tick=3600)
    url = a.url or own.url
    t0 = time.time()
    try:
        shots, renderer = take(url, a.chrome, a.size, a.quality, a.timeout, a.visible)
    finally:
        if own is not None:
            own.close()
    run_dir = OUT / time.strftime("%Y%m%d-%H%M%S")
    run_dir.mkdir(parents=True, exist_ok=True)
    for name, png in shots.items():
        (run_dir / f"{name}.png").write_bytes(png)
    rows, bad = check(run_dir, BASE, a.tolerance)
    page = report_html(run_dir, rows)
    print(f"{len(shots)} shots ({renderer}, {a.size}, {a.quality}) in {time.time() - t0:.0f} s -> {run_dir}")
    for r in rows:
        print(f"  {r['name']:16} {r['status']:8}" + (f" {r['changed_pct']:6.2f}% of pixels, mean {r['mean']}" if "changed_pct" in r else ""))
    if not BASE.exists():
        print("no baseline yet: look at the shots, then `python -m civsim.sim.shots approve`")
    print(f"report: {page}")
    if a.open:
        subprocess.run(["open", str(page)], check=False)
    return bad


if __name__ == "__main__":
    sys.exit(main())
