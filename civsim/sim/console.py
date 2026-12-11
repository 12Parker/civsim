"""A console for a running world (DFHack's, Luanti's chat commands): look inside people and set things up from a
terminal, through the server's own HTTP API (so everything is checked by the world like any god command).

    python -m civsim.sim.console                         # the dev server (http://127.0.0.1:8768)
    python -m civsim.sim.console --url http://127.0.0.1:8766 --token T
    python -m civsim.sim.console -c "status" -c "inspect Ada"     # run commands and exit

Commands (type `help` inside):
    status | pause | resume | step [n] | tick SECONDS | checkpoint | reload      (reload: world file data)
    who [text]                       people (alive), filtered by name
    inspect NAME [section]           one person in full; sections: person action events mind backend options stats
    give NAME ITEM [N] | bless NAME | move NAME X,Y | food X,Y [N]
    rain | clear | storm | hunger on|off | ignite X,Y | douse X,Y | party X,Y [SIZE]
    perf [minutes] | health | digest [hours]
"""
from __future__ import annotations

import argparse
import cmd
import json
import shlex
import sys
import urllib.error
import urllib.parse
import urllib.request

SECTIONS = ("person", "extra", "action", "events", "observation", "options", "mind", "backend", "stats", "experience")


class Client:
    def __init__(self, url: str, token: str | None = None):
        self.url, self.token = url.rstrip("/"), token

    def get(self, path: str, text: bool = False):
        with urllib.request.urlopen(self.url + path, timeout=30) as r:
            body = r.read().decode()
        return body if text else json.loads(body)

    def control(self, body: dict) -> dict:
        headers = {"Content-Type": "application/json"}
        if self.token:
            headers["X-Token"] = self.token
        req = urllib.request.Request(self.url + "/control", data=json.dumps(body).encode(), headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            raise ValueError(_err(e)) from None


def _err(e: urllib.error.HTTPError) -> str:
    try:
        return json.loads(e.read()).get("error", str(e))
    except Exception:
        return str(e)


def _xy(s: str) -> list[int]:
    x, y = s.replace(" ", "").split(",")
    return [int(x), int(y)]


class Console(cmd.Cmd):
    intro = "civsim console: `help` for commands, `quit` to leave."
    prompt = "civsim> "

    def __init__(self, client: Client, out=sys.stdout):
        super().__init__(stdout=out)
        self.c, self.out = client, out
        self._people = None

    # ------------------------------------------------------------ helpers

    def say(self, *lines) -> None:
        for line in lines:
            print(line, file=self.out)

    def people(self, refresh: bool = False) -> dict:
        if self._people is None or refresh:
            self._people = {pid: p["name"] for pid, p in self.c.get("/people").items() if p.get("alive")}
        return self._people

    def pid(self, name: str) -> str:
        ps = self.people()
        if name in ps:
            return name
        low = name.lower()
        hits = [pid for pid, n in ps.items() if n.lower() == low] or [pid for pid, n in ps.items() if n.lower().startswith(low)]
        if not hits:
            hits = [pid for pid, n in self.people(refresh=True).items() if n.lower().startswith(low)]
        if len(hits) != 1:
            raise ValueError(f"no one called {name!r}" if not hits else f"{name!r} could be {', '.join(ps[h] for h in hits[:6])}")
        return hits[0]

    def god(self, **cmd) -> None:
        r = self.c.control({"god": cmd})
        self.say(f"ok (turn {r.get('turn')})")

    def onecmd(self, line):
        try:
            return super().onecmd(line)
        except (ValueError, KeyError, IndexError) as e:
            self.say(f"error: {e}")
        except urllib.error.URLError as e:
            self.say(f"can't reach {self.c.url}: {e.reason}")

    def emptyline(self):
        return False

    # ------------------------------------------------------------ the run

    def do_status(self, arg):
        """status: turn, paused, people alive"""
        s = self.c.get("/status")
        self.say(f"turn {s.get('turn')}{' (paused)' if s.get('paused') else ''}, {s.get('alive', '?')} alive"
                 + (f", note: {s['note']}" if s.get("note") else ""))

    def do_pause(self, arg):
        """pause the run"""
        self.c.control({"paused": True}); self.say("paused")

    def do_resume(self, arg):
        """resume the run"""
        self.c.control({"paused": False}); self.say("running")

    def do_step(self, arg):
        """step [n]: n turns while paused"""
        for _ in range(int(arg or 1)):
            r = self.c.control({"step": True})
        self.say(f"turn {r.get('turn')}")

    def do_tick(self, arg):
        """tick SECONDS: wall time per turn (or auto)"""
        self.c.control({"tick_seconds": arg.strip() or "2"}); self.say(f"tick {arg}")

    def do_checkpoint(self, arg):
        """checkpoint: save now"""
        self.c.control({"checkpoint": True}); self.say("saved")

    def do_reload(self, arg):
        """reload: the world file's recipes, items, body... into the running world"""
        r = self.c.control({"reload_data": True})
        self.say(f"reloaded: {r.get('play_result', {}).get('reloaded') or 'nothing changed'}")

    # ------------------------------------------------------------ people

    def do_who(self, arg):
        """who [text]: people, filtered by name"""
        ps = self.people(refresh=True)
        hits = sorted((n, pid) for pid, n in ps.items() if arg.lower() in n.lower())
        self.say(*[f"  {n} ({pid})" for n, pid in hits[:60]], f"{len(hits)} of {len(ps)}")

    def do_inspect(self, arg):
        """inspect NAME [section]: one person in full (person action events mind backend options stats ...)"""
        parts = shlex.split(arg)
        if not parts:
            raise ValueError("inspect who?")
        r = self.c.get("/inspect?" + urllib.parse.urlencode({"person": self.pid(parts[0])}))
        if len(parts) > 1:
            if parts[1] not in r:
                raise ValueError(f"sections: {', '.join(k for k in SECTIONS if k in r)}")
            self.say(json.dumps(r[parts[1]], indent=1))
            return
        p, a = r["person"], r.get("action") or {}
        self.say(f"{r['name']} ({r['id']}), {'alive' if r['alive'] else 'dead'} at {p['pos']}, turn {r['turn']}",
                 f"  body: satiety {p['satiety']}, energy {p['energy']}, health {p['health']}",
                 f"  carries: {p['inventory'] or 'nothing'}",
                 f"  knows: {', '.join(p['known_recipes']) or 'nothing'}",
                 f"  did: {a.get('type', '-')} {a.get('params') or ''} because {a.get('reason') or '?'}",
                 f"  happened: {', '.join(e['kind'] for e in r.get('events', [])) or 'nothing'}")
        b, m = r.get("backend") or {}, r.get("mind") or {}
        self.say(f"  mind: {b.get('type', '?')}, task {m.get('task')}, mood {m.get('mood')}, drives {m.get('drives')}")
        if isinstance(b.get("plan"), dict):
            self.say(f"  plan: {b['plan'].get('text')}")
        self.say(f"  ({len(r.get('options') or [])} options last turn; `inspect {parts[0]} SECTION` for more)")

    def do_give(self, arg):
        """give NAME ITEM [N]"""
        name, item, *n = shlex.split(arg)
        self.god(do="give", person=self.pid(name), item=item, n=int(n[0]) if n else 1)

    def do_bless(self, arg):
        """bless NAME: full belly, health, energy"""
        self.god(do="bless", person=self.pid(arg.strip()))

    def do_move(self, arg):
        """move NAME X,Y"""
        name, xy = arg.rsplit(" ", 1)
        self.god(do="move", person=self.pid(name.strip()), pos=_xy(xy))

    def do_food(self, arg):
        """food X,Y [N]: berries on a tile"""
        xy, *n = arg.split()
        self.god(do="food", pos=_xy(xy), amount=int(n[0]) if n else 5)

    def do_rain(self, arg):
        """rain: start rain"""
        self.god(do="rain")

    def do_clear(self, arg):
        """clear: stop rain"""
        self.god(do="clear")

    def do_storm(self, arg):
        """storm: a storm now"""
        self.god(do="storm")

    def do_hunger(self, arg):
        """hunger on|off"""
        self.god(do="hunger", on=arg.strip() == "on")

    def do_ignite(self, arg):
        """ignite X,Y: set the building there alight"""
        self.god(do="ignite", pos=_xy(arg))

    def do_douse(self, arg):
        """douse X,Y"""
        self.god(do="douse", pos=_xy(arg))

    def do_party(self, arg):
        """party X,Y [SIZE]: a band of heroes arrives"""
        xy, *n = arg.split()
        self.god(do="party", pos=_xy(xy), size=int(n[0]) if n else 4)

    # ------------------------------------------------------------ how it's going

    def do_perf(self, arg):
        """perf [minutes]"""
        self.say(self.c.get(f"/perf?format=text&minutes={arg.strip() or 30}", text=True))

    def do_health(self, arg):
        """health: the server's warnings"""
        self.say(json.dumps(self.c.get("/health"), indent=1))

    def do_digest(self, arg):
        """digest [hours]"""
        self.say(self.c.get(f"/digest?format=text&hours={arg.strip() or 12}", text=True))

    def do_quit(self, arg):
        """quit"""
        return True

    do_exit = do_quit
    do_EOF = do_quit


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="A console for a running world.")
    ap.add_argument("--url", default="http://127.0.0.1:8768")
    ap.add_argument("--token", default=None)
    ap.add_argument("-c", "--command", action="append", default=[], help="run this command and exit (repeatable)")
    a = ap.parse_args(argv)
    con = Console(Client(a.url, a.token))
    if a.command:
        for line in a.command:
            con.onecmd(line)
        return 0
    try:
        con.cmdloop()
    except KeyboardInterrupt:
        print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
