"""A4 of docs/research-ideas.md: one plan a day for each people's townsfolk (after the Mechanism-Guided ABM's
group-level inference: one call for a group instead of one per person, ~6-8x fewer calls).

With `--band-plans` (planner backend with `--protagonists`), each morning the council looks at each people's
townsfolk (those living by rules today, S5) and asks the model once for the whole group: what does the people need
today, and who does what? Each townsperson gets a task for the day (`mind.band_task`: make something, gather
something, work on a project), which their rule bot (goal_bot) takes up when they're fed, rested and safe.
Protagonists keep planning in their own words. One call per people per day: in the realms, 8 a day.

The council sits on the sim side, like the attention director: it reads the world to write the prompt, and only
ever writes to minds.
"""
from __future__ import annotations

from collections import Counter

WAKE_HOUR = 7
MAX_MEMBERS = 12
SYSTEM = ("You are the elders of a small people in a simulated world, deciding what each of your folk does today so "
          "the people does well: enough food, the tools and shelter it needs, and its projects moving. Reply with JSON.")
SCHEMA = {"type": "object", "properties": {
    "need": {"type": "string"},
    "tasks": {"type": "array", "maxItems": MAX_MEMBERS, "items": {"type": "object", "properties": {
        "who": {"type": "string"}, "do": {"type": "string", "enum": ["make", "gather", "project", "rest"]},
        "what": {"type": "string"}}, "required": ["who", "do"]}}},
    "required": ["need", "tasks"]}


class Council:
    def __init__(self):
        self.day = -1
        self.pending: dict = {}            # band -> (future, names -> pid, day)
        self.stats = Counter()

    def __getstate__(self):
        state = dict(self.__dict__)
        state["pending"] = {}                                # a council in flight sits again tomorrow
        return state

    # ------------------------------------------------------------ every turn

    def update(self, world, minds) -> None:
        for b, (future, names, day) in list(self.pending.items()):
            if future.done():
                del self.pending[b]
                try:
                    self._apply(future.result(), names, minds, day)
                except Exception:                           # noqa: BLE001 - no tasks today: they go by habit
                    self.stats["failed"] += 1
        t = world.turn
        from civsim.world import clock
        day = t // world.day_length
        hour = clock.hour(world) if clock.enabled(world) else (t % world.day_length) * 24 / world.day_length
        if day == self.day or not WAKE_HOUR <= hour < 18:
            return
        self.day = day
        for b, folk in sorted(self._townsfolk(world, minds).items()):
            if len(folk) < 2 or b in self.pending:
                continue
            be = minds[folk[0]].backend
            client = be.small_client or be.client
            prompt, names = self.prompt(world, minds, b, folk)
            self.stats["calls"] += 1
            if be.pool is not None:
                self.pending[b] = (be._submit(2, client.complete_json, SYSTEM, prompt, SCHEMA, max_tokens=500),
                                   names, day)
            else:
                try:
                    self._apply(client.complete_json(SYSTEM, prompt, SCHEMA, max_tokens=500), names, minds, day)
                except Exception:                           # noqa: BLE001
                    self.stats["failed"] += 1

    @staticmethod
    def _townsfolk(world, minds) -> dict[int, list[str]]:
        from civsim.world import society
        out: dict[int, list[str]] = {}
        for pid in world.living_ids():
            m = minds.get(pid)
            if m is None or not hasattr(m.backend, "voice") or m.backend.voiced:
                continue
            b = society.band(world, pid) if world.spec.get("society") else 0
            out.setdefault(b, []).append(pid)
        return {b: sorted(v)[:MAX_MEMBERS] for b, v in out.items()}

    def prompt(self, world, minds, band: int, folk: list[str]) -> tuple[str, dict]:
        people = (world.spec.get("peoples") or {}).get(str(band), {})
        name = people.get("name", f"band {band}")
        food = {n for n, r in world.resource_types.items() if r.food}
        lines = [f"The {name}, day {world.turn // world.day_length + 1}."]
        obs0 = world.observe(folk[0])
        me0 = obs0["self"]
        held = Counter()
        for pid in folk:
            held.update(world.people[pid].inventory)
        meals = sum(n for k, n in held.items() if k in food)
        lines.append(f"Food carried among us: {meals} ({', '.join(f'{n} {k}' for k, n in held.most_common() if k in food) or 'none'}).")
        if me0.get("commons"):
            lines.append("Commons: " + "; ".join(f'{c["name"]} {c["stock"]}/{c["cap"]} ({c["health"]})'
                                                for c in me0["commons"]) + ".")
        if me0.get("market"):
            lines.append("Today is market day.")
        pj = me0.get("projects") or {}
        if pj.get("blueprints"):
            lines.append("Projects we could make: " + ", ".join(pj["blueprints"]) + ".")
        so = me0.get("society") or {}
        if so.get("customs"):
            lines.append("Our customs: " + "; ".join(so["customs"][-4:]) + ".")
        lines.append("Our folk (you decide for these):")
        names = {}
        recipes = obs0["catalog"]["recipes"]
        for pid in folk:
            p, m = world.people[pid], minds[pid]
            names[p.name.lower()] = pid
            o = world.observe(pid)["self"]
            skills = ", ".join(f'{k} ({v["level"]})' for k, v in sorted((o.get("skills") or {}).items(),
                                                                        key=lambda kv: -kv[1]["hours"])[:2])
            inv = ", ".join(f"{n} {k}" for k, n in Counter(p.inventory).most_common(4)) or "nothing"
            can = [r for r in sorted(p.known_recipes) if r in recipes][:5]
            lines.append(f"- {p.name}: {o.get('trade') or 'no trade yet'}{'; ' + skills if skills else ''}; carries {inv}; "
                         f"can make {', '.join(can) or 'nothing yet'}" + (f'; hopes: {m.aspiration}' if getattr(m, 'aspiration', '') else ""))
        lines.append('Reply {"need": what the people most needs today, "tasks": [{"who": a name above, "do": '
                     '"make"|"gather"|"project"|"rest", "what": the item, resource or project}]}, one task each.')
        return "\n".join(lines), names

    def _apply(self, reply, names: dict, minds, day: int) -> None:
        if not isinstance(reply, dict):
            raise ValueError("not an object")
        need = str(reply.get("need", ""))[:120]
        given = 0
        for t in reply.get("tasks") or []:
            if not isinstance(t, dict):
                continue
            pid = names.get(str(t.get("who", "")).strip().lower())
            do = t.get("do")
            if pid is None or pid not in minds or do not in ("make", "gather", "project", "rest"):
                continue
            what = str(t.get("what") or "").strip().lower().replace(" ", "_")[:40]
            minds[pid].band_task = {"day": day, "do": do, "what": what, "need": need}
            given += 1
        self.stats["tasks"] += given
        if not given:
            raise ValueError("no usable tasks")
