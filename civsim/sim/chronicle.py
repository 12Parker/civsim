"""L8 of docs/longrun-plan.md: a chronicle of the world, a week at a time, so months of a run can be read.

Each week it gathers what mattered from the events: the first of each kind of thing (book, monument, bronze axe,
summit...), settlements founded and grown, leaders, customs, alliances and feuds, monuments finished, and the
deaths of leaders. An entry keeps those lines (always) and the week's numbers; with a model it is also written up
as a short passage in a chronicler's voice (in the background, at the lowest priority). Entries are appended to
<data>/chronicle.jsonl as they're made, and the live server serves them at /chronicle.
"""
from __future__ import annotations

import json
import time
from collections import deque
from pathlib import Path

WEEK_DAYS = 7
ERA_WEEKS = 4             # every 4 weeks the weeks are rolled up into an era
FIRST_OF = {"wrote": "book", "monument_finished": "monument", "art_made": "work of art", "summit": "summit",
            "designed": "invention", "painted": "cave painting", "settlement_founded": "settlement",
            "healed": "healing"}
SYSTEM = ("You are the chronicler of a young world. From the notes on one week, write 2 to 4 sentences of plain, "
          "vivid history in the past tense. Use the names given. Don't invent events that aren't in the notes. "
          'Reply as JSON: {"text": "..."}')
SCHEMA = {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}


class Chronicle:
    def __init__(self, path: str | Path | None = None):
        self.entries: list[dict] = []
        self.pending: list[str] = []
        self.firsts: set = set()
        self.counts = {"born": 0, "died": 0}
        self.path = Path(path) if path else None

    # ------------------------------------------------------------ gathering

    def add(self, world, events: list[dict]) -> dict | None:
        """Feed a turn's events (dicts); returns a finished entry at the end of a week."""
        for e in events:
            k = e["kind"]
            if k in ("born", "died"):
                self.counts[k] += 1
            line = self.describe(world, e)
            if line:
                line = line[:1].upper() + line[1:]
                self.pending.append(line)
                self._news(world, e, line)
        week = world.day_length * WEEK_DAYS
        if world.turn % week != week - 1:              # the last turn of a week
            return None
        day = world.turn // world.day_length + 1
        settlements = (world.__dict__.get("settlements") or {})
        entry = {"week": (world.turn + 1) // week, "from_day": day - WEEK_DAYS + 1, "to_day": day, "turn": world.turn,
                 "lines": self.pending[:40] or ["A quiet week."], "more": max(0, len(self.pending) - 40),
                 "alive": len(world.living_ids()), "born": self.counts["born"], "died": self.counts["died"],
                 "settlements": len(settlements), "text": None}
        self.pending, self.counts = [], {"born": 0, "died": 0}
        self.entries.append(entry)
        self._save(entry)
        if entry["week"] % ERA_WEEKS == 0:
            self._era(entry)
        return entry

    def _era(self, last: dict) -> dict:
        """Roll the last ERA_WEEKS weeks into an era: their weightiest lines, and the change in numbers."""
        weeks = [e for e in self.entries if e.get("week") and last["week"] - ERA_WEEKS < e["week"] <= last["week"]]
        weight = lambda line: (2 if line.startswith("The first") else 0) + (2 if "leader" in line or "alliance" in line
                                                                            or "feud" in line or "founded" in line else 0)
        lines = sorted({ln for e in weeks for ln in e["lines"] if ln != "A quiet week."}, key=lambda ln: -weight(ln))[:12]
        era = {"era": len(getattr(self, "eras", [])) + 1, "weeks": [weeks[0]["week"], last["week"]],
               "from_day": weeks[0]["from_day"], "to_day": last["to_day"], "lines": lines or ["Quiet weeks."],
               "alive": last["alive"], "born": sum(e["born"] for e in weeks), "died": sum(e["died"] for e in weeks),
               "settlements": last["settlements"], "text": None}
        self.__dict__.setdefault("eras", []).append(era)
        self._save({"kind": "era", **era})
        return era

    def describe(self, world, e: dict) -> str | None:
        name = lambda pid: getattr(world.people.get(pid), "name", None) or str(pid)
        people = lambda b: ((world.spec.get("peoples") or {}).get(str(b)) or {}).get("name", f"band {b}")
        k, d = e["kind"], e.get("data") or {}
        if k == "wrote" and d.get("kind") == "map" and "map" not in self.firsts:
            self.firsts.add("map")
            return f"{name(e['actor'])} drew the first map of the world."
        if k in FIRST_OF and k not in self.firsts:
            self.firsts.add(k)
            what = FIRST_OF[k]
            extra = f' ("{d["title"]}")' if d.get("title") else (f" ({d['name']})" if d.get("name") else "")
            return f"The first {what} of the world{extra}, by {name(e['actor'])}."
        if k == "crafted" and d.get("item") and f"crafted:{d['item']}" not in self.firsts \
                and d["item"] in ("bronze", "bronze_axe", "wrought_iron", "iron_axe", "boat", "copper", "poultice", "horse"):
            self.firsts.add(f"crafted:{d['item']}")
            return f"{name(e['actor'])} made the first {d['item'].replace('_', ' ')}."
        if k == "settlement_founded":
            return f"{name(e['actor'])}'s people founded {d.get('name', 'a settlement')}."
        if k == "settlement_grew":
            return f"{d.get('name', 'A settlement')} grew into a {d.get('tier', 'larger place')}."
        if k == "leader_changed" and d.get("leader"):
            return f"{name(d['leader'])} became leader of the {people(d.get('band'))}."
        if k == "custom_adopted":
            return f'The {people(d.get("band"))} took up a custom: "{d.get("text")}"'
        if k in ("alliance_made", "feud_began", "alliance_ended", "feud_ended"):
            a, b = d.get("peoples", [None, None])
            what = {"alliance_made": "made an alliance", "feud_began": "fell into a feud",
                    "alliance_ended": "let their alliance lapse", "feud_ended": "ended their feud"}[k]
            return f"The {people(a)} and the {people(b)} {what}."
        if k == "monument_finished":
            return f"A {str(d.get('blueprint', 'monument')).replace('_', ' ')} was finished" + \
                   (f", dedicated to {d['dedication']}" if d.get("dedication") else "") + "."
        if k == "visited" and d.get("settlement") and f"visit:{d.get('from')}>{d.get('hosts')}" not in self.firsts:
            self.firsts.add(f"visit:{d.get('from')}>{d.get('hosts')}")
            return f"{name(e['actor'])} of the {people(d.get('from'))} came to {d['settlement']}, the first of their people there."
        if k == "landfall":
            return (f"{name(e['actor'])} of the {people(d.get('band'))} made landfall on a far shore "
                    f"({d.get('turns_at_sea', '?')} turns at sea).")
        if k == "learned_recipe" and d.get("watching") and "watching" not in self.firsts:
            self.firsts.add("watching")
            return f"{name(e['actor'])} learned to make a {d['recipe'].replace('_', ' ')} by watching {name(d.get('from'))}: the first apprentice."
        if k == "built" and d.get("type") == "bridge" and "lake_bridge" not in self.firsts and d.get("pos") \
                and world.terrain_at(tuple(d["pos"])).name == "lake":
            self.firsts.add("lake_bridge")
            return f"{name(e['actor'])} built the first bridge out over a lake."
        if k == "party_arrived":                           # H1: a band of heroes
            return f"{d.get('name', 'A band of heroes')} came into the world."
        if k == "quest_done":
            return f'{d.get("party")} finished their quest, "{d.get("quest")}": {d.get("outcome")}'
        if k == "festival":
            return f"The {people(d.get('band'))} held their {d.get('season')} festival at {d.get('place')} ({d.get('came')} came)."
        if k == "stronghold_claimed":                      # strongholds of an older age
            if d.get("from_band") is not None:
                return f"{name(e['actor'])} of the {people(d.get('band'))} seized {d.get('name')} from the {people(d['from_band'])}."
            return f"The {people(d.get('band'))} claimed {d.get('name')}, an old {d.get('kind')} ({name(e['actor'])} took it)."
        if k == "stronghold_abandoned":
            return f"{d.get('name')} stood empty again; the {people(d.get('band'))} had left it."
        if k == "dungeon_cleared":
            return f"{name(e['actor'])} reached the deepest room of {d.get('name')}."
        if k == "delved" and d.get("hoard"):
            return f"{name(e['actor'])} brought {d['hoard']} up out of {d.get('name')}."
        if k == "delved" and d.get("learned") and f"delve-learn:{d['learned']}" not in self.firsts:
            self.firsts.add(f"delve-learn:{d['learned']}")
            return (f"In {d.get('name')}, {name(e['actor'])} found old carvings showing how to make "
                    f"{d['learned'].replace('_', ' ')}.")
        if k == "fell_to_ruin":
            r = world.recipes.get(d.get("type"))
            if r is not None and (r.kind == "monument" or sum(r.cost.values()) > 15):
                return f"The old {str(d['type']).replace('_', ' ')} fell to ruin, untended."
            return None
        if k == "died" and _was_leader(world, e["actor"]):
            return f"{name(e['actor'])}, once leader of their people, died ({d.get('cause', 'of old age')})."
        return None

    # ------------------------------------------------------------ news: each line as it happens (ticker, digest)

    NEWS = 1000

    def _news(self, world, e: dict, line: str) -> None:
        news = self.__dict__.get("news")
        if news is None:
            news = self.__dict__["news"] = deque(maxlen=self.NEWS)
            self.__dict__["news_n"] = 0
        d = e.get("data") or {}
        pos = d.get("pos") if isinstance(d.get("pos"), list) else None
        if pos is None and e.get("actor") in world.people:
            pos = list(world.people[e["actor"]].pos)
        self.__dict__["news_n"] += 1
        news.append({"i": self.news_n, "t": round(time.time(), 1), "turn": world.turn, "kind": e["kind"], "text": line,
                     **({"pos": pos} if pos else {}), **({"who": e["actor"]} if e.get("actor") else {})})

    def news_after(self, i: int = 0, limit: int = 50) -> list[dict]:
        items = list(self.__dict__.get("news", ()))    # (a copy first: the sim thread adds while the server reads)
        return [n for n in items if n["i"] > i][-limit:]

    # ------------------------------------------------------------ prose, persistence

    def write_up(self, entry: dict, client) -> None:
        """Ask a model for the passage (blocking; call it from a worker)."""
        notes = "\n".join(f"- {line}" for line in entry["lines"])
        span = (f"Era {entry['era']} of the world (its weeks {entry['weeks'][0]} to {entry['weeks'][1]}, " if "era" in entry
                else f"Week {entry['week']} of the world (call it week {entry['week']}; ") + f"days {entry['from_day']} to {entry['to_day']})"
        prompt = (f"{span}. {entry['alive']} people living; {entry['born']} born, {entry['died']} died.\nNotes:\n{notes}")
        try:
            out = client.complete_json(SYSTEM, prompt, SCHEMA, max_tokens=220)
            text = str(out.get("text") or "").strip()
            if text:
                entry["text"] = text[:900]
                self._save(entry, update=True)
        except Exception:
            pass                                       # the lines stand on their own

    def _save(self, entry: dict, update: bool = False) -> None:
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a") as f:
            f.write(json.dumps({**entry, **({"update": True} if update else {})}) + "\n")

    def recent(self, n: int = 52) -> list[dict]:
        return self.entries[-n:]


def _was_leader(world, pid: str) -> bool:
    soc = world.__dict__.get("society") or {}
    return pid in (soc.get("leaders") or {}).values() or pid in (soc.get("former_leaders") or ())
