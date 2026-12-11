"""Evolving the day's rules (E4 of docs/day-plan.md): MAP-Elites over the numbers of the new mechanics.

The day plan added many numbers nobody can tune by hand: how long things take to make, how fast practice counts,
how hungry an hour makes you, how much sleep restores, how fast study goes, how fields grow, how food spoils. Here
they are a genome (`RULE_GENES`), written into a world as `day.rules`, and searched:

- **behaviour** (the two axes of the archive): the share of waking hours spent making things (craft, build,
  tend, study, lessons) and the number of trades among the living (skills of 8+ hours);
- **fitness**: societies that last and keep making things: persistence × (1 + generations) × (1 + variety of
  things made / 4) × (1 + log(1 + 10 × things made a person a day)) × (1 + the share who are journeymen or
  better) × (1 - the share who starved), and halved when no one reached journeyman.

    python -m civsim.evo.rules --iterations 4 --batch 12 --days 30 --out runs/rules.json   # archive + .html
    python -m civsim.evo.rules --show runs/rules.json                                       # the best per cell

Rule bots only (fast and reproducible); each evaluation is one small evolution world with real days (worldgen
--day). The defaults are the point (1.0 for each) the search starts from, so the archive says where it went.
"""
from __future__ import annotations

import argparse
import json
import random
import statistics
from collections import Counter
from multiprocessing import Pool
from pathlib import Path

RULE_GENES: dict[str, tuple[float, float, float]] = {     # name -> (low, high, default)
    "craft_hours": (0.4, 2.0, 1.0),       # × hours a craft or building takes
    "practice": (0.5, 2.5, 1.0),          # × how fast practice counts toward a skill
    "hunger_per_hour": (0.25, 0.55, 0.4),
    "sleep_per_hour": (1.1, 1.9, 1.5),
    "study": (0.4, 2.5, 1.0),             # × insight an hour of study earns
    "field_grow": (0.4, 2.0, 1.0),        # × grain a tended field grows
    "spoil": (0.0, 2.0, 1.0),             # × how fast raw food spoils
}
BODY = {"hunger_per_hour", "sleep_per_hour"}
DEFAULT = {g: d for g, (_, _, d) in RULE_GENES.items()}
MAKING = {"craft", "build", "tend", "study", "lesson", "shape", "place", "contribute"}
SHARE_BINS = [0, 0.03, 0.06, 0.1, 0.15, 0.25, 1.01]
TRADE_BINS = [0, 2, 4, 6, 9, 13, 100]


def clamp(g: dict) -> dict:
    return {k: round(max(lo, min(hi, float(g.get(k, d)))), 4) for k, (lo, hi, d) in RULE_GENES.items()}


def mutate(g: dict, rng: random.Random, rate: float = 0.4, sigma: float = 0.15) -> dict:
    out = dict(g)
    for k, (lo, hi, _) in RULE_GENES.items():
        if rng.random() < rate:
            out[k] = out[k] + rng.gauss(0, sigma * (hi - lo))
    return clamp(out)


def random_rules(rng: random.Random) -> dict:
    return clamp({k: rng.uniform(lo, hi) for k, (lo, hi, _) in RULE_GENES.items()})


def apply_rules(spec: dict, rules: dict) -> dict:
    """Write a rules genome into a world with real days."""
    r = clamp(rules)
    spec.setdefault("day", {})["rules"] = {k: v for k, v in r.items() if k not in BODY}
    spec.setdefault("body", {}).update({k: v for k, v in r.items() if k in BODY})
    return spec


def evaluate(rules: dict, seed: int, days: int) -> dict:
    from civsim.evo import worldgen
    from civsim.sim.runner import build_minds, step
    from civsim.world import routine, skills
    from civsim.world.world import World
    try:
        spec = worldgen.generate(worldgen.WORLD_DEFAULT, seed=seed, day=True)
    except worldgen.InvalidWorld:
        return {"invalid": True}
    apply_rules(spec, rules)
    w = World(spec, seed=seed)
    minds = build_minds(w, "rule")
    start = len(w.living_ids())
    making = awake = 0
    made, deaths = Counter(), Counter()
    for _ in range(days * w.day_length):
        before = {pid: {k: v["ok"] for k, v in w.stats[pid].items()} for pid in w.living_ids()}
        nows = {pid: routine.now(w, w.people[pid])[0] for pid in w.living_ids()}
        for e in step(w, minds):
            if e["kind"] == "crafted":
                made[e["data"]["item"]] += 1
            elif e["kind"] == "built":
                made[e["data"]["type"]] += 1
            elif e["kind"] == "died":
                deaths[e["data"]["cause"]] += 1
        for pid, b in before.items():
            if pid not in w.stats or nows[pid] == "sleep":
                continue
            for k, v in w.stats[pid].items():
                if v["ok"] > b.get(k, 0):
                    awake += 1
                    making += k in MAKING
        if not w.living_ids():
            break
    living = [w.people[p] for p in w.living_ids()]
    trades = len({skills.trade_of(p) for p in living} - {None})
    journeyman = any(skills.level(p, t) >= 3 for p in living for t in skills.hours(p))
    skilled = sum(1 for p in living if any(skills.level(p, t) >= 3 for t in skills.hours(p))) / max(1, len(living))
    ever = len(w.people)
    starved = deaths.get("starvation", 0) / max(1, ever)
    persistence = (w.turn / w.day_length) / days
    gens = max((p.generation for p in w.people.values()), default=0)
    import math
    per_day = sum(made.values()) / max(1, len(living)) / max(1, w.turn / w.day_length)
    fitness = (persistence * (1 + gens) * (1 + len(made) / 4) * (1 + math.log1p(10 * per_day)) * (1 + skilled)
               * (1 - starved) * (1.0 if journeyman else 0.5))
    return {"rules": clamp(rules), "seed": seed, "fitness": round(fitness, 3), "making_share": round(making / max(1, awake), 4),
            "trades": trades, "alive": len(living), "started": start, "born": ever - start, "starved": deaths.get("starvation", 0),
            "generations": gens, "variety": len(made), "made": sum(made.values()), "journeyman": journeyman,
            "made_per_day": round(per_day, 3), "skilled": round(skilled, 3)}


def _job(args):
    rules, seed, days = args
    return evaluate(rules, seed, days)


def _bin(v: float, edges: list) -> int:
    for i in range(len(edges) - 1):
        if edges[i] <= v < edges[i + 1]:
            return i
    return len(edges) - 2


def cell(m: dict) -> str:
    return f"{_bin(m['making_share'], SHARE_BINS)},{_bin(m['trades'], TRADE_BINS)}"


def map_elites(iterations: int, batch: int, days: int, seeds: int, workers: int, seed: int = 0) -> dict:
    rng = random.Random(seed)
    archive: dict = {}
    evals = 0
    for it in range(iterations):
        cands = [dict(DEFAULT)] if it == 0 else []
        while len(cands) < batch:
            if archive and rng.random() < 0.7:
                parent = archive[rng.choice(sorted(archive))]["rules"]
                cands.append(mutate(parent, rng))
            else:
                cands.append(random_rules(rng))
        jobs = [(c, sd, days) for c in cands for sd in range(1, seeds + 1)]
        if workers > 1:
            with Pool(workers) as pool:
                results = pool.map(_job, jobs)
        else:
            results = [_job(j) for j in jobs]
        evals += len(jobs)
        for i, c in enumerate(cands):
            runs = [r for r in results[i * seeds:(i + 1) * seeds] if not r.get("invalid")]
            if not runs:
                continue
            m = {k: statistics.mean(r[k] for r in runs) for k in ("fitness", "making_share", "trades", "alive", "born",
                                                                    "starved", "generations", "variety", "made",
                                                                    "made_per_day", "skilled")}
            m["journeyman"] = sum(r["journeyman"] for r in runs) / len(runs)
            m["rules"] = c
            key = cell(m)
            if key not in archive or m["fitness"] > archive[key]["fitness"]:
                archive[key] = m
        best = max(archive.values(), key=lambda m: m["fitness"]) if archive else None
        print(f"iteration {it + 1}: {len(archive)} cells, best fitness {best['fitness']:.2f}" if best else "no cells", flush=True)
    return {"archive": archive, "evaluations": evals, "days": days, "seeds": seeds,
            "share_bins": SHARE_BINS, "trade_bins": TRADE_BINS, "defaults": DEFAULT}


def show(res: dict) -> str:
    rows = sorted(res["archive"].items(), key=lambda kv: -kv[1]["fitness"])
    lines = [f"{len(rows)} cells, {res['evaluations']} evaluations, {res['days']} days x {res['seeds']} seeds",
             f"{'cell':<6}{'fitness':>8}{'making':>8}{'trades':>7}{'alive':>6}{'born':>6}{'starved':>8}{'variety':>8}  rules"]
    for k, m in rows:
        rules = " ".join(f"{g}={v:g}" for g, v in m["rules"].items() if abs(v - DEFAULT[g]) > 1e-9) or "defaults"
        lines.append(f"{k:<6}{m['fitness']:>8.2f}{m['making_share']:>8.1%}{m['trades']:>7.1f}{m['alive']:>6.1f}"
                     f"{m['born']:>6.1f}{m['starved']:>8.1f}{m['variety']:>8.1f}  {rules}")
    return "\n".join(lines)


def archive_html(res: dict) -> str:
    import html
    rows = "".join(
        f"<tr><td>{html.escape(k)}</td><td>{m['fitness']:.2f}</td><td>{m['making_share']:.1%}</td><td>{m['trades']:.1f}</td>"
        f"<td>{m['alive']:.1f}</td><td>{m['born']:.1f}</td><td>{m['starved']:.1f}</td><td>{m['variety']:.1f}</td>"
        f"<td>{html.escape(', '.join(f'{g} {v:g}' for g, v in m['rules'].items()))}</td></tr>"
        for k, m in sorted(res["archive"].items(), key=lambda kv: -kv[1]["fitness"]))
    return ("<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'><title>Day rules archive</title><style>"
            ":root{color-scheme:light dark}body{font:14px system-ui;margin:16px}table{border-collapse:collapse}"
            "td,th{border-bottom:1px solid #8884;padding:4px 8px;text-align:right}td:last-child{text-align:left}"
            "</style></head><body><h1>Day rules: MAP-Elites archive</h1>"
            f"<p>{res['evaluations']} evaluations, {res['days']} days × {res['seeds']} seeds. Cells: making share × trades.</p>"
            "<table><tr><th>cell</th><th>fitness</th><th>making</th><th>trades</th><th>alive</th><th>born</th>"
            f"<th>starved</th><th>variety</th><th>rules</th></tr>{rows}</table></body></html>")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--iterations", type=int, default=4)
    ap.add_argument("--batch", type=int, default=12)
    ap.add_argument("--days", type=int, default=30)
    ap.add_argument("--seeds", type=int, default=1)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--out", default=None)
    ap.add_argument("--show", default=None, help="print an archive saved with --out")
    a = ap.parse_args(argv)
    if a.show:
        print(show(json.loads(Path(a.show).read_text())))
        return 0
    res = map_elites(a.iterations, a.batch, a.days, a.seeds, a.workers)
    print(show(res))
    if a.out:
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.out).write_text(json.dumps(res, indent=1))
        Path(a.out).with_suffix(".html").write_text(archive_html(res))
        print("saved:", a.out, "and", Path(a.out).with_suffix(".html"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
