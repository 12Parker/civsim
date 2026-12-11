"""Keep a world running in the background: restarted if it crashes, started again after a reboot.

    python -m civsim.sim.service show    --data runs/valley -- --backend planner --local-model qwen2.5:7b-instruct --tick 5
    python -m civsim.sim.service install --data runs/valley -- --backend planner --local-model qwen2.5:7b-instruct --tick 5
    python -m civsim.sim.service uninstall --data runs/valley

On macOS this is a LaunchAgent (~/Library/LaunchAgents); on Linux a systemd user unit
(~/.config/systemd/user). Everything after `--` goes to `civsim.sim.server`, which runs with --auto:
it resumes the run in --data if there is one, otherwise starts it. Stopping the service sends
SIGTERM, which checkpoints the world first. Server output goes to <data>/server.log.
"""
from __future__ import annotations

import argparse
import platform
import re
import shlex
import subprocess
import sys
from pathlib import Path
from xml.sax.saxutils import escape

ROOT = Path(__file__).resolve().parents[2]


def label_for(data: Path) -> str:
    return "com.civsim." + re.sub(r"[^A-Za-z0-9.-]+", "-", data.resolve().name).strip("-").lower()


def command(data: Path, server_args: list[str]) -> list[str]:
    return [sys.executable, "-m", "civsim.sim.server", "--data", str(data.resolve()), "--auto", *server_args]


def launchd_plist(data: Path, server_args: list[str]) -> str:
    args = "".join(f"\n    <string>{escape(a)}</string>" for a in command(data, server_args))
    log = escape(str(data.resolve() / "server.log"))
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>{label_for(data)}</string>
  <key>ProgramArguments</key>
  <array>{args}
  </array>
  <key>WorkingDirectory</key><string>{escape(str(ROOT))}</string>
  <key>EnvironmentVariables</key><dict><key>PYTHONPATH</key><string>{escape(str(ROOT))}</string></dict>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>30</integer>
  <key>ExitTimeOut</key><integer>60</integer>
  <key>StandardOutPath</key><string>{log}</string>
  <key>StandardErrorPath</key><string>{log}</string>
</dict>
</plist>
"""


def systemd_unit(data: Path, server_args: list[str]) -> str:
    log = data.resolve() / "server.log"
    return f"""[Unit]
Description=civsim world ({data.resolve().name})
After=network-online.target

[Service]
WorkingDirectory={ROOT}
Environment=PYTHONPATH={ROOT}
ExecStart={shlex.join(command(data, server_args))}
Restart=always
RestartSec=30
KillSignal=SIGTERM
TimeoutStopSec=60
StandardOutput=append:{log}
StandardError=append:{log}

[Install]
WantedBy=default.target
"""


def target(data: Path) -> tuple[str, Path, str]:
    """(kind, file path, file contents) for this machine."""
    if platform.system() == "Darwin":
        return "launchd", Path.home() / "Library" / "LaunchAgents" / f"{label_for(data)}.plist", "plist"
    return "systemd", Path.home() / ".config" / "systemd" / "user" / f"{label_for(data)}.service", "unit"


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    server_args = argv[argv.index("--") + 1:] if "--" in argv else []
    argv = argv[:argv.index("--")] if "--" in argv else argv
    ap = argparse.ArgumentParser(description="Run a civsim world as a background service.")
    ap.add_argument("action", choices=["show", "install", "uninstall"])
    ap.add_argument("--data", required=True)
    args = ap.parse_args(argv)
    data = Path(args.data)
    kind, path, _ = target(data)
    text = launchd_plist(data, server_args) if kind == "launchd" else systemd_unit(data, server_args)

    if args.action == "show":
        print(f"# {path}\n{text}")
        return
    if args.action == "install":
        data.mkdir(parents=True, exist_ok=True)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        if kind == "launchd":
            subprocess.run(["launchctl", "unload", str(path)], capture_output=True)
            subprocess.run(["launchctl", "load", "-w", str(path)], check=True)
        else:
            subprocess.run(["systemctl", "--user", "daemon-reload"], check=True)
            subprocess.run(["systemctl", "--user", "enable", "--now", path.name], check=True)
        print(f"installed {path}\nlog: {data.resolve() / 'server.log'}")
        return
    if path.exists():
        if kind == "launchd":
            subprocess.run(["launchctl", "unload", "-w", str(path)], capture_output=True)
        else:
            subprocess.run(["systemctl", "--user", "disable", "--now", path.name], capture_output=True)
        path.unlink()
        print(f"removed {path}; the run in {data} is kept (resume it any time)")
    else:
        print(f"no service installed for {data}")


if __name__ == "__main__":
    main()
