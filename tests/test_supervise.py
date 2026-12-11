"""L3 of docs/longrun-plan.md: the supervisor restarts a server that dies, and keeps what it said."""
import sys

from civsim.sim import supervise


def test_restarts_after_crashes_until_a_clean_exit(tmp_path):
    count = tmp_path / "n"
    prog = ("import sys, pathlib; p = pathlib.Path(sys.argv[1]); n = int(p.read_text()) if p.exists() else 0; "
            "p.write_text(str(n + 1)); print('run', n); sys.exit(1 if n < 2 else 0)")
    waits = []
    restarts = supervise.supervise([sys.executable, "-c", prog, str(count)], tmp_path / "crashes",
                                   first_wait=5, sleep=waits.append)
    assert restarts == 2 and count.read_text() == "3" and waits == [5, 10]     # back-off doubles
    logs = sorted((tmp_path / "crashes").glob("crash-*.log"))
    assert logs and "exit code 1" in logs[-1].read_text() and "run" in logs[-1].read_text()


def test_server_command_resumes():
    cmd = supervise.server_command(["--data", "runs/x"])
    assert cmd[1:3] == ["-m", "civsim.sim.server"] and "--auto" in cmd
    assert supervise.server_command(["--data", "x", "--resume"]).count("--auto") == 0
