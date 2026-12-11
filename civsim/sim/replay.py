"""Turn a JSONL run log into a compact replay, and optionally a self-contained HTML viewer.

    python -m civsim.sim.replay runs/demo.jsonl --html runs/demo.html
    python -m civsim.sim.replay runs/demo.jsonl -o runs/demo.replay.json
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from civsim.evo.genome import describe
from civsim.mind.llm.prompt import describe_event

VIEWER = Path(__file__).resolve().parents[2] / "viewer" / "viewer.html"
VIEWER_3D = Path(__file__).resolve().parents[2] / "viewer" / "world3d.html"
PLACEHOLDER = "/*__REPLAY__*/null"
HIDDEN_EVENTS = {"moved", "rested"}
CROWD_HIDDEN = {"gathered", "ate", "action_rejected", "offer_made", "offer_expired", "trade_declined",
                "family_proposed", "healed", "hungry", "came_of_age"}
MAX_FRAME_EVENTS = 12
SERIES_GENES = ("curiosity", "social", "ambition", "kin", "metabolism", "vision")
PALETTE = ["#d9653b", "#2f7fbf", "#3c9a5f", "#9b59b6", "#c99a2e", "#1f9e9e"]


def _round(d: dict, nd: int = 2) -> dict:
    return {k: round(v, nd) if isinstance(v, float) else v for k, v in d.items()}


def _hue_color(hue: float) -> str:
    return f"hsl({round(hue * 360)} 55% 42%)"


FIRSTS = {"designed": "invention", "art_made": "artwork", "monument_finished": "monument",
          "settlement_founded": "settlement", "named_place": "named place", "land_changed": "change to the land",
          "descended": "cave", "improved": "improvement", "painted": "cave painting", "performed": "performance",
          "wrote": "book", "summit": "summit"}


def _first_key(e: dict):
    """K7: which first an event is, if any: the first of each kind (and of each art kind, blueprint, work)."""
    k, d = e["kind"], e["data"]
    if k not in FIRSTS:
        return None
    sub = d.get("kind") if k in ("art_made", "performed") else d.get("blueprint") if k == "monument_finished" \
        else d.get("work") if k == "land_changed" else d.get("landmark") if k == "summit" else None
    return (f"first {sub or FIRSTS[k]}".replace("_", " "), k, sub)


def _arcana(arc: dict) -> dict:
    """What the viewer needs to draw magic (A8): each lode's colour and power, the places of power, and the
    leylines between them (each node to its nearest two)."""
    from civsim.world import arcana
    nodes = arc.get("nodes", [])
    pts = [tuple(n["pos"]) for n in nodes]
    lines = set()
    for a in pts:
        for b in sorted((p for p in pts if p != a), key=lambda p: ((p[0] - a[0]) ** 2 + (p[1] - a[1]) ** 2, p))[:2]:
            lines.add(tuple(sorted((a, b))))
    return {"lodes": {k: {"colour": v.get("colour", "#ffffff"), "power": v["power"]}
                      for k, v in (arc.get("lodes") or arcana.LODES).items()},
            "nodes": [dict(n) for n in nodes], "lines": [[list(a), list(b)] for a, b in sorted(lines)]}


def fill_forward(frames: list) -> list:
    """Frames leave out what didn't change since the frame before (R1); this puts it back, as the viewers do."""
    for prev, f in zip(frames, frames[1:]):
        for k in SLOW_LAYERS:
            if k not in f and k in prev:
                f[k] = prev[k]
        if prev.get("minds"):
            f.setdefault("minds", {})
            for pid, m in prev["minds"].items():
                if pid in f.get("people", {}):
                    f["minds"][pid] = {**m, **f["minds"].get(pid, {})}
    return frames


def _coarse(v):
    """For deciding whether a mind changed enough to resend: numbers to one decimal place."""
    if isinstance(v, float):
        return round(v, 1)
    if isinstance(v, dict):
        return {k: _coarse(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_coarse(x) for x in v]
    return v


def _caves(caves: dict, landmarks: list) -> dict:
    """What the viewer needs to draw caves (U1): the cells, the mouths, and what's in each cell besides stone
    (ore, a pool), which system it belongs to, and the wonders below."""
    cells = sorted(caves["cells"])
    system_of = {}
    for i, s in enumerate(caves.get("systems", [])):
        for m in s.get("mouths", []):
            system_of[f"{m[0]},{m[1]}"] = i
    return {"cells": cells, "entrances": caves["entrances"],
            "res": {k: {r: n for r, n in v.items() if r != "stone"} for k, v in sorted(caves["cells"].items())
                    if any(r != "stone" for r in v)},
            "systems": [{"id": s["id"], "mouths": s["mouths"], "size": s["size"]} for s in caves.get("systems", [])],
            "wonders": [dict(w) for w in caves.get("wonders", []) or [lm for lm in landmarks if lm.get("underground")]]}


def _heights(spec: dict) -> dict:
    p = spec.get("chunks") or {}
    if p.get("version") != 2:
        return {}
    from civsim.world import geo
    return {"heights": geo.pack(geo.tile_heights(p)), "height_scale": {"max": geo.MAX_M, "min": geo.MIN_M}}


SLOW_LAYERS = ("designs", "artworks", "roads", "sites", "settlements", "place_names", "landwork", "heirlooms",
               "paintings", "ruins", "wards", "rituals", "rituals_done", "awake", "books", "libraries",
               "summits", "society", "strongholds", "graves", "party", "tech")                              # R1: sent only when changed
# Big layers that change often but needn't be seen at once (books' readers, works of art seen): on a live world
# they go out at most once every `throttle` turns (a day), not with every turn (books alone were ~68 KB a turn)
THROTTLED = ("books", "libraries", "artworks", "designs", "summits", "heirlooms", "paintings", "roads")
LIST_LAYERS = ("roads", "paintings", "rituals", "rituals_done", "wards", "awake")


class FrameBuilder:
    """Turns logged turn records into viewer frames, one at a time (used by replays and live servers)."""

    def __init__(self, spec: dict, seed: int, initial_state: dict, backends: dict | None = None):
        self.families = families = "life" in spec
        self.names = {p["id"]: p["name"] for p in spec["people"]}
        self.genomes = {p["id"]: p.get("genome") for p in spec["people"]}
        self.meta = {
            "name": spec.get("name", "world"), "seed": seed, "turns": 0,
            "day_length": spec.get("day_length", 10), "map": spec["map"], "grid": spec.get("grid", "square"),
            **({"clock": {"minutes_per_turn": 15, "day_start": 6, **spec["clock"]}} if spec.get("clock") else {}),   # C1
            "terrain": {sym: t["name"] for sym, t in spec["terrain"].items()},
            # W5: a world with lazy tiles leaves untouched tiles out of its snapshots; they hold these
            "terrain_resources": {sym: {k: v for k, v in t.get("resources", {}).items() if v > 0}
                                  for sym, t in spec["terrain"].items()},
            "elevation": spec.get("elevation"),
            **_heights(spec),                                  # T5: metres per tile, for geo worlds
            **({"landmarks": spec["landmarks"]} if spec.get("landmarks") else {}),      # T6
            **({"caves": _caves(spec["caves"], spec.get("landmarks") or [])} if spec.get("caves") else {}),           # T7, U1
            **({"create": True} if spec.get("designs") or spec.get("monuments") else {}),     # K7: the gallery
            **({"arcana": _arcana(spec["arcana"])} if spec.get("arcana") else {}),           # A8: magic, drawn
            **({"peoples": spec["peoples"]} if spec.get("peoples") else {}),                 # R2: who each band is
            "chunk_size": int((spec.get("chunks") or {}).get("size", 32)),     # the 3D viewer draws in chunks (W6)
            "seasons": spec.get("seasons"),
            "magic": bool(spec.get("magic")),
            "backends": backends or {}, "families": families,
            "body": {"max_satiety": spec.get("body", {}).get("max_satiety", 10),
                     "max_health": spec.get("body", {}).get("max_health", 5), "max_energy": 10,
                     "hunger": spec.get("body", {}).get("hunger", True)},
        }
        from civsim.evo import looks as L
        from civsim.world.lifecycle import LifeRules
        self.life = LifeRules.from_spec(spec.get("life"), int(spec.get("day_length", 10)))
        founder_looks = L.founders(spec, seed)        # the same derivation the world uses
        from civsim.sim.culture import Culture
        self.firsts_seen, self.new_firsts = set(), []
        self.culture = Culture(seed, [p["id"] for p in spec["people"]],
                               {p["id"]: p["band"] for p in spec["people"] if "band" in p})
        self.people = {}
        for i, p in enumerate(spec["people"]):
            color = _hue_color(p["genome"]["hue"]) if families and p.get("genome") else PALETTE[i % len(PALETTE)]
            self.people[p["id"]] = {"name": p["name"], "traits": p.get("traits", []), "color": color, "generation": 0,
                                    **({"band": p["band"]} if "band" in p else {}),
                                    **self._body(founder_looks.get(p["id"]), p.get("genome"))}
        self.recipes = {n: {"kind": r["kind"], "description": r.get("description", ""), "cost": r["cost"]}
                        for n, r in spec["recipes"].items()}
        self.initial = {
            "tiles": {f"{t['pos'][0]},{t['pos'][1]}": {"r": t["resources"], "b": t["building_id"]}
                      for t in initial_state["tiles"]},
            "people": {p["id"]: p for p in initial_state["people"]},
        }
        self.frames: list[dict] = []
        self.carried: list[dict] = []
        self.kept = 0
        self.turns_seen = 0
        self.pending_tiles: dict = {}
        self.series = {"turn": [], "pop": [], "generation": [], "known": [], "genes": {g: [] for g in SERIES_GENES}}

    def _body(self, looks: dict | None, genome: dict | None) -> dict:
        """What the 3D viewer needs to draw someone: looks, and the ages at which they grow up and grow old."""
        from civsim.evo import looks as L
        out = {"looks": L.shown(looks, genome)} if looks else {}
        if self.life:
            m = (genome or {}).get("metabolism", 1.0)
            out.update(adult_age=round(self.life.adult_age / m), lifespan=round(self.life.lifespan / m))
        return out

    def add_person(self, pid: str, name: str, genome: dict | None, generation: int = 0, parents=None,
                   looks: dict | None = None) -> None:
        self.names[pid] = name
        self.genomes[pid] = genome
        color = _hue_color(genome["hue"]) if genome and "hue" in genome else PALETTE[len(self.people) % len(PALETTE)]
        band = next((self.people[q]["band"] for q in (parents or []) if "band" in self.people.get(q, {})), None)
        self.people[pid] = {"name": name, "traits": describe(genome) if genome else [], "color": color,
                            "generation": generation, **({"parents": parents} if parents else {}),
                            **({"band": band} if band is not None else {}),
                            **self._body(looks, genome)}

    def add(self, t: dict, every: int = 1) -> dict | None:
        """Feed one turn record; returns the new frame, or None if this turn isn't kept."""
        families = self.families
        self.turns_seen += 1
        self.culture.update(t["turn"], t["events"])
        for e in t["events"]:                                  # K7: the world's firsts, for the gallery
            first = _first_key(e)
            if first and first not in self.firsts_seen:
                self.firsts_seen.add(first)
                text = describe_event(e, "", self.names)
                if text:
                    self.new_firsts.append({"turn": t["turn"], "what": first[0], "text": text,
                                            **({"pos": e["data"]["pos"]} if isinstance(e["data"].get("pos"), list) else {})})
        for e in t["events"]:
            if e["kind"] == "born":
                d = e["data"]
                self.add_person(d["child"], d["name"], d["genome"], d["generation"], d["parents"], d.get("looks"))
            if e["kind"] in HIDDEN_EVENTS or (families and e["kind"] in CROWD_HIDDEN):
                continue
            text = describe_event(e, "", self.names)
            if text:
                item = {"who": e["actor"], "kind": e["kind"], "text": text}
                if e["kind"] == "talked" and e["data"].get("message"):          # C1: the words, for speech bubbles
                    item.update(say=e["data"]["message"], tone=e["data"].get("tone") or "friendly", to=e["data"]["to"])
                self.carried.append(item)
        state = t.get("state")
        if state is None:
            if not families and "observations" in t:
                raise SystemExit("This log has no per-turn world state; re-run it with the current runner.")
            return None
        self.pending_tiles.update(state["tiles"])
        self.kept += 1
        if (self.kept - 1) % every:
            return None
        minds = {}
        for pid, m in t.get("minds", {}).items():
            dbg = m.get("debug", {})
            mind = {"drives": _round(m["drives"]), "mood": round(m["mood"], 2), "task": m.get("task"),
                    "goal": m.get("goal"), "recalled": m.get("recalled", [])[:2 if families else 3],
                    "days": m.get("memory", {}).get("days", 0)}
            if not families:
                mind.update(boredom=m.get("boredom", 0), interests=m.get("interests", {}),
                            relations={k: v["trust"] for k, v in m.get("relations", {}).items()},
                            top=m.get("memory", {}).get("top", []))
            if "top" in dbg:
                mind.update(options=dbg["top"], chosen=dbg.get("chosen"))
            for k in ("journal", "beliefs", "intention", "promises", "emotions", "aspiration", "projects", "follow_through",
                      "values", "value_shifts", "belief_book", "creed", "creeds", "chapters"):
                if m.get(k):
                    mind[k] = m[k]
            if dbg.get("plan") or dbg.get("step"):
                mind.update(plan=dbg.get("plan"), thought=dbg.get("thought"), step=dbg.get("step"))
            minds[pid] = mind
        living = state["people"]
        frame = {
            "turn": t["turn"],
            "people": {p["id"]: {k: p[k] for k in ("pos", "inventory", "energy", "satiety", "health", "alive",
                                                    "known_recipes", "capacity", "born", "depth", "talent", "burning",
                                                    "magus", "held", "doing", "skills")
                                     if k in p}
                       | {"culture": self.culture.of(p["id"], p.get("inventory"))}
                       for p in living},
            "buildings": [[b["type"], b["pos"][0], b["pos"][1], b["owner_id"]]
                          + ([b["material"], bool(b.get("burning"))] if b.get("material") else [])
                          for b in state["buildings"]],
            **({"weather": state["weather"]} if "weather" in state else {}),
            **({"place_names": state["place_names"]} if state.get("place_names") else {}),
            **({k: state[k] for k in ("roads", "settlements", "sites", "landwork", "strongholds", "graves", "party", "tech") if state.get(k)}),
            **({"artworks": {k: v for k, v in state["artworks"].items() if v.get("pos")}} if state.get("artworks") else {}),
            **({"parts": state["parts"]} if "parts" in state else {}),
            **({"animals": state["animals"]} if "animals" in state else {}),
            "tiles": self.pending_tiles,
            **({"firsts": self.new_firsts} if self.new_firsts else {}),
            **({"designs": state["designs"]} if state.get("designs") else {}),
            **({"paintings": state["paintings"]} if state.get("paintings") else {}),      # U1: on cave walls
            **({k: state[k] for k in ("heirlooms", "rituals", "wards", "rituals_done", "ruins", "awake", "books",
                                      "libraries", "summits", "society") if state.get(k)}),   # A6, A8, G1; writing; L5
            "actions": {pid: {"type": a["type"], "params": {k: v for k, v in a["params"].items() if k != "message"},
                              "message": a["params"].get("message"), "reason": a.get("reason", "")}
                        for pid, a in t.get("actions", {}).items()},
            "minds": minds,
            "events": self.carried[-MAX_FRAME_EVENTS:],
        }
        self._leave_out_unchanged(frame)
        self.frames.append(frame)
        self.pending_tiles, self.carried = {}, []
        self.new_firsts = []
        series = self.series
        series["turn"].append(t["turn"])
        series["pop"].append(len(living))
        n = max(1, len(living))
        series["generation"].append(round(sum(p.get("generation", 0) for p in living) / n, 2))
        series["known"].append(round(sum(len(p["known_recipes"]) for p in living) / n, 2))
        for g in SERIES_GENES:
            vals = [self.genomes[p["id"]][g] for p in living if self.genomes.get(p["id"])]
            series["genes"][g].append(round(sum(vals) / len(vals), 3) if vals else None)
        return frame

    def series_point(self) -> dict | None:
        """The latest value of each chart series (worlds with families), for live streaming."""
        if not self.families or not self.series["turn"]:
            return None
        s = self.series
        return {"turn": s["turn"][-1], "pop": s["pop"][-1], "generation": s["generation"][-1],
                "known": s["known"][-1], "genes": {g: v[-1] for g, v in s["genes"].items()}}

    def _leave_out_unchanged(self, frame: dict) -> None:
        """R1: slow-changing layers and each person's mind go into a frame only when they changed since the last
        one (the viewers carry them forward). A layer that has emptied is sent empty, once."""
        last = self.__dict__.setdefault("_last_layers", {})
        sent = self.__dict__.setdefault("_sent_at", {})
        every = self.__dict__.get("throttle", 0)            # live: big slow layers at most this often (turns)
        for k in SLOW_LAYERS:
            if every and k in THROTTLED and k in frame and frame["turn"] - sent.get(k, -10**9) < every:
                del frame[k]                                # (not compared now: it goes out, changed, when it's time)
                continue
            cur = frame.get(k)
            s = json.dumps(cur, sort_keys=True, separators=(",", ":")) if cur is not None else None
            if s is None:
                if last.get(k) not in (None, "EMPTY"):
                    frame[k] = [] if k in LIST_LAYERS else {}
                    last[k] = "EMPTY"
                continue
            if s == last.get(k):
                del frame[k]
            else:
                last[k] = s
                sent[k] = frame["turn"]
        seen = self.__dict__.setdefault("_last_minds", {})
        for pid in list(frame.get("minds") or {}):        # each part of a mind, only when it moved (at 0.1)
            mind, mine = frame["minds"][pid], seen.setdefault(pid, {})
            for key in list(mind):
                s = json.dumps(_coarse(mind[key]), sort_keys=True, separators=(",", ":"))
                if mine.get(key) == s:
                    del mind[key]
                else:
                    mine[key] = s
            if not mind:
                del frame["minds"][pid]

    def fold_into_head(self, dropped: list) -> None:
        """Before frames are dropped from the front (live buffers), carry what they held into the new first frame,
        so the buffer always starts complete."""
        if not self.frames:
            return
        head = self.frames[0]
        for f in reversed(dropped):
            for k in SLOW_LAYERS:
                if k in f and k not in head:
                    head[k] = f[k]
            for pid, m in (f.get("minds") or {}).items():
                if pid in head.get("people", {}):
                    have = head.setdefault("minds", {}).setdefault(pid, {})
                    for k, v in m.items():
                        have.setdefault(k, v)

    def result(self, frames: list | None = None) -> dict:
        frames = self.frames if frames is None else frames
        meta = dict(self.meta, turns=self.turns_seen, frames=len(frames))
        return {"meta": meta, "people": self.people, "recipes": self.recipes, "initial": self.initial,
                "frames": frames, "series": self.series if self.families else None}


def build_replay(log_path: str | Path, every: int = 1) -> dict:
    """every > 1 keeps one frame in N (events from skipped turns are folded into the next kept frame)."""
    from civsim.sim.log import read_lines
    lines = list(read_lines(log_path))
    header = next(l for l in lines if l["type"] == "header")
    b = FrameBuilder(header["world"], header["seed"], header["initial_state"], header.get("backends", {}))
    for t in (l for l in lines if l["type"] == "turn"):
        b.add(t, every)
    return b.result()


def write_html(replay: dict, out: str | Path, template: str | Path = VIEWER, characters: bool = False,
               textures: bool = False) -> Path:
    from civsim.sim import characters as C
    from civsim.sim.assets import fill
    html = fill(Path(template).read_text())      # model assets (3D viewer only; a no-op elsewhere)
    html = C.fill(html, "embed" if characters else "none")        # animated people: embedded on request (about 3 MB)
    from civsim.sim import vendor
    html = vendor.fill(html, "embed")            # three.js itself (H0): pinned, works offline (3D viewer only)
    from civsim.sim import textures as T
    html = T.fill(html, "embed" if textures else "none")   # walk-view ground and sky light (H1), on request (about 6.5 MB)
    if PLACEHOLDER not in html:
        raise SystemExit(f"viewer template {template} is missing the {PLACEHOLDER} placeholder")
    blob = json.dumps(replay, separators=(",", ":")).replace("</", "<\\/")
    out = Path(out)
    out.write_text(html.replace(PLACEHOLDER, blob))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description="Build a replay (and viewer page) from a run log.")
    ap.add_argument("log")
    ap.add_argument("-o", "--out", help="write replay JSON here")
    ap.add_argument("--html", help="write a self-contained viewer page here")
    ap.add_argument("--every", type=int, default=1, help="keep one logged frame in N (for long runs)")
    ap.add_argument("--html3d", help="write a self-contained 3D viewer page here")
    ap.add_argument("--characters", action="store_true",
                    help="embed animated KayKit people in the 3D page (adds about 4.7 MB)")
    ap.add_argument("--textures", action="store_true",
                    help="embed Poly Haven ground textures and sky light for the walk view (adds about 6.5 MB)")
    args = ap.parse_args(argv)
    replay = build_replay(args.log, every=args.every)
    if args.html3d:
        path = write_html(replay, args.html3d, VIEWER_3D, characters=args.characters, textures=args.textures)
        print(f"3D viewer: {path} ({path.stat().st_size // 1024} KB) - open it in a browser (works offline; three.js is embedded)")
    if not (args.out or args.html or args.html3d):
        args.html = str(Path(args.log).with_suffix(".html"))
    if args.out:
        Path(args.out).write_text(json.dumps(replay, separators=(",", ":")))
        print(f"replay: {args.out} ({Path(args.out).stat().st_size // 1024} KB, {len(replay['frames'])} frames)")
    if args.html:
        path = write_html(replay, args.html)
        print(f"viewer: {path} ({path.stat().st_size // 1024} KB) - open it in a browser")


if __name__ == "__main__":
    main()
