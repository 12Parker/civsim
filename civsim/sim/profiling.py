"""Profile a run with the standard library's cProfile (`runner --profile out.pstats`, `soak --profile`).

    python -m civsim.sim.runner --world worlds/realm.json --turns 200 --profile runs/realm.pstats
    python -m civsim.sim.profiling runs/realm.pstats --top 40 --sort tottime     # read one again later

The .pstats file opens in snakeviz or `python -m pstats`; py-spy (`py-spy record -o flame.svg -- python -m ...`)
gives a flame graph without changing anything here (both are optional dev tools, not dependencies).
"""
from __future__ import annotations

import argparse
import cProfile
import io
import pstats
from pathlib import Path


def profiled(fn, out: str, top: int = 25, sort: str = "cumulative"):
    """Run fn() under cProfile, save the stats to `out`, print the `top` functions; returns fn's result."""
    prof = cProfile.Profile()
    try:
        return prof.runcall(fn)
    finally:
        prof.dump_stats(out)
        print(report(out, top, sort))


def report(path: str, top: int = 25, sort: str = "cumulative", only: str = "civsim") -> str:
    buf = io.StringIO()
    st = pstats.Stats(path, stream=buf)
    st.sort_stats(sort)
    st.print_stats(only, top) if only else st.print_stats(top)
    root = str(Path(__file__).resolve().parents[2]) + "/"
    return f"profile saved to {path}\n" + buf.getvalue().replace(root, "")


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description="Print a saved profile.")
    ap.add_argument("path")
    ap.add_argument("--top", type=int, default=30)
    ap.add_argument("--sort", default="cumulative", choices=["cumulative", "tottime", "ncalls"])
    ap.add_argument("--all", action="store_true", help="include the standard library, not only civsim")
    a = ap.parse_args(argv)
    print(report(a.path, a.top, a.sort, None if a.all else "civsim"))


if __name__ == "__main__":
    main()
