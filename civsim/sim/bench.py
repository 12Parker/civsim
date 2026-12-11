"""An automated benchmark of the 3D viewer: the same camera tour each time, in headless Chrome on this machine's GPU.

    python -m civsim.sim.bench                         # against the dev server (8768); saves runs/bench/<time>.json
    python -m civsim.sim.bench --flags batch=1 --label batch
    python -m civsim.sim.bench --quality medium --url http://127.0.0.1:8768
    python -m civsim.sim.bench compare                 # the last two runs, leg by leg (or name two files)

The tour (`/3d?bench=1`, viewer/world3d.html) goes: an overview above the biggest town, a fly-over of it, a walk
through forest nearby, a walk into the town, riding along with someone; ~20 s a leg after 3 s to settle. Each leg
reports frames per second, frame time (median, p95, p99), CPU and GPU time a frame, frames over 50 ms and why, and
what was drawn. Chrome runs headless with WebGPU (Metal) and without the frame cap, so a frame's real cost shows;
the resolution is held at the quality's cap for the whole run. Never point it at the live run: it adds a viewer.
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
import uuid
from pathlib import Path

CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
OUT = Path("runs/bench")
PINNED = OUT / "world"          # a fixed checkpoint every run starts from (bench pin copies the dev run's latest)

LEGS = ("overview", "fly_town", "walk_forest", "walk_town", "ride")


def pin(source: str = "runs/dev-realms") -> Path:
    """Copy a run's latest checkpoint to be the world every benchmark starts from."""
    src = sorted(Path(source).glob("turn-*.ckpt"))
    if not src:
        raise SystemExit(f"no checkpoints in {source}")
    shutil.rmtree(PINNED, ignore_errors=True)
    PINNED.mkdir(parents=True)
    shutil.copy2(src[-1], PINNED / src[-1].name)
    return PINNED / src[-1].name


class OwnServer:
    """A server of its own for one run, from the pinned checkpoint (copied, so the pin never changes), rule minds,
    the live run's 15 s tick: every run sees the same world at the same time."""

    def __init__(self, port: int | None = None, tick: float = 15):
        if port is None:                                  # a free port (8771 may be someone else's)
            import socket
            with socket.socket() as s:
                s.bind(("127.0.0.1", 0))
                port = s.getsockname()[1]
        if not sorted(PINNED.glob("turn-*.ckpt")):
            pin()
        self.dir = Path(tempfile.mkdtemp(prefix="civsim-bench-world-"))
        for c in PINNED.glob("turn-*.ckpt"):
            shutil.copy2(c, self.dir / c.name)
        self.url = f"http://127.0.0.1:{port}"
        self.proc = subprocess.Popen([sys.executable, "-m", "civsim.sim.server", "--data", str(self.dir), "--resume",
                                      "--tick", str(tick), "--port", str(port), "--checkpoint-every", "100000"],
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        t0 = time.time()
        while time.time() - t0 < 300:
            try:
                urllib.request.urlopen(self.url + "/status", timeout=3)
                return
            except Exception:
                if self.proc.poll() is not None:
                    raise SystemExit("the bench server didn't start")
                time.sleep(2)
        raise SystemExit("the bench server took too long to start")

    def close(self):
        self.proc.terminate()
        try:
            self.proc.wait(20)
        except subprocess.TimeoutExpired:
            self.proc.kill()
        shutil.rmtree(self.dir, ignore_errors=True)


def _settled(path: Path) -> bool:
    """A file that has stopped growing."""
    a = path.stat().st_size
    time.sleep(2)
    return a > 0 and path.stat().st_size == a


def _git() -> str:
    try:
        sha = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()
        dirty = subprocess.run(["git", "status", "--porcelain", "viewer"], capture_output=True, text=True).stdout.strip()
        return sha + ("+dirty" if dirty else "")
    except OSError:
        return "?"


def _control(url: str, cmd: dict) -> dict:
    req = urllib.request.Request(f"{url}/control", data=json.dumps(cmd).encode(), headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.load(r)


TRACE_S = 175            # the trace covers this many seconds from Chrome's start (a run takes ~150)
TRACE_CATS = ("toplevel,v8.gc,blink,gpu,viz,cc,devtools.timeline,disabled-by-default-devtools.timeline,"
              "disabled-by-default-gpu.service,dawn")


def run(url: str, quality: str, flags: str, label: str, chrome: str, timeout: float, visible: bool,
        size: str, scale: float, tick: float | None = 15, trace: bool = False) -> dict:
    """tick: the server's seconds a turn during the run (the live realms run at 15; the dev server's 0.3 sends a new
    turn several times a second, which is a different workload); put back afterwards."""
    rid = uuid.uuid4().hex[:8]
    before = None
    if tick is not None:
        st = _control(url, {})
        before = {"tick_seconds": "auto" if st.get("tick_auto") else st.get("tick_seconds"), "paused": st.get("paused")}
        _control(url, {"tick_seconds": tick, "paused": False})
    q = f"bench=1&nowelcome&run={rid}&quality={quality}" + (f"&{flags}" if flags else "")
    profile = tempfile.mkdtemp(prefix="civsim-bench-")
    args = [chrome, f"--user-data-dir={profile}", "--no-first-run", "--no-default-browser-check", "--enable-unsafe-webgpu",
            "--disable-gpu-vsync", "--disable-frame-rate-limit", "--disable-background-timer-throttling",
            "--disable-renderer-backgrounding", "--disable-backgrounding-occluded-windows", "--enable-precise-memory-info",
            f"--window-size={size.replace('x', ',')}", f"--force-device-scale-factor={scale}", f"{url}/3d?{q}"]
    if not visible:
        args.insert(1, "--headless=new")
    trace_file = None
    if trace:                                         # a Chrome trace of the whole run, written when Chrome closes
        OUT.mkdir(parents=True, exist_ok=True)
        trace_file = (OUT / f"{time.strftime('%Y%m%d-%H%M%S')}{'-' + label if label else ''}.trace.json").resolve()
        args[1:1] = [f"--trace-startup={TRACE_CATS}", f"--trace-startup-file={trace_file}", f"--trace-startup-duration={TRACE_S}",
                     "--trace-startup-format=json"]
    proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    t0, report = time.time(), None
    try:
        while time.time() - t0 < timeout:
            time.sleep(3)
            try:
                with urllib.request.urlopen(f"{url}/perf?bench={rid}", timeout=5) as r:
                    report = json.load(r)
                    break
            except Exception:
                if proc.poll() is not None:
                    raise SystemExit("Chrome closed before the tour finished")
        if report is None:
            raise SystemExit(f"no result after {timeout:.0f} s (is the server at {url} running? the page loading?)")
    finally:
        if trace_file is not None:                    # Chrome writes the trace when its duration is up
            t1 = time.time()
            while time.time() - t1 < TRACE_S + 60 and not (trace_file.exists() and _settled(trace_file)):
                time.sleep(2)
        proc.terminate()
        try:
            proc.wait(60 if trace else 10)
        except subprocess.TimeoutExpired:
            proc.kill()
        shutil.rmtree(profile, ignore_errors=True)
        if before is not None:
            _control(url, before)
    result = {"tick": tick, **({"trace": str(trace_file)} if trace_file else {}), "label": label, "commit": _git(), "when": time.strftime("%Y-%m-%d %H:%M"), "url": url, "quality": quality,
              "flags": flags, "headless": not visible, "size": size, "scale": scale, "seconds": round(time.time() - t0),
              **{k: report.get(k) for k in ("legs", "places", "pixel_ratio", "renderer", "screen")}}
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / f"{time.strftime('%Y%m%d-%H%M%S')}{'-' + label if label else ''}.json"
    path.write_text(json.dumps(result, indent=1))
    result["path"] = str(path)
    return result


def table(r: dict) -> str:
    out = [f"{r.get('label') or 'run'} ({r['commit']}, {r['quality']}{', ' + r['flags'] if r['flags'] else ''}, "
           f"{r.get('renderer')}, {r.get('screen')}, pixel ratio {r.get('pixel_ratio')}):",
           f"  {'leg':<12}{'fps':>6}{'frame':>7}{'p95':>7}{'p99':>7}{'cpu':>6}{'gpu':>6}{'gpu95':>7}{'>50ms':>6}  hitch causes"]
    for name in LEGS:
        g = (r.get("legs") or {}).get(name)
        if not g:
            continue
        causes = ", ".join(f"{k} {n}" for k, n in ((g.get("hitches") or {}).get("causes") or {}).items())
        f = lambda v: "-" if v is None else f"{v:g}"                                          # noqa: E731
        out.append(f"  {name:<12}{f(g.get('fps')):>6}{f(g.get('frame_ms')):>7}{f(g.get('frame_p95')):>7}{f(g.get('frame_p99')):>7}"
                   f"{f(g.get('cpu_ms')):>6}{f(g.get('gpu_ms')):>6}{f(g.get('gpu_p95')):>7}{g.get('long_frames', 0):>6}  {causes}")
    return "\n".join(out)


def compare(a: dict, b: dict) -> str:
    """b against a, leg by leg: fps and the frame times (lower is better), with the change."""
    out = [f"{b.get('label') or b['commit']} against {a.get('label') or a['commit']}:",
           f"  {'leg':<12}{'fps':>14}{'frame p95':>16}{'cpu':>12}{'gpu':>12}{'>50ms':>11}"]
    for name in LEGS:
        x, y = (a.get("legs") or {}).get(name), (b.get("legs") or {}).get(name)
        if not x or not y:
            continue
        def d(k):
            u, v = x.get(k), y.get(k)
            if u is None or v is None:
                return "-"
            return f"{u:g}->{v:g}"
        out.append(f"  {name:<12}{d('fps'):>14}{d('frame_p95'):>16}{d('cpu_ms'):>12}{d('gpu_ms'):>12}{d('long_frames'):>11}")
    return "\n".join(out)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Benchmark the 3D viewer with a fixed camera tour in headless Chrome.")
    ap.add_argument("cmd", nargs="?", default="run", choices=("run", "compare", "show", "hitches", "pin"))
    ap.add_argument("files", nargs="*", help="compare/show: result files (default: the latest)")
    ap.add_argument("--url", default="", help="a running server instead of one of its own from the pinned world")
    ap.add_argument("--quality", default="medium", choices=("low", "medium", "high"))
    ap.add_argument("--flags", default="", help="extra query, e.g. batch=1")
    ap.add_argument("--label", default="")
    ap.add_argument("--chrome", default=CHROME)
    ap.add_argument("--timeout", type=float, default=420)
    ap.add_argument("--visible", action="store_true", help="a real window instead of headless")
    ap.add_argument("--size", default="1440x900")
    ap.add_argument("--scale", type=float, default=2, help="device pixel ratio (2: a Retina screen)")
    ap.add_argument("--trace", action="store_true", help="also record a Chrome trace (then: bench hitches <trace>)")
    ap.add_argument("--tick", type=float, default=15, help="server seconds a turn during the run (live: 15); -1 leaves it")
    args = ap.parse_args(argv)
    if args.cmd == "pin":
        print(f"pinned {pin(args.files[0] if args.files else 'runs/dev-realms')}")
        return
    if args.cmd == "run":
        if "8766" in args.url:
            sys.exit("not the live run (8766): benchmark against the dev server or the pinned world")
        own = None if args.url else OwnServer(tick=15 if args.tick < 0 else args.tick)
        try:
            r = run(args.url or own.url, args.quality, args.flags, args.label, args.chrome, args.timeout, args.visible,
                    args.size, args.scale, None if own or args.tick < 0 else args.tick, args.trace)
            if own:
                r["world"] = sorted(p.name for p in PINNED.glob("turn-*.ckpt"))[-1]
                Path(r["path"]).write_text(json.dumps({k: v for k, v in r.items() if k != "path"}, indent=1))
        finally:
            if own:
                own.close()
        print(table(r))
        print(f"saved {r['path']}")
        return
    if args.cmd == "hitches":
        traces = [Path(f) for f in args.files] or sorted(OUT.glob("*.trace.json"))[-1:]
        print(hitches_in_trace(traces[0]))
        return
    files = [Path(f) for f in args.files] or [p for p in sorted(OUT.glob("*.json")) if not p.name.endswith(".trace.json")][-(2 if args.cmd == "compare" else 1):]
    runs = [json.loads(p.read_text()) for p in files]
    if args.cmd == "show" or len(runs) < 2:
        for r in runs:
            print(table(r))
        return
    print(table(runs[0]))
    print(table(runs[1]))
    print(compare(runs[0], runs[1]))



def hitches_in_trace(path: str | Path, top: int = 30) -> str:
    """Read a bench trace (one event per line) and say what Chrome's processes and threads were doing during the
    page's slow frames (the page marks each with console.timeStamp("civsim-hitch <ms>")): time per thread, and the
    busiest events by name, summed over all the hitches."""
    import bisect
    names, procs, marks, events = {}, {}, [], []
    with open(path) as f:
        for line in f:
            line = line.strip().rstrip(",")
            if not line.startswith("{"):
                continue
            try:
                e = json.loads(line)
            except ValueError:
                continue
            ph = e.get("ph")
            if ph == "M":
                if e.get("name") == "thread_name":
                    names[(e["pid"], e["tid"])] = e["args"].get("name", "?")
                elif e.get("name") == "process_name":
                    procs[e["pid"]] = e["args"].get("name", "?")
                continue
            if e.get("name") == "TimeStamp":
                msg = ((e.get("args") or {}).get("data") or {}).get("message", "")
                if msg.startswith("civsim-hitch"):
                    marks.append((e["ts"], float(msg.split()[1])))
                continue
            if ph == "X" and e.get("dur", 0) >= 500:      # (half a millisecond and up)
                events.append((e["ts"], e["dur"], e["pid"], e["tid"], e.get("name", "?")))
    if not marks:
        return "no hitch markers in the trace (was it a bench run with this page?)"
    wins = sorted((ts - gap * 1000, ts) for ts, gap in marks)
    starts = [w[0] for w in wins]
    total_hitch = sum(b - a for a, b in wins) / 1000
    by_thread: dict = {}
    by_event: dict = {}
    for ts, dur, pid, tid, name in events:
        end = ts + dur
        i = bisect.bisect_right(starts, end) - 1
        overlap = 0
        while i >= 0 and wins[i][1] > ts - 10_000_000:   # windows are short; look back a little
            a, b = wins[i]
            overlap += max(0, min(end, b) - max(ts, a))
            if a < ts - 2_000_000:
                break
            i -= 1
        if overlap <= 0:
            continue
        who = f"{procs.get(pid, pid)}/{names.get((pid, tid), tid)}"
        by_thread[who] = by_thread.get(who, 0) + overlap / 1000
        key = (who, name)
        by_event[key] = by_event.get(key, 0) + overlap / 1000
    out = [f"{len(marks)} hitches, {total_hitch:.0f} ms in all (median {sorted(g for _, g in marks)[len(marks) // 2]:.0f} ms).",
           "Busy during them, by thread (ms, nested events count more than once):"]
    for who, ms in sorted(by_thread.items(), key=lambda kv: -kv[1])[:12]:
        out.append(f"  {ms:>9.0f}  {who}")
    out.append("Busiest events (ms summed over all hitches):")
    for (who, name), ms in sorted(by_event.items(), key=lambda kv: -kv[1])[:top]:
        out.append(f"  {ms:>9.0f}  {name}  [{who}]")
    return "\n".join(out)


if __name__ == "__main__":
    main()
