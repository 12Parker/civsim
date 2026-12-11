"""N1 of docs/next-plan.md: the Gazette, a daily newspaper of the run.

Each world day becomes an edition with sections (births and deaths, building, exploration, peoples, weather), a lead
story (the day's weightiest item) and the day's numbers. Small things are counted rather than listed ("4 huts
built"). With a model, the lead story is written up in a reporter's voice at the lowest priority. Editions are kept
for the last DAYS days, appended to <data>/gazette.jsonl as they close, and served at /gazette and /paper.

It reads the run's events only (sim side): people in the world can't read it. News people can read is the world's
own (N2, `world/news.py`).
"""
from __future__ import annotations

import gzip
import json
from collections import Counter
from pathlib import Path

SECTIONS = ("Births and deaths", "Ideas", "Building", "Exploration", "Peoples", "Weather")
SEASONS = ("spring", "summer", "autumn", "winter")
PER_SECTION = 12          # the most items a section prints; the rest are counted
BIG_BUILDING = 12         # recipe cost (units) from which a building gets its own story (a hut is 8)
SYSTEM = ("You write the lead story for a small newspaper in a young world. From the facts given, write 2 or 3 "
          "sentences in plain, lively newspaper prose, past tense. Use the names given and invent nothing. "
          'Reply as JSON: {"headline": "...", "text": "..."}')
SCHEMA = {"type": "object", "properties": {"headline": {"type": "string"}, "text": {"type": "string"}},
          "required": ["headline", "text"]}


def _title(s) -> str:
    return str(s or "").replace("_", " ")


def _a(thing: str) -> str:
    """'a statue', 'an old oak', 'the Grey Falls', 'Old Brathaul' (names keep no article)."""
    t = _title(thing).strip()
    if not t or t[0].isupper() or t.startswith(("the ", "a ", "an ")):
        return t
    return ("an " if t[0] in "aeiou" else "a ") + t


class Gazette:
    DAYS = 120

    def __init__(self, path: str | Path | None = None):
        self.path = Path(path) if path else None
        self.editions: list[dict] = []           # closed days, oldest first
        self.today: dict | None = None
        self.firsts: set = set()                 # landmarks seen, caves entered... (each once)
        self.small: Counter = Counter()          # things counted, not listed, today

    # ------------------------------------------------------------ gathering

    def add(self, world, events: list[dict]) -> dict | None:
        """Feed a turn's events; returns the closed edition at the end of a day."""
        day = world.turn // world.day_length + 1
        if self.today is None or self.today["day"] != day:
            self.today = self._new(world, day)
        for e in events:
            k = e["kind"]
            if k == "born":
                self.today["born"] += 1
            elif k == "died":
                self.today["died"] += 1
            item = self.describe(world, e)
            if item:
                section, text, weight = item
                text = text[:1].upper() + text[1:]
                pos = (e.get("data") or {}).get("pos")
                self.today["sections"].setdefault(section, []).append(
                    {"text": text, "weight": weight, "kind": k, "turn": world.turn,
                     **({"pos": list(pos)} if isinstance(pos, (list, tuple)) and len(pos) == 2 else {})})
        if world.turn % world.day_length != world.day_length - 1:
            return None
        return self._close(world)

    def _new(self, world, day: int) -> dict:
        dps = ((world.spec.get("seasons") or {}).get("days_per_season")) or 3
        d0 = day - 1
        return {"day": day, "turn": world.turn, "season": SEASONS[(d0 // dps) % 4], "year": d0 // (dps * 4) + 1,
                "sections": {}, "born": 0, "died": 0, "lead": None, "story": None}

    def _close(self, world) -> dict:
        ed, self.today = self.today, None
        if self.small:
            words = [f"{n} {_title(what)}{'' if n == 1 else 's'}" for what, n in sorted(self.small.items())]
            ed["sections"].setdefault("Building", []).append(
                {"text": "Also built: " + ", ".join(words) + ".", "weight": 0, "kind": "built_small", "turn": world.turn})
            self.small = Counter()
        items = [i for s in SECTIONS for i in ed["sections"].get(s, [])]
        if items:
            lead = max(items, key=lambda i: (i["weight"], -items.index(i)))
            if lead["weight"] > 0:
                ed["lead"] = lead
        ed["alive"] = len(world.living_ids())
        ed["sections"] = {s: ed["sections"][s] for s in SECTIONS if ed["sections"].get(s)}
        for s, items in ed["sections"].items():           # a busy day: the weightiest stories, the rest counted
            if len(items) > PER_SECTION:
                keep = sorted(range(len(items)), key=lambda i: (-items[i]["weight"], i))[:PER_SECTION - 1]
                if ed["lead"] in items and items.index(ed["lead"]) not in keep:
                    keep[-1] = items.index(ed["lead"])
                more = len(items) - len(keep)
                ed["sections"][s] = [items[i] for i in sorted(keep)] + [
                    {"text": f"…and {more} more.", "weight": 0, "kind": "more", "turn": ed["turn"]}]
        self.editions.append(ed)
        del self.editions[:-self.DAYS]
        self._save(ed)
        return ed

    # ------------------------------------------------------------ what makes the paper

    def describe(self, world, e: dict):
        """(section, text, weight) or None. Weight: 0 filler .. 5 front page."""
        name = lambda pid: getattr(world.people.get(pid), "name", None) or str(pid)
        people = lambda b: ((world.spec.get("peoples") or {}).get(str(b)) or {}).get("name", f"band {b}")
        def band(pid):
            from civsim.world import landmarks
            return landmarks.band(world, pid) if pid in world.people else None
        k, d, who = e["kind"], e.get("data") or {}, e.get("actor")
        first = self._first
        if k == "born":
            parents = d.get("parents") or []
            of = " and ".join(name(p) for p in parents[:2])
            return "Births and deaths", f"{d.get('name', 'A child')} was born to {of}.", 1
        if k == "died":
            age = d.get("age")
            days = f", aged {age // world.day_length} days" if isinstance(age, int) else ""
            leader = _was_leader(world, who)
            what = f"{name(who)}{', once a leader of the ' + people(band(who)) + ',' if leader else ''} died ({_title(d.get('cause', 'unknown'))}{days})."
            return "Births and deaths", what, 4 if leader else 2
        if k == "built":
            t = d.get("type")
            r = world.recipes.get(t)
            cost = sum((getattr(r, "cost", None) or {}).values()) if r is not None else 0
            if t == "bridge" or cost >= BIG_BUILDING or getattr(r, "kind", "") == "monument":
                return "Building", f"{name(who)} built a {_title(t)}{' of ' + d['material'] if d.get('material') else ''}.", 3
            self.small[t] += 1
            return None
        if k == "site_founded":
            return "Building", f"{name(who)} began a {_title(d.get('blueprint'))}; work goes on in stages.", 3
        if k == "monument_finished":
            ded = f", dedicated to {d['dedication']}" if d.get("dedication") else ""
            return "Building", f"A {_title(d.get('blueprint'))} was finished{ded}.", 5
        if k == "settlement_founded":
            return "Building", f"{name(who)}'s people founded {d.get('name', 'a new settlement')}.", 4
        if k == "settlement_grew":
            return "Building", f"{d.get('name', 'A settlement')} grew into a {_title(d.get('tier', 'larger place'))}.", 4
        if k == "settlement_walled":
            return "Building", f"{d.get('name', 'A settlement')} now stands behind a wall.", 3
        if k == "collapsed":
            return "Building", f"Part of a building fell in ({', '.join(d.get('pieces', [])[:3])}).", 2
        if k == "designed":
            return "Building", f"{name(who)} invented the {d.get('name', 'something new')}.", 3
        if k == "era_reached":                                   # T6: technology
            return "Ideas", f"The {people(d.get('band'))} enter {d.get('name') or _title(d.get('era'))}.", 5
        if k == "era_lost":
            return "Ideas", (f"The {people(d.get('band'))} have fallen back to the {_title(d.get('era'))} age: "
                             "too few remember what they knew."), 4
        if k == "idea_lost":
            return "Ideas", f"The {people(d.get('band'))} have lost {_title(d.get('idea'))}: its last knower is gone.", 3
        if k == "discovered" and d.get("idea"):
            if first(f"idea:{d.get('recipe')}"):
                return "Ideas", (f"{name(who)} is the first to understand {_title(d.get('recipe'))} "
                                 f"({_title(d.get('era'))} age)."), 4
            return None
        if k == "discovered" and d.get("from_idea"):
            return None
        if k == "discovered" and first(f"recipe:{d.get('recipe')}"):
            return "Building", f"First {_title(d.get('recipe'))}: {name(who)} worked out how to make one.", 3
        if k == "art_made":
            title = f' "{d["title"]}"' if d.get("title") else ""
            return "Peoples", f"{name(who)} made a {_title(d.get('kind', 'work of art'))}{title}.", 2
        if k == "wrote":
            title = f' "{d["title"]}"' if d.get("title") else ""
            return "Peoples", f"{name(who)} wrote a {_title(d.get('kind', 'book'))}{title}.", 2
        if k == "landmark_seen" and first(f"seen:{d.get('landmark')}"):
            return "Exploration", f"{name(who)} sighted {_a(d.get('about') or d.get('kind') or 'a remarkable place')}.", 2
        if k == "landmark_visited" and first(f"visited:{d.get('landmark')}"):
            return "Exploration", (f"{name(who)} reached {_a(d.get('about') or d.get('kind') or 'a remarkable place')}, "
                                   "the first to set foot there."), 3
        if k == "named_place" and first(f"named:{d.get('landmark')}:{d.get('name')}"):
            return "Exploration", f"{name(who)} named a {_title(d.get('kind', 'place'))} {d.get('name')}.", 3
        if k == "summit":
            return "Exploration", f"{name(who)} stood on a summit, {d.get('metres', '?')} m up.", 3
        if k == "descended" and first(f"cave:{who}"):
            return "Exploration", f"{name(who)} went down into a cave for the first time.", 1
        if k == "landfall":
            return "Exploration", (f"{name(who)} of the {people(d.get('band'))} made landfall on a far shore after "
                                   f"{d.get('turns_at_sea', '?')} turns at sea."), 4
        if k == "sailed" and first(f"sailed:{who}"):
            return "Exploration", f"{name(who)} put out to sea.", 2
        if k == "visited" and first(f"visit:{d.get('from')}>{d.get('hosts')}"):
            return "Exploration", f"{name(who)} of the {people(d.get('from'))} came to {d.get('settlement')}, the first of their people there.", 3
        if k == "dungeon_cleared":
            return "Exploration", f"{name(who)} reached the deepest room of {d.get('name')}.", 4
        if k == "hoard_found":
            return "Exploration", f"{name(who)} found {d.get('name', 'a hoard')}.", 4
        if k == "delve_driven_back":
            return "Exploration", f"{name(who)} was driven back out of {d.get('name', 'a dungeon')}.", 1
        if k == "stronghold_claimed":
            if d.get("from_band") is not None:
                return "Peoples", f"{name(who)} of the {people(d.get('band'))} seized {d.get('name')} from the {people(d['from_band'])}.", 4
            return "Peoples", f"The {people(d.get('band'))} claimed {d.get('name')}, an old {_title(d.get('kind'))}.", 4
        if k == "stronghold_abandoned":
            return "Peoples", f"{d.get('name')} stands empty again; the {people(d.get('band'))} have left it.", 2
        if k == "leader_changed" and d.get("leader"):
            return "Peoples", f"{name(d['leader'])} became leader of the {people(d.get('band'))}.", 4
        if k == "custom_adopted":
            return "Peoples", f'The {people(d.get("band"))} took up a custom: "{d.get("text")}".', 3
        if k in ("alliance_made", "feud_began", "alliance_ended", "feud_ended"):
            a, b = (d.get("peoples") or [None, None])[:2]
            what = {"alliance_made": "made an alliance", "feud_began": "fell into a feud",
                    "alliance_ended": "let their alliance lapse", "feud_ended": "ended their feud"}[k]
            return "Peoples", f"The {people(a)} and the {people(b)} {what}.", 4
        if k == "festival":
            return "Peoples", f"The {people(d.get('band'))} held their {d.get('season')} festival at {d.get('place')} ({d.get('came')} came).", 3
        if k == "party_arrived":                             # H1-H3: a band of heroes
            return "Peoples", f"{d.get('name', 'A band of heroes')} came into the world: " + ", ".join(
                f"{name(m)} the {d.get('roles', {}).get(m, 'hero')}" for m in d.get("members", [])) + ".", 5
        if k == "quest_set":
            return "Exploration", f'{d.get("party")} took up a quest: "{d.get("quest")}" ({name(who)}).', 3
        if k == "quest_done":
            return "Exploration", f'{d.get("party")} finished their quest, "{d.get("quest")}": {d.get("outcome")}', 4
        if k == "storm_began":
            return "Weather", "A storm broke over the land.", 2
        if k == "lightning":
            hit = f" a {_title(d['struck'])}, setting it alight" if d.get("struck") else ""
            return "Weather", f"Lightning struck{hit}.", 2 if hit else 1
        if k == "rain_started" and first(f"rain:{world.turn // (world.day_length * 3)}"):
            return "Weather", "Rain came.", 0
        return None

    def _first(self, key: str) -> bool:
        if key in self.firsts:
            return False
        self.firsts.add(key)
        return True

    # ------------------------------------------------------------ reading

    def edition(self, day: int | None = None) -> dict | None:
        if not self.editions:
            return None
        if day is None:
            return self.editions[-1]
        return next((e for e in self.editions if e["day"] == day), None)

    def index(self) -> list[dict]:
        return [{"day": e["day"], "season": e["season"], "year": e["year"],
                 "headline": (e.get("story") or {}).get("headline") or (e["lead"] or {}).get("text"),
                 "items": sum(len(v) for v in e["sections"].values())} for e in self.editions]

    # ------------------------------------------------------------ the lead story in prose, persistence

    def write_up(self, ed: dict, client) -> None:
        """Ask a model for a headline and a short story about the lead (blocking; call it from a worker)."""
        if not ed.get("lead"):
            return
        others = [i["text"] for s in SECTIONS for i in ed["sections"].get(s, []) if i is not ed["lead"]][:6]
        prompt = (f"Day {ed['day']}, {ed['season']} of year {ed['year']}. {ed['alive']} people living; "
                  f"{ed['born']} born, {ed['died']} died today.\nLead: {ed['lead']['text']}\n"
                  + ("Also today:\n" + "\n".join(f"- {t}" for t in others) if others else ""))
        try:
            out = client.complete_json(SYSTEM, prompt, SCHEMA, max_tokens=180)
            head, text = str(out.get("headline") or "").strip(), str(out.get("text") or "").strip()
            if head and text:
                ed["story"] = {"headline": head[:120], "text": text[:700]}
                self._save(ed, update=True)
        except Exception:
            pass                                       # the facts stand on their own

    def _save(self, ed: dict, update: bool = False) -> None:
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a") as f:
            f.write(json.dumps({**ed, **({"update": True} if update else {})}) + "\n")

    # ------------------------------------------------------------ catching up from a run log

    @classmethod
    def from_log(cls, world, log_path: str | Path, path: str | Path | None = None, tail_mb: float = 40) -> "Gazette":
        """A paper for a run that had none: the recent days, rebuilt from the tail of its log. Names come from the
        world as it is now (the dead stay in world.people)."""
        g = cls(path)
        p = Path(log_path)
        if not p.exists():
            return g
        opener = gzip.open if p.suffix == ".gz" else open
        with opener(p, "rb") as f:
            if p.suffix != ".gz":
                size = p.stat().st_size
                f.seek(max(0, size - int(tail_mb * 1e6)))
                f.readline()                           # skip a partial line
            records = []
            for line in f:
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                if isinstance(r, dict) and "turn" in r and r.get("events") is not None:
                    records.append(r)
        saved_turn, saved_path = world.turn, g.path
        g.path = None                                  # the rebuilt days aren't written out again
        try:
            for r in records:
                world.turn = r["turn"]
                g.add(world, r["events"])
        finally:
            world.turn, g.path = saved_turn, saved_path
        g.today, g.small = None, Counter()
        return g


def _was_leader(world, pid) -> bool:
    soc = world.__dict__.get("society") or {}
    return pid in (soc.get("leaders") or {}).values() or pid in (soc.get("former_leaders") or ())
