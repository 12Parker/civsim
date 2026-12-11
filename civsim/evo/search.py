"""Evolution across runs.

    python -m civsim.evo.search control    --seeds 6 --turns 2000        # is anything being selected?
    python -m civsim.evo.search ga         --generations 8 --pop 12      # evolve founder genomes
    python -m civsim.evo.search map-elites --iterations 6 --batch 12 --out runs/archive.json

- control: every person also carries a shadow genome, inherited from the same parents in the same
  way but with no effect (life.shadow). Real and shadow genes share one family tree and one drift,
  so a gene whose real mean moves away from its shadow, run after run, is under selection. (The
  older control, `--neutral`, reran each world with genes from random living people; those runs
  mostly failed to grow, since that removes the very selection that makes a population grow.)
- ga: a plain genetic algorithm over the founders' shared genome in one world.
- map-elites: a grid of worlds by (mean population, recipes known per person), keeping the world
  where societies last longest and reach the most generations in each cell.
"""
from __future__ import annotations

import argparse
import json
import random
import statistics
from multiprocessing import Pool
from pathlib import Path

from civsim.evo import genome as G
from civsim.evo import worldgen
from civsim.evo.metrics import evaluate

POP_BINS = [0, 8, 16, 24, 32, 48, 200]            # mean population
KNOW_BINS = [0, 1.5, 2.5, 3.5, 4.5, 5.5, 20]      # mean recipes known per living person


# ------------------------------------------------------------------ evaluation (top-level: picklable)

def _run(job: dict) -> dict:
    try:
        spec = worldgen.generate(job["world"], seed=job["seed"], founders=job.get("founders", 12),
                                 founder_genomes=job.get("founder_genomes"), life=job.get("life"),
                                 day=job.get("day", False))
    except worldgen.InvalidWorld:
        return {"invalid": True}
    m = evaluate(spec, job["turns"], job["seed"])
    m.pop("genes", None)
    return m


def _mean(runs: list[dict], key: str) -> float:
    return statistics.mean(r[key] for r in runs)


def quality(runs: list[dict]) -> float:
    """Societies that last, across generations."""
    return statistics.mean(r["persistence"] * (1 + r["max_generation"]) for r in runs)


def _map(pool, jobs):
    return pool.map(_run, jobs) if pool else [_run(j) for j in jobs]


# ------------------------------------------------------------------ control experiment

def control(turns: int, seeds: int, workers: int, world: dict | None = None) -> dict:
    world = world or worldgen.WORLD_DEFAULT
    jobs = [{"world": world, "seed": s, "turns": turns, "life": {"inheritance": mode}}
            for mode in ("genetic", "neutral") for s in range(1, seeds + 1)]
    with Pool(workers) as pool:
        results = pool.map(_run, jobs)
    out = {}
    for i, mode in enumerate(("genetic", "neutral")):
        runs = [r for r in results[i * seeds:(i + 1) * seeds] if r.get("births", 0) >= 20 and r["genes_end"]]
        shifts = {g: [r["genes_end"][g] - r["genes_start"][g] for r in runs] for g in G.GENES}
        out[mode] = {"runs": len(runs), "mean_pop": _mean(runs, "mean_pop") if runs else 0,
                     "generations": _mean(runs, "max_generation") if runs else 0,
                     "shift": {g: (statistics.mean(v), statistics.pstdev(v)) if v else (0, 0)
                               for g, v in shifts.items()}}
    return out


def shadow_control(turns: int, seeds: int, workers: int, world: dict | None = None, day: bool = False) -> dict:
    """One run per seed with shadow genomes: per gene, the real shift, the shadow shift and their paired gap.
    With `day` (E2), worlds with real days, skills and food chains, whose people carry the day genes too."""
    world = world or worldgen.WORLD_DEFAULT
    jobs = [{"world": world, "seed": s, "turns": turns, "life": {"shadow": True}, "day": day}
            for s in range(1, seeds + 1)]
    if workers > 1:
        with Pool(workers) as pool:
            results = _map(pool, jobs)
    else:
        results = _map(None, jobs)
    runs = [r for r in results if r.get("births", 0) >= 20 and r.get("genes_end") and r.get("shadow_end")]
    out = {"runs": len(runs), "seeds": seeds, "mean_pop": _mean(runs, "mean_pop") if runs else 0,
           "generations": _mean(runs, "max_generation") if runs else 0, "genes": {}}
    carried = [g for g in G.ALL_GENES if all(g in r["genes_end"] and g in r["shadow_end"] for r in runs)] if runs \
        else list(G.GENES)
    for g in carried:
        real = [r["genes_end"][g] - r["genes_start"][g] for r in runs]
        shadow = [r["shadow_end"][g] - r["genes_start"][g] for r in runs]
        gap = [a - b for a, b in zip(real, shadow)]
        sd = statistics.stdev(gap) if len(gap) > 1 else 0.0
        out["genes"][g] = {"real": statistics.mean(real) if real else 0.0,
                           "shadow": statistics.mean(shadow) if shadow else 0.0,
                           "gap": statistics.mean(gap) if gap else 0.0, "gap_sd": sd,
                           "selected": len(gap) >= 3 and abs(statistics.mean(gap)) > 2 * sd / len(gap) ** 0.5}
    return out


def print_shadow_control(res: dict) -> None:
    print(f"runs with 20+ births: {res['runs']} of {res['seeds']}; mean population {res['mean_pop']:.0f}; "
          f"generations {res['generations']:.0f}")
    print(f"{'gene':<12}{'real shift':>12}{'shadow shift':>14}{'gap':>10}   (share of range; gap +/- sd across runs)")
    for gene, (lo, hi, _) in G.ALL_GENES.items():
        if gene not in res["genes"]:
            continue
        d = res["genes"][gene]
        r = hi - lo
        flag = "  <- selected" if d["selected"] else ""
        print(f"{gene:<12}{d['real'] / r:>+11.1%}{d['shadow'] / r:>+13.1%}{d['gap'] / r:>+9.1%} +/-{d['gap_sd'] / r:<5.1%}{flag}")


def print_control(res: dict) -> None:
    g, n = res["genetic"], res["neutral"]
    print(f"runs with 20+ births: genetic {g['runs']}, neutral {n['runs']}; "
          f"mean population {g['mean_pop']:.0f} vs {n['mean_pop']:.0f}; generations {g['generations']:.0f} vs {n['generations']:.0f}")
    print(f"{'gene':<12}{'genetic shift':>16}{'neutral shift':>16}   (mean change start to end, +/- sd across runs; share of range)")
    for gene, (lo, hi, _) in G.GENES.items():
        a, b = g["shift"][gene], n["shift"][gene]
        flag = "  <- candidate" if g["runs"] >= 3 and abs(a[0]) > 2 * max(a[1], 1e-9) / max(1, g["runs"]) ** 0.5 \
            and abs(a[0]) > 2 * abs(b[0]) and gene != "hue" else ""
        print(f"{gene:<12}{a[0] / (hi - lo):>+9.1%} +/-{a[1] / (hi - lo):<5.1%}{b[0] / (hi - lo):>+9.1%} +/-{b[1] / (hi - lo):<5.1%}{flag}")


# ------------------------------------------------------------------ GA over founder genomes

def ga(generations: int, pop_size: int, turns: int, seeds: int, workers: int, seed: int = 0,
       world: dict | None = None) -> dict:
    rng = random.Random(seed)
    world = world or worldgen.WORLD_DEFAULT
    pop = [G.default_genome()] + [G.random_genome(rng, 0.6) for _ in range(pop_size - 1)]
    history, best = [], None
    with Pool(workers) as pool:
        for gen in range(generations):
            jobs = [{"world": world, "seed": s, "turns": turns, "founder_genomes": [g]}
                    for g in pop for s in range(1, seeds + 1)]
            res = pool.map(_run, jobs)
            fit = [statistics.mean(r.get("person_turns", 0) for r in res[i * seeds:(i + 1) * seeds])
                   for i in range(len(pop))]
            ranked = sorted(zip(fit, range(len(pop))), reverse=True)
            if best is None or ranked[0][0] > best[0]:
                best = (ranked[0][0], pop[ranked[0][1]])
            history.append({"generation": gen, "best": ranked[0][0], "mean": statistics.mean(fit)})
            print(f"generation {gen}: best {ranked[0][0]:.0f} person-turns, mean {statistics.mean(fit):.0f}", flush=True)
            elite = [pop[i] for _, i in ranked[:2]]
            pick = lambda: pop[max(rng.sample(range(len(pop)), 3), key=lambda i: fit[i])]   # noqa: E731
            pop = elite + [G.child_genome(pick(), pick(), rng) for _ in range(pop_size - 2)]
    return {"best_fitness": best[0], "best_genome": best[1], "history": history}


# ------------------------------------------------------------------ MAP-Elites over worlds

def _bin(value: float, edges: list[float]) -> int:
    for i in range(len(edges) - 1):
        if value < edges[i + 1]:
            return i
    return len(edges) - 2


def map_elites(iterations: int, batch: int, turns: int, seeds: int, workers: int, seed: int = 0) -> dict:
    rng = random.Random(seed)
    archive: dict[str, dict] = {}
    tried = 0
    with Pool(workers) as pool:
        for it in range(iterations):
            if it == 0 or not archive:
                worlds = [worldgen.WORLD_DEFAULT] + [worldgen.random_world(rng) for _ in range(batch - 1)]
            else:
                elites = [archive[k]["world"] for k in sorted(archive)]
                worlds = [worldgen.mutate(rng.choice(elites), rng) for _ in range(batch)]
            jobs = [{"world": w, "seed": 1000 * it + 10 * i + s, "turns": turns}
                    for i, w in enumerate(worlds) for s in range(seeds)]
            res = pool.map(_run, jobs)
            for i, w in enumerate(worlds):
                runs = [r for r in res[i * seeds:(i + 1) * seeds] if not r.get("invalid")]
                tried += 1
                if not runs:
                    continue
                q = quality(runs)
                cell = f"{_bin(_mean(runs, 'mean_pop'), POP_BINS)},{_bin(_mean(runs, 'recipes_known'), KNOW_BINS)}"
                if cell not in archive or q > archive[cell]["quality"]:
                    archive[cell] = {"world": w, "quality": round(q, 3), "seed": jobs[i * seeds]["seed"],
                                     "mean_pop": round(_mean(runs, "mean_pop"), 1),
                                     "recipes_known": round(_mean(runs, "recipes_known"), 2),
                                     "generations": round(_mean(runs, "max_generation"), 1),
                                     "persistence": round(_mean(runs, "persistence"), 2),
                                     "births": round(_mean(runs, "births"), 1)}
            best = max((c["quality"] for c in archive.values()), default=0)
            print(f"iteration {it}: {len(archive)} cells filled, best quality {best:.1f}", flush=True)
    return {"pop_bins": POP_BINS, "know_bins": KNOW_BINS, "turns": turns, "seeds": seeds, "evaluated": tried,
            "cells": archive}


def archive_html(archive: dict) -> str:
    """A small standalone page: the grid of elite worlds, shaded by quality."""
    cells, P, K = archive["cells"], archive["pop_bins"], archive["know_bins"]
    top = max((c["quality"] for c in cells.values()), default=1) or 1
    rows = []
    for j in reversed(range(len(K) - 1)):
        tds = [f"<th>{K[j]}–{K[j + 1] if j < len(K) - 2 else '+'}</th>"]
        for i in range(len(P) - 1):
            c = cells.get(f"{i},{j}")
            if not c:
                tds.append("<td class='empty'></td>")
                continue
            shade = 0.15 + 0.75 * c["quality"] / top
            tip = "\n".join(f"{k}: {v}" for k, v in c["world"].items())
            tds.append(f"<td style='background:rgba(62,106,75,{shade:.2f})' title='{tip}'><b>{c['quality']:.1f}</b>"
                       f"<span>{c['generations']:.0f} generations<br>{c['mean_pop']:.0f} people<br>seed {c['seed']}</span></td>")
        rows.append("<tr>" + "".join(tds) + "</tr>")
    head = "<tr><th></th>" + "".join(
        f"<th>{P[i]}–{P[i + 1] if i < len(P) - 2 else '+'}</th>" for i in range(len(P) - 1)) + "</tr>"
    return f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>civsim world archive</title><style>
body{{font:15px/1.45 "Avenir Next","Segoe UI",system-ui,sans-serif;background:#e3ebe1;color:#1f2d26;margin:0;padding:24px}}
h1{{font:600 22px/1.2 "Iowan Old Style",Palatino,Georgia,serif;margin:0 0 6px}} p{{max-width:70ch;margin:6px 0 16px}}
table{{border-collapse:separate;border-spacing:4px}} th{{font-weight:500;font-size:13px;color:#5d7363;padding:4px 8px}}
td{{width:118px;height:86px;border-radius:8px;vertical-align:top;padding:8px;color:#fff}} td.empty{{background:#d3ddd1}}
td b{{font-size:18px;display:block}} td span{{font-size:12px;line-height:1.3;display:block}}
.axis{{font-size:13px;color:#5d7363}}</style></head><body>
<h1>World archive</h1>
<p>Each cell holds the best world found with that mean population (across) and that many recipes known per person (up).
The number is its quality: how long societies lasted times generations reached. Hover a cell for its world genome.
{archive['evaluated']} worlds evaluated, {archive['seeds']} seeds each, {archive['turns']} turns.</p>
<div class="axis">Recipes known per person ↑ &nbsp; Mean population →</div>
<table>{''.join(rows)}{head}</table></body></html>"""


def main(argv=None):
    ap = argparse.ArgumentParser(description="Evolution across runs.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("control", "ga", "map-elites"):
        p = sub.add_parser(name)
        p.add_argument("--turns", type=int, default=1500)
        p.add_argument("--seeds", type=int, default=3)
        p.add_argument("--workers", type=int, default=4)
        p.add_argument("--out", default=None)
        if name == "control":
            p.add_argument("--neutral", action="store_true", help="the older control: rerun with random donors")
            p.add_argument("--day", action="store_true", help="E2: worlds with real days, skills and the day genes")
        if name == "ga":
            p.add_argument("--generations", type=int, default=6)
            p.add_argument("--pop", type=int, default=10)
        if name == "map-elites":
            p.add_argument("--iterations", type=int, default=5)
            p.add_argument("--batch", type=int, default=12)
    args = ap.parse_args(argv)
    if args.cmd == "control":
        if args.neutral:
            res = control(args.turns, args.seeds, args.workers)
            print_control(res)
        else:
            res = shadow_control(args.turns, args.seeds, args.workers, day=args.day)
            print_shadow_control(res)
    elif args.cmd == "ga":
        res = ga(args.generations, args.pop, args.turns, args.seeds, args.workers)
        print("best genome:", {k: round(v, 2) for k, v in res["best_genome"].items()}, "traits:", G.describe(res["best_genome"]))
    else:
        res = map_elites(args.iterations, args.batch, args.turns, args.seeds, args.workers)
        if args.out:
            Path(args.out).parent.mkdir(parents=True, exist_ok=True)
            Path(args.out).with_suffix(".html").write_text(archive_html(res))
            print("archive page:", Path(args.out).with_suffix(".html"))
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(json.dumps(res, indent=1, default=list))
        print("saved:", args.out)


if __name__ == "__main__":
    main()
