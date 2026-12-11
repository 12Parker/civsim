"""Run a world continuously and watch it in a browser.

    python -m civsim.sim.server --data runs/valley --backend planner --local-model qwen2.5:7b-instruct
    python -m civsim.sim.server --data runs/valley --resume          # pick up from the latest checkpoint
    python -m civsim.sim.server --data runs/evo --world worlds/realm.json --tick 0.2

Open http://127.0.0.1:8765 for the live viewer. Endpoints:
    GET  /            live viewer page
    GET  /init        everything the viewer needs to start (recent frames, people, map)
    GET  /stream      server-sent events: one message per turn, plus status changes
    GET  /status      turn, speed, model calls, last checkpoint, ...
    GET  /chunks      how the map is split into chunks; which are asleep and which hold built tiles (W6)
    GET  /chunk?cx=&cy=   one chunk's terrain and current tiles, read without waking or building it (W6)
    GET  /chat        the conversation the player is in (play: {be}, {chat: {with}}, {say: {to, message}})
    POST /control     {"paused": true|false} {"tick_seconds": 0.5} {"checkpoint": true} {"reload_data": true}

Stop with Ctrl-C (or SIGTERM): the world is checkpointed before exiting.
Only the standard library is used. By default the server listens on 127.0.0.1 only; binding to
another address requires a token for /control (one is generated and printed if not given).
"""
from __future__ import annotations

import argparse
import hmac
import json
import queue
import secrets
import signal
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from civsim.env import load_dotenv
from civsim.mind.llm.client import DecisionsError
from civsim.sim import checkpoint
from civsim.sim.live import LiveSim
from civsim.sim.replay import PLACEHOLDER, VIEWER, VIEWER_3D
from civsim.sim.runner import add_llm_args, build_minds, llm_options, parse_backend
from civsim.world.world import World

DEFAULT_WORLD = Path(__file__).resolve().parents[2] / "worlds" / "realm-pair.json"
KEEPALIVE_S = 15


def digest_text(d: dict) -> str:
    """The digest as something to read over coffee."""
    out = [f"The last {d['hours']:g} hours: turns {d['from_turn']} to {d['to_turn']} ({d['turns']} turns).",
           f"People: {d['alive']['then']} then, {d['alive']['now']} now ({d['born']} born, {d['died']} died).",
           f"Model calls: {d['model_calls']} ({d['model_fallbacks']} fell back to rule bots).",
           "Health: " + ("ok" if d["health"]["ok"] else "; ".join(d["health"]["warnings"])), ""]
    if d["passages"]:
        out.append("From the chronicle:")
        out += [f"  {p['text']}" for p in d["passages"]] + [""]
    if d["lines"]:
        out.append("What happened:")
        out += [f"  - {ln}" for ln in d["lines"]]
    else:
        out.append("Nothing the chronicle noted.")
    return "\n".join(out) + "\n"


def paper_page() -> str:
    """N1: the newspaper page (read per request, so edits show on reload)."""
    return (VIEWER.parent / "paper.html").read_text()


def make_handler(sim: LiveSim, token: str | None, reload: bool = False):
    page = VIEWER.read_text().replace(PLACEHOLDER, '"LIVE"')
    from civsim.sim import characters
    from civsim.sim.assets import fill
    from civsim.sim import vendor
    from civsim.sim import textures
    def build3d() -> str:
        p3 = vendor.fill(characters.fill(fill(VIEWER_3D.read_text()), "fetch"), "serve").replace(PLACEHOLDER, '"LIVE"')
        return textures.fill(p3, "fetch")
    page3d = build3d()
    def files() -> dict:
        out = dict(vendor.served())                 # served by name only: no paths from the request
        if characters.KIT.exists():
            for f in ["kit.json", *json.loads(characters.KIT.read_text())["files"]]:
                out[f"/assets/characters/{f}"] = (characters.KIT_DIR / f).read_bytes()
        return out
    kit_files = files()
    typed = textures.served()                       # (bytes, content type), also by name only
    typed.update(__import__("civsim.sim.sounds", fromlist=["served"]).served())   # Q2: ambient loops

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):
            pass

        def _send(self, code: int, body: bytes, ctype: str = "application/json") -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, code: int, obj) -> None:
            self._send(code, json.dumps(obj, separators=(",", ":")).encode())

        def do_GET(self):
            path = urlparse(self.path).path
            if path == "/":
                return self._send(200, page.encode(), "text/html; charset=utf-8")
            if path == "/3d":
                return self._send(200, (build3d() if reload else page3d).encode(), "text/html; charset=utf-8")
            if path == "/init":
                return self._json(200, sim.init_payload())
            if path == "/status":
                return self._json(200, sim.status())
            if path == "/chronicle":                  # L8: the world's history, a week at a time
                return self._json(200, {"entries": sim.chronicle.recent(200), "eras": getattr(sim.chronicle, "eras", [])})
            if path == "/gazette":                    # N1: an edition (?day=N; the latest by default) and the index
                q = parse_qs(urlparse(self.path).query)
                try:
                    day = int(q["day"][0]) if "day" in q else None
                except ValueError:
                    return self._json(400, {"error": "bad day"})
                return self._json(200, {"edition": sim.gazette.edition(day), "index": sim.gazette.index(),
                                        "name": sim.world.name})
            if path == "/perf":                       # how the viewers and the sim are doing (civsim/sim/perf.py)
                from civsim.sim import perf as P
                q = parse_qs(urlparse(self.path).query)
                try:
                    minutes = min(24 * 60, max(1, float(q.get("minutes", ["30"])[0])))
                except ValueError:
                    return self._json(400, {"error": "bad minutes"})
                if "series" in q:                      # the charts page's time series
                    return self._json(200, sim.perf.series(minutes))
                if "bench" in q:                       # one benchmark run's report (civsim/sim/bench.py)
                    b = sim.perf.bench(q["bench"][0])
                    return self._json(200 if b else 404, b or {"error": "not in yet"})
                s = sim.perf.summary(minutes, sim)
                if q.get("format", [""])[0] == "text":
                    return self._send(200, P.text(s).encode(), "text/plain; charset=utf-8")
                return self._json(200, s)
            if path in ("/shots", "/shot"):           # dev: screenshot tests' pictures, by run
                q = parse_qs(urlparse(self.path).query)
                run = q.get("run", [""])[0]
                if path == "/shots":
                    return self._json(200, sim.shots.listing(run))
                png = sim.shots.get(run, q.get("name", [""])[0])
                return self._send(200, png, "image/png") if png else self._json(404, {"error": "no such shot"})
            if path == "/people":                     # dev: names by id, light (the console's lookups)
                with sim.lock:
                    ps = {pid: {"name": p.name, "alive": p.alive} for pid, p in sim.world.people.items()}
                return self._json(200, ps)
            if path == "/inspect":                    # dev: one person in full (civsim/sim/inspector.py)
                q = parse_qs(urlparse(self.path).query)
                pid = q.get("person", [""])[0]
                if not pid:                            # by name, as the console asks
                    name = q.get("name", [""])[0].lower()
                    pid = next((p for p, x in sim.world.people.items() if x.name.lower() == name), "")
                out = sim.inspect(pid) if pid else None
                return self._json(200, out) if out else self._json(404, {"error": "no such person"})
            if path == "/tech":                       # T6: the tree and each people's ideas (?format=page for the page)
                if parse_qs(urlparse(self.path).query).get("format", [""])[0] == "page":
                    return self._send(200, (VIEWER.parent / "tech.html").read_bytes(), "text/html; charset=utf-8")
                return self._json(200, sim.tech_view())
            if path == "/perf/charts":                # dev: the performance numbers over time, as charts
                return self._send(200, (VIEWER.parent / "perf.html").read_bytes(), "text/html; charset=utf-8")
            if path == "/craftbook":                  # B1: what the played person can make
                return self._json(200, sim.craft_book())
            if path == "/paper":
                return self._send(200, paper_page().encode(), "text/html; charset=utf-8")
            if path in ("/digest", "/news"):          # the morning digest; the viewer's news ticker
                q = parse_qs(urlparse(self.path).query)
                try:
                    if path == "/news":
                        return self._json(200, {"news": sim.chronicle.news_after(int(q.get("after", ["0"])[0]))})
                    d = sim.digest(min(24 * 30, max(0.1, float(q.get("hours", ["12"])[0]))))
                except ValueError:
                    return self._json(400, {"error": "bad number"})
                if q.get("format", [""])[0] == "text":
                    return self._send(200, digest_text(d).encode(), "text/plain; charset=utf-8")
                return self._json(200, d)
            if path == "/health":                     # L3: 200 when all is well, 503 with warnings when not
                h = sim.health()
                return self._json(200 if h["ok"] else 503, h)
            if path == "/chat":                       # the conversation the player is in
                return self._json(200, sim.chat_view())
            if path == "/player":
                return self._json(200, sim.player_view())
            if path == "/chunks":
                return self._json(200, sim.chunks_view())
            if path == "/chunk":
                q = parse_qs(urlparse(self.path).query)
                try:
                    cx, cy = int(q["cx"][0]), int(q["cy"][0])
                except (KeyError, ValueError):
                    return self._json(400, {"error": "give cx and cy as integers"})
                view = sim.chunk_view(cx, cy)
                return self._json(200, view) if view else self._json(404, {"error": "no such chunk"})
            if path == "/stream":
                return self._stream()
            if path in typed:
                return self._send(200, *typed[path])
            if reload and path == "/assets/characters/kit.json":   # viewer work: pick up a repacked kit
                kit_files.clear(); kit_files.update(files())
            if path in kit_files:
                ctype = ("application/json" if path.endswith(".json") else "image/png" if path.endswith(".png")
                         else "text/javascript" if path.endswith((".js", ".mjs")) else "model/gltf-binary")
                return self._send(200, kit_files[path], ctype)
            self._json(404, {"error": "not found"})

        def do_POST(self):
            url = urlparse(self.path)
            if url.path not in ("/control", "/perf", "/shot"):
                return self._json(404, {"error": "not found"})
            if token:
                given = self.headers.get("X-Token") or parse_qs(url.query).get("token", [""])[0]
                if not hmac.compare_digest(given, token):
                    return self._json(403, {"error": "missing or wrong token"})
            try:
                n = int(self.headers.get("Content-Length", 0))
                if n > {"/perf": 200_000, "/shot": 16_000_000}.get(url.path, 10_000):
                    return self._json(413, {"error": "too large"})
                cmd = json.loads(self.rfile.read(n) or b"{}")
                if not isinstance(cmd, dict):
                    raise ValueError("expected a JSON object")
                if url.path == "/perf":                # a viewer's performance report (civsim/sim/perf.py)
                    return self._json(200, sim.perf.add(cmd))
                if url.path == "/shot":                # dev: a screenshot test's picture (civsim/sim/shots.py)
                    return self._json(200, sim.shots.add(cmd))
                return self._json(200, sim.control(cmd))
            except (ValueError, TypeError) as e:
                return self._json(400, {"error": str(e)})

        def _stream(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "keep-alive")
            self.end_headers()
            q = sim.subscribe()
            try:
                self.wfile.write(f"data: {json.dumps({'status': sim.status()})}\n\n".encode())
                self.wfile.flush()
                while True:
                    try:
                        data = q.get(timeout=KEEPALIVE_S)
                        self.wfile.write(f"data: {data}\n\n".encode())
                    except queue.Empty:
                        self.wfile.write(b": keepalive\n\n")
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass
            finally:
                sim.unsubscribe(q)
                self.close_connection = True

    return Handler


def watch_data(sim, path, every: float = 1.0):
    """Reload the world file's data sections into the running world whenever the file is saved (dev)."""
    import threading
    import time as _time

    def loop():
        p = Path(path)
        seen = p.stat().st_mtime if p.exists() else 0
        while True:
            _time.sleep(every)
            try:
                m = p.stat().st_mtime
                if m != seen:
                    seen = m
                    r = sim.control({"reload_data": True})
                    print(f"reloaded {p.name}: {r.get('play_result', {}).get('reloaded') or 'no data changed'}", flush=True)
            except Exception as e:                      # a half-saved or broken file: say so, keep the run
                print(f"couldn't reload {path}: {e}", flush=True)
    threading.Thread(target=loop, daemon=True, name="watch-data").start()


def main(argv=None):
    ap = argparse.ArgumentParser(description="Run a world continuously and serve a live viewer.")
    ap.add_argument("--data", required=True, help="directory for the log and checkpoints (created if needed)")
    ap.add_argument("--resume", action="store_true", help="continue from the latest checkpoint in --data")
    ap.add_argument("--auto", action="store_true",
                    help="resume if --data holds a run, otherwise start one (for services that restart the server)")
    ap.add_argument("--world", default=str(DEFAULT_WORLD))
    ap.add_argument("--seed", type=int, default=None)
    ap.add_argument("--backend", default="rule",
                    help="random | rule | decisions | local | planner, or per person: ada=planner,bram=rule")
    ap.add_argument("--tick", default="2.0",
                    help="seconds of wall time per turn (0 = as fast as possible), or 'auto' (S3): the next turn as "
                         "soon as every plan asked for has come back, 1-15 s ('auto:N' for a longest wait of N s)")
    ap.add_argument("--checkpoint-every", type=int, default=200, help="turns between checkpoints")
    ap.add_argument("--keep", type=int, default=5, help="recent checkpoints to keep (plus one per 10,000 turns)")
    ap.add_argument("--log-rotate-mb", type=int, default=256,
                    help="rotate run.jsonl at a checkpoint once it's this big (old pieces are gzipped)")
    ap.add_argument("--workers", type=int, default=4,
                    help="model requests in flight at once (planner minds); match OLLAMA_NUM_PARALLEL")
    ap.add_argument("--log-full-every", type=int, default=10, help="write minds and world state to the log every N turns")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--reload", action="store_true", help="rebuild the 3D page on every request (for working on the viewer)")
    ap.add_argument("--token", default=None, help="required for POST /control (default: none on 127.0.0.1)")
    ap.add_argument("--paused", action="store_true", help="start paused")
    ap.add_argument("--watch-data", action="store_true",
                    help="dev: when the --world file is saved, reload its recipes, items, body... into the running "
                         "world (civsim.world.hotdata; also POST /control {\"reload_data\": true})")
    add_llm_args(ap)
    args = ap.parse_args(argv)
    load_dotenv()

    data = Path(args.data)
    llm = llm_options(args)
    if args.auto:
        args.resume = checkpoint.latest(data) is not None
    try:
        if args.resume:
            path = checkpoint.latest(data)
            argv_used = [a for a in (sys.argv[1:] if argv is None else argv)]
            if path is None:
                raise SystemExit(f"error: no checkpoints in {data} to resume from (drop --resume to start a new run)")
            override = llm if _llm_flags_given(argv_used) else None
            world, minds, backend, llm, extra = checkpoint.load(path, override)
            sim = LiveSim(world, minds, backend, llm, data, args.tick, args.checkpoint_every, args.keep,
                          args.workers, args.log_full_every, resumed_offset=extra.get("log_offset"),
                          history=extra.get("history"), chronicle=extra.get("chronicle"), gazette=extra.get("gazette"))
            if extra.get("gazette") is None:              # N1: a run from before the paper: catch up on recent days
                from civsim.sim.gazette import Gazette
                sim.gazette = Gazette.from_log(world, data / "run.jsonl", data / "gazette.jsonl")
            print(f"resumed {world.name} at turn {world.turn} from {path.name}")
        else:
            if checkpoint.latest(data) is not None:
                raise SystemExit(f"error: {data} already holds a run. Use --resume, or choose a new --data directory.")
            backend = parse_backend(args.backend)
            world = World.from_file(args.world, seed=args.seed)
            minds = build_minds(world, backend, llm)
            sim = LiveSim(world, minds, backend, llm, data, args.tick, args.checkpoint_every, args.keep,
                          args.workers, args.log_full_every)
            sim.save()                                    # turn 0, so --resume always has something
            print(f"started {world.name} (seed {world.seed}) in {data}")
    except DecisionsError as e:
        raise SystemExit(f"error: {e}. Start your model server (for Ollama: `ollama serve`) or check the model flags.")

    loopback = args.host in ("127.0.0.1", "localhost", "::1")
    token = args.token or (None if loopback else secrets.token_urlsafe(16))
    httpd = ThreadingHTTPServer((args.host, args.port), make_handler(sim, token, reload=args.reload))
    httpd.daemon_threads = True
    sim.paused = args.paused
    sim.world_path = args.world
    if args.watch_data:
        watch_data(sim, args.world)
    sim.rotate_bytes = args.log_rotate_mb * 1_000_000
    sim.start()
    print(f"3D world: http://{args.host}:{args.port}/3d")
    print(f"viewer: http://{args.host}:{args.port}   tick {args.tick}{'' if str(args.tick).startswith('auto') else 's'}   checkpoints every {args.checkpoint_every} turns")
    if token and not args.token:
        print(f"control token: {token}")

    done = threading.Event()

    def shutdown(*_):
        if not done.is_set():
            done.set()
            threading.Thread(target=httpd.shutdown, daemon=True).start()

    signal.signal(signal.SIGINT, shutdown)
    signal.signal(signal.SIGTERM, shutdown)
    try:
        httpd.serve_forever()
    finally:
        sim.stop(save=True)
        httpd.server_close()
        print(f"stopped at turn {sim.world.turn}; saved {sim.last_checkpoint}")


def _llm_flags_given(argv) -> bool:
    argv = sys.argv[1:] if argv is None else argv
    return any(a.startswith(("--local-", "--fake", "--talk-model", "--temperature", "--free-tier")) for a in argv)


if __name__ == "__main__":
    main()
