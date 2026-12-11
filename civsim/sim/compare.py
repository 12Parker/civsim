"""Compare backends on the same worlds and seeds.

    python -m civsim.sim.compare --backends rule,decisions --seeds 3 --turns 100 --free-tier
    python -m civsim.sim.compare --backends random,rule,decisions --fake

Reports, per backend: deaths, invalid-action rate, how differently the people behave
(mean pairwise total-variation distance of action mixes), trades, recipes spread,
buildings, LLM calls/fallbacks/tokens/cost, and wall time.
"""
from __future__ import annotations

import argparse
import statistics
import time
from itertools import combinations

from civsim.env import load_dotenv
from civsim.sim.runner import DEFAULT_WORLD, add_llm_args, build_minds, llm_options, llm_usage, run
from civsim.world.world import World


def _mix(world, pid) -> dict[str, float]:
    st = world.stats[pid]
    total = sum(v["ok"] for v in st.values()) or 1
    return {k: v["ok"] / total for k, v in st.items() if v["ok"]}


def _tv(a, b) -> float:
    return 0.5 * sum(abs(a.get(k, 0) - b.get(k, 0)) for k in set(a) | set(b))


def evaluate(backend: str, seeds: list[int], turns: int, args) -> dict:
    rows = []
    for seed in seeds:
        world = World.from_file(args.world, seed=seed)
        initial_known = sum(len(p.known_recipes) for p in world.people.values())
        minds = build_minds(world, backend, llm_options(args))
        t0 = time.monotonic()
        run(world, minds, turns)
        ok = sum(v["ok"] for st in world.stats.values() for v in st.values())
        bad = sum(v["rejected"] for st in world.stats.values() for v in st.values())
        pids = sorted(world.people)
        rows.append({
            "deaths": sum(not p.alive for p in world.people.values()),
            "invalid": bad / max(1, ok + bad),
            "divergence": statistics.mean(_tv(_mix(world, a), _mix(world, b)) for a, b in combinations(pids, 2)),
            "trades": sum(1 for o in world.offers.values() if o.status == "accepted"),
            "learned": sum(len(p.known_recipes) for p in world.people.values()) - initial_known,
            "buildings": len(world.buildings),
            "seconds": time.monotonic() - t0,
            "usage": llm_usage(minds),
        })
    agg = {k: statistics.mean(r[k] for r in rows)
           for k in ("deaths", "invalid", "divergence", "trades", "learned", "buildings", "seconds")}
    usages = [r["usage"] for r in rows if r["usage"]]
    if usages:
        agg["llm_calls"] = sum(u["calls"] for u in usages)
        agg["fallbacks"] = sum(u["fallbacks"] for u in usages)
        agg["tokens"] = sum(u["input_tokens"] for u in usages)
        agg["cost_usd"] = sum(u["cost_usd"] for u in usages)
    return agg


def main(argv=None):
    load_dotenv()            # before the parser, so .env can set the local model defaults
    ap = argparse.ArgumentParser(description="Compare mind backends.")
    ap.add_argument("--world", default=str(DEFAULT_WORLD))
    ap.add_argument("--backends", default="rule,decisions")
    ap.add_argument("--seeds", type=int, default=3)
    ap.add_argument("--turns", type=int, default=100)
    add_llm_args(ap)
    args = ap.parse_args(argv)
    load_dotenv()

    seeds = list(range(1, args.seeds + 1))
    print(f"{args.seeds} seeds x {args.turns} turns, world {args.world}")
    header = f"{'backend':<10}{'deaths':>8}{'invalid':>9}{'diverge':>9}{'trades':>8}{'learned':>9}{'built':>7}{'secs':>8}"
    print(header + f"{'calls':>8}{'fallbk':>8}{'tokens':>10}{'cost$':>9}")
    for b in args.backends.split(","):
        r = evaluate(b.strip(), seeds, args.turns, args)
        line = (f"{b:<10}{r['deaths']:>8.2f}{r['invalid']:>9.1%}{r['divergence']:>9.3f}{r['trades']:>8.1f}"
                f"{r['learned']:>9.1f}{r['buildings']:>7.1f}{r['seconds']:>8.1f}")
        if "llm_calls" in r:
            line += f"{r['llm_calls']:>8}{r['fallbacks']:>8}{r['tokens']:>10,}{r['cost_usd']:>9.4f}"
        print(line, flush=True)


if __name__ == "__main__":
    main()
