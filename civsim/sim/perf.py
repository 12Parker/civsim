"""Performance reports for optimising a live world (docs/perf.md).

The 3D viewer, while open on a live world, posts a report every REPORT_S seconds: frames per second, frame, CPU
and GPU times (median and 95th percentile), the CPU cost of each part of the frame, quality, pixel ratio, view,
renderer, screen, and how much is drawn. A "measure each part" run (asked for remotely with /control
{"measure": true}, or from the tuning panel) posts GPU time per part. The server keeps the recent reports in memory
and in <data>/perf.jsonl, alongside its own numbers: time per turn, model waits, bytes per frame sent, memory.

GET /perf gives all of it in one answer; GET /perf?format=text reads as a short report.
"""
from __future__ import annotations

import json
import resource
import statistics
import sys
import time
from collections import deque
from pathlib import Path

REPORT_S = 20            # the viewer reports this often
KEEP = 600               # reports kept in memory (about 3 hours from one viewer)
FIELDS = {"client", "kind", "fps", "frame_ms", "frame_p95", "cpu_ms", "gpu_ms", "gpu_p95", "long_frames", "parts",
          "quality", "pixel_ratio", "view", "renderer", "screen", "drawn", "heap_mb", "visible", "measure", "url",
          "frames", "res_max", "below", "playing", "focused", "hitches", "bench", "legs", "places", "turn_parse_ms", "turn_apply_ms", "turn_apply_max", "turn_kb"}


class Perf:
    def __init__(self, path: str | Path | None = None):
        self.path = Path(path) if path else None
        self.reports: deque = deque(maxlen=KEEP)
        self.measure_asked = 0.0                      # when a remote "measure each part" was asked for
        self.step_ms: deque = deque(maxlen=600)       # the sim's own time per turn (without waiting for the clock)
        self.frame_bytes: deque = deque(maxlen=600)   # what each frame costs to send to every viewer
        self.turn_points: deque = deque(maxlen=5000)  # (time, ms) per turn, for the charts page

    # ------------------------------------------------------------ the viewer's side

    def add(self, report: dict) -> dict:
        """Keep a viewer's report; answer with anything the server wants from it (a measurement run)."""
        r = {k: v for k, v in report.items() if k in FIELDS}
        r["t"] = round(time.time(), 1)
        self.reports.append(r)
        if self.path is not None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a") as f:
                f.write(json.dumps(r, separators=(",", ":")) + "\n")
        out = {}
        if self.measure_asked and r.get("kind") == "report" and r.get("visible", True):
            out["measure"] = True
            self.measure_asked = 0.0                  # one viewer takes it
        return out

    def bench(self, run: str) -> dict | None:
        """The benchmark report of one run (civsim/sim/bench.py), if it has come in."""
        return next((r for r in reversed(self.reports) if r.get("kind") == "bench" and r.get("bench") == run), None)

    def ask_measure(self) -> None:
        self.measure_asked = time.time()

    # ------------------------------------------------------------ the server's side

    def note_step(self, seconds: float) -> None:
        self.step_ms.append(seconds * 1000)
        if "turn_points" not in self.__dict__:          # a Perf from before the charts
            self.turn_points = deque(maxlen=5000)
        self.turn_points.append((round(time.time(), 1), round(seconds * 1000, 2)))

    def series(self, minutes: float = 60, points: int = 400) -> dict:
        """Time series for the charts page (/perf/charts): each viewer's reports, and the sim's time per turn
        (averaged into at most `points` buckets)."""
        since = time.time() - minutes * 60
        viewers: dict = {}
        for r in self.reports:
            if r["t"] >= since and r.get("kind") == "report" and r.get("visible", True):
                viewers.setdefault(r.get("client", "?"), []).append(
                    {k: r.get(k) for k in ("t", "fps", "frame_ms", "frame_p95", "cpu_ms", "gpu_ms", "long_frames",
                                           "view", "quality", "focused")})
        turns = [p for p in getattr(self, "turn_points", ()) if p[0] >= since]
        if len(turns) > points:                         # bucket means
            k = len(turns) / points
            turns = [(turns[int(i * k)][0], round(statistics.mean(p[1] for p in turns[int(i * k):int((i + 1) * k)]), 2))
                     for i in range(points)]
        return {"minutes": minutes, "now": round(time.time(), 1), "viewers": viewers, "turns": [list(p) for p in turns]}

    def note_frame(self, nbytes: int) -> None:
        self.frame_bytes.append(nbytes)

    def server(self, sim=None) -> dict:
        ru = resource.getrusage(resource.RUSAGE_SELF)
        peak = ru.ru_maxrss / (1 << 20) if sys.platform == "darwin" else ru.ru_maxrss / 1024   # bytes on macOS, KB on Linux
        out = {"peak_memory_mb": round(peak, 1), "cpu_s": round(ru.ru_utime + ru.ru_stime, 1),
               **_stats("turn_ms", list(self.step_ms)), **_stats("frame_kb", [b / 1024 for b in self.frame_bytes])}
        if sim is not None:
            st = sim.status()
            q = st.get("queue") or {}
            out.update({"turn": st["turn"], "alive": st["alive"], "turns_per_minute": st["turns_per_minute"],
                        "last_tick_s": st["last_tick_s"], "viewers": st["viewers"],
                        "model_waits_s": q.get("mean_wait_s"), "model_queue": q.get("queued"),
                        "people_loaded": len(sim.world.people), "buildings": len(sim.world.buildings),
                        "animals": len(getattr(sim.world, "animals", {}) or {})})
        return out

    # ------------------------------------------------------------ reading it

    def summary(self, minutes: float = 30, sim=None) -> dict:
        since = time.time() - minutes * 60
        recent = [r for r in self.reports if r["t"] >= since and r.get("kind") == "report" and r.get("visible", True)]
        by_client: dict = {}
        for r in recent:
            by_client.setdefault(r.get("client", "?"), []).append(r)
        viewers = []
        for client, rs in sorted(by_client.items(), key=lambda kv: -kv[1][-1]["t"]):
            # an unfocused window draws one frame in three on purpose (heat, battery): use the focused reports when
            # there are any, and say which these are
            focused = [r for r in rs if r.get("focused") is not False]
            unfocused_only = not focused
            rs = focused or rs
            last = rs[-1]
            parts: dict = {}
            for r in rs:
                for k, v in (r.get("parts") or {}).items():
                    parts.setdefault(k, []).append(v)
            viewers.append({
                "client": client, "reports": len(rs), "last_seen_s": round(time.time() - last["t"]),
                **{k: last.get(k) for k in ("quality", "pixel_ratio", "res_max", "view", "renderer", "screen", "drawn",
                                            "heap_mb", "url")},
                **_stats("fps", [r["fps"] for r in rs if r.get("fps") is not None], low=True),
                **_stats("frame_ms", [r["frame_ms"] for r in rs if r.get("frame_ms") is not None]),
                **_stats("cpu_ms", [r["cpu_ms"] for r in rs if r.get("cpu_ms") is not None]),
                **_stats("gpu_ms", [r["gpu_ms"] for r in rs if r.get("gpu_ms") is not None]),
                **_stats("turn_apply_ms", [r["turn_apply_ms"] for r in rs if r.get("turn_apply_ms") is not None]),
                **_stats("turn_parse_ms", [r["turn_parse_ms"] for r in rs if r.get("turn_parse_ms") is not None]),
                "turn_apply_max": max((r.get("turn_apply_max") or 0 for r in rs), default=None),
                "focused": rs[-1].get("focused"), "unfocused_only": unfocused_only,
                "hitch_causes": _sum_dicts([(r.get("hitches") or {}).get("causes") or {} for r in rs]),
                "hitch_parts_ms": _sum_dicts([(r.get("hitches") or {}).get("parts") or {} for r in rs]),
                "hitches": sum((r.get("hitches") or {}).get("n", 0) for r in rs),
                "worst_hitches": sorted([h for r in rs for h in (r.get("hitches") or {}).get("worst", [])],
                                        key=lambda h: -h.get("gap", 0))[:5],
                "long_frames": sum(r.get("long_frames") or 0 for r in rs),
                "cpu_parts_ms": {k: round(statistics.median(v), 2) for k, v in sorted(parts.items(), key=lambda kv: -statistics.median(kv[1]))},
                "views": sorted({r.get("view") for r in rs if r.get("view")}),
            })
        measures = [r for r in self.reports if r.get("kind") == "measure"]
        return {"minutes": minutes, "viewers": viewers, "server": self.server(sim),
                "last_measure": measures[-1] if measures else None,
                "measure_pending": bool(self.measure_asked)}


def _sum_dicts(ds: list) -> dict:
    out: dict = {}
    for d in ds:
        for k, v in d.items():
            out[k] = round(out.get(k, 0) + v, 1)
    return dict(sorted(out.items(), key=lambda kv: -kv[1]))


def _stats(name: str, values: list, low: bool = False) -> dict:
    """Median and the bad tail: the 95th percentile, or for fps (low=True) the 5th."""
    vals = sorted(v for v in values if isinstance(v, (int, float)))
    if not vals:
        return {}
    tail = vals[int(0.05 * (len(vals) - 1))] if low else vals[int(0.95 * (len(vals) - 1))]
    return {f"{name}_median": round(statistics.median(vals), 2), f"{name}_{'p5' if low else 'p95'}": round(tail, 2)}


def text(s: dict) -> str:
    out = [f"Performance over the last {s['minutes']:g} minutes."]
    sv = s["server"]
    out.append(f"Server: turn {sv.get('turn')}, {sv.get('alive')} alive, {sv.get('turns_per_minute')} turns/min; "
               f"sim {sv.get('turn_ms_median', '?')} ms a turn (p95 {sv.get('turn_ms_p95', '?')}); frames "
               f"{sv.get('frame_kb_median', '?')} KB (p95 {sv.get('frame_kb_p95', '?')}) to {sv.get('viewers')} viewer(s); "
               f"model wait {sv.get('model_waits_s')}; peak memory {sv.get('peak_memory_mb')} MB.")
    if not s["viewers"]:
        out.append("No viewer has reported: open /3d on the live server (the tab in front).")
    for v in s["viewers"]:
        out.append(f"Viewer {v['client']} ({v.get('renderer')}, {v.get('quality')}, pixel ratio {v.get('pixel_ratio')}, "
                   f"{v.get('screen')}, views {', '.join(v['views']) or '?'}; {v['reports']} reports, last {v['last_seen_s']} s ago):")
        out.append(f"  fps {v.get('fps_median', '?')} (worst 5% {v.get('fps_p5', '?')}); frame {v.get('frame_ms_median', '?')} ms "
                   f"(p95 {v.get('frame_ms_p95', '?')}); CPU {v.get('cpu_ms_median', '?')} ms; GPU {v.get('gpu_ms_median', '?')} ms "
                   f"(p95 {v.get('gpu_ms_p95', '?')}); {v['long_frames']} frames over 50 ms; drawn {v.get('drawn')}")
        if v.get("unfocused_only"):
            out.append("  (only reports from an unfocused window: it draws one frame in three on purpose, so fps is low;"
                       " click into the 3D window for real numbers)")
        if v.get("turn_apply_ms_median") is not None:
            out.append(f"  each new turn: parse {v.get('turn_parse_ms_median')} ms, apply {v.get('turn_apply_ms_median')} ms "
                       f"(p95 {v.get('turn_apply_ms_p95')}, worst {v.get('turn_apply_max')}); focused: {v.get('focused')}")
        if v.get("hitches"):
            out.append(f"  hitches (frames over 50 ms): {v['hitches']}; causes: "
                       + ", ".join(f"{k} {n}" for k, n in v["hitch_causes"].items())
                       + "; loop parts in them (ms, summed): " + ", ".join(f"{k} {ms}" for k, ms in list(v["hitch_parts_ms"].items())[:6]))
            for h in v["worst_hitches"][:3]:
                out.append(f"    {h['gap']} ms: loop {h['loop']} ({', '.join(f'{k} {ms}' for k, ms in h['parts'])}), "
                           f"chunks {h['chunks']}, hero {h['hero']}, turn {h['turn']}, long tasks {h['long']}, gpu {h['gpu']}")
        if v["cpu_parts_ms"]:
            out.append("  CPU by part: " + ", ".join(f"{k} {ms}" for k, ms in list(v["cpu_parts_ms"].items())[:8]))
    m = s.get("last_measure")
    if m:
        ago = round((time.time() - m["t"]) / 60)
        out.append(f"Last 'measure each part' ({ago} min ago, {m.get('quality')}, pixel ratio {m.get('pixel_ratio')}): "
                   + ", ".join(f"{k} {v}" for k, v in (m.get("measure") or {}).items()))
    if s["measure_pending"]:
        out.append("A measurement is asked for; the next viewer report will run it.")
    return "\n".join(out)
