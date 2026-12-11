"""L3 of docs/longrun-plan.md: keep a live server running for months.

    python -m civsim.sim.supervise -- --data runs/realms --world worlds/realms.json --backend planner ... --auto

Runs `python -m civsim.sim.server <args>` and starts it again whenever it dies, after a pause that doubles from 5 s
to 5 minutes (and resets once it has stayed up 10 minutes). With `--auto` the server resumes from its latest
checkpoint, so a crash costs at most one checkpoint interval; the supervisor adds `--auto` if neither it nor
`--resume` is given. The last lines a crashed server printed are kept in <data>/crashes/ (the newest 10).
Ctrl-C or SIGTERM stops the server and the supervisor.
"""
from __future__ import annotations

import signal
import subprocess
import sys
import time
from collections import deque
from pathlib import Path

KEEP_CRASHES = 10


def server_command(args: list[str]) -> list[str]:
    if "--auto" not in args and "--resume" not in args:
        args = [*args, "--auto"]
    return [sys.executable, "-m", "civsim.sim.server", *args]


def data_dir(args: list[str]) -> Path:
    return Path(args[args.index("--data") + 1]) if "--data" in args else Path(".")


def supervise(cmd: list[str], crash_dir: Path, first_wait: float = 5.0, max_wait: float = 300.0,
              settled_after: float = 600.0, max_restarts: int | None = None, sleep=time.sleep) -> int:
    """Run cmd until it exits cleanly (0) or we're told to stop; returns the number of restarts."""
    stopping, child, restarts, wait = False, None, 0, first_wait

    def stop(signum, frame):
        nonlocal stopping
        stopping = True
        if child and child.poll() is None:
            child.terminate()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(sig, stop)
        except ValueError:                                # not the main thread (tests)
            pass
    while True:
        started, tail = time.time(), deque(maxlen=200)
        child = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
        for line in child.stdout:                         # pass the server's output through, keep its tail
            sys.stdout.write(line); sys.stdout.flush()
            tail.append(line)
        code = child.wait()
        if stopping or code == 0:
            return restarts
        up = time.time() - started
        crash_dir.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        (crash_dir / f"crash-{stamp}-{restarts:04d}.log").write_text(f"exit code {code} after {up:.0f} s\n" + "".join(tail))
        for old in sorted(crash_dir.glob("crash-*.log"))[:-KEEP_CRASHES]:
            old.unlink(missing_ok=True)
        if max_restarts is not None and restarts >= max_restarts:
            return restarts
        wait = first_wait if up >= settled_after else min(max_wait, wait if restarts == 0 else wait * 2)
        print(f"[supervise] server exited with code {code} after {up:.0f} s; restarting in {wait:.0f} s", flush=True)
        sleep(wait)
        restarts += 1


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "--":
        argv = argv[1:]
    if "--data" not in argv:
        raise SystemExit("usage: python -m civsim.sim.supervise -- --data <dir> [server arguments]")
    supervise(server_command(argv), data_dir(argv) / "crashes")


if __name__ == "__main__":
    main()
