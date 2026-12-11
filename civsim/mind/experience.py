"""Turning what happened into memories, interests and boredom.

- encode(): events (+ first sightings) -> first-person memories with a salience and valence.
- Interests: per-activity affinities that drift with outcomes, so someone whose trades go well
  becomes more of a trader without being told to. They feed back into drive multipliers.
- Habituation: repeating the same action with nothing good coming of it breeds boredom,
  which pushes curiosity up and makes repeats less memorable.
"""
from __future__ import annotations

from collections import Counter, deque
from dataclasses import dataclass, field


def _qty(d: dict) -> str:
    return ", ".join(f"{v} {k}" for k, v in sorted(d.items())) or "nothing"


@dataclass(frozen=True)
class Impression:
    kind: str
    text: str
    salience: float
    valence: float
    tags: tuple[str, ...]


def encode_event(e: dict, me: str, names: dict[str, str], hunger_before: float = 0.0,
                 made_before: set | None = None) -> Impression | None:
    k, d, actor = e["kind"], e["data"], e["actor"]
    name = lambda pid: names.get(pid, pid.capitalize() if isinstance(pid, str) else str(pid))  # noqa: E731
    mine = actor == me

    if k == "read_news" and mine:                       # N2: the board in a settlement
        items = [(f'{i.get("by_name") or "Someone"} wrote: "{i["text"]}"' if i.get("kind") == "notice" else i["text"])
                 for i in d.get("items") or []][-3:]     # B3: notices quoted, with who wrote them
        if items:
            return Impression("news", "On the board: " + " ".join(items), 0.45, 0.2, ("news",))
    if k == "whispered" and d.get("person") == me:      # B5: a dream, an omen, a rumour
        lead = {"dream": "I dreamed", "omen": "I saw an omen", "rumour": "I heard a rumour"}.get(d.get("kind"), "I dreamed")
        return Impression("whispered", f'{lead}: {d["text"]}', 0.8, 0.1, (d.get("kind", "dream"),))
    if k == "gathered" and mine:
        return Impression("gathered", f"I gathered {d['amount']} {d['resource']}.", 0.12, 0.2, (d["resource"],))
    if k == "gather_failed" and mine:
        return Impression("gather_failed", f"Someone took the last {d['resource']} before I could.",
                          0.25, -0.3, (d["resource"],) + tuple(e["involves"]))
    if k == "ate" and mine:
        s = 0.05 + 0.6 * hunger_before ** 2     # only memorable when it really mattered
        txt = f"I ate {d['item']} when I was starving." if hunger_before > 0.7 else f"I ate some {d['item']}."
        if d.get("cooked"):
            txt = txt.replace("I ate", "I cooked and ate")
        return Impression("ate", txt, s, 0.2 + 0.5 * hunger_before, (d["item"], "food"))
    if k in ("crafted", "built") and mine:
        thing = d.get("item") or d.get("type")
        first = made_before is not None and thing not in made_before
        verb = "made" if k == "crafted" else "built"
        txt = f"I {verb} my first {thing}." if first else f"I {verb} a {thing}."
        return Impression(k, txt, 0.85 if first else 0.5, 0.8, (thing,))
    if k == "trade_completed":
        frm, to = d["from"], d["to"]
        if me == to:
            return Impression("trade", f"I traded {_qty(d['want'])} to {name(frm)} for {_qty(d['give'])}.",
                              0.6, 0.6, (frm, "trade"))
        if me == frm:
            return Impression("trade", f"{name(to)} accepted my trade: {_qty(d['give'])} for {_qty(d['want'])}.",
                              0.65, 0.7, (to, "trade"))
    if k == "trade_declined" and d.get("from") == me:
        return Impression("rebuffed", f"{name(d['to'])} turned down my offer of {_qty(d['give'])}.",
                          0.35, -0.4, (d["to"], "trade"))
    if k == "offer_expired" and d.get("from") == me:
        return Impression("ignored", f"{name(d['to'])} ignored my trade offer.", 0.25, -0.3, (d["to"], "trade"))
    if k == "offer_made" and d.get("to") == me:
        return Impression("offered", f"{name(d['from'])} offered me {_qty(d['give'])} for {_qty(d['want'])}.",
                          0.3, 0.1, (d["from"], "trade"))
    if k == "spell_cast" and mine:
        return Impression("cast", f"I worked the {d['spell'].replace('_', ' ')} spell.", 0.6, 0.6, (d["spell"], "magic"))
    if k == "spell_cast":
        return Impression("saw_magic", f"I saw {name(actor)} work the {d['spell'].replace('_', ' ')} spell.", 0.7, 0.3,
                          (actor, d["spell"], "magic"))
    if k == "hunted" and mine:
        return Impression("hunted", f"I brought down a {d['species']}.", 0.7, 0.8, (d["species"], "hunt", "food"))
    if k == "attacked" and d.get("victim") == me:
        return Impression("attacked", f"A {d['species']} attacked me.", 0.95, -1.0, (d["species"], "danger"))
    if k == "attacked":
        return Impression("saw_attack", f"I saw a {d['species']} attack {name(d['victim'])}.", 0.7, -0.7,
                          (d["species"], "danger", d["victim"]))
    if k == "invented" and mine:
        return Impression("invented", f"I invented the {d['recipe'].replace('_', ' ')}!", 1.0, 1.0, (d["recipe"], "invention"))
    if k == "invented" and not mine:
        return Impression("saw_invention", f"{name(actor)} invented the {d['recipe'].replace('_', ' ')}.", 0.6, 0.4,
                          (actor, d["recipe"], "invention"))
    if k == "invention_failed" and mine:
        return Impression("invention_failed", f"I tried combining {_qty(d['materials'])}, but it didn't work.", 0.2, -0.2,
                          ("invention",))
    if k == "sickened" and mine:
        return Impression("sickened", f"I ate {d['item']} and fell sick.", 0.9, -0.9, (d["item"], "food", "danger"))
    if k == "healed" and mine and d.get("by"):
        return Impression("cured", f"Eating {d['by']} made me feel better.", 0.6, 0.6, (d["by"], "food", "medicine"))
    if k == "gave":
        if mine:
            return Impression("gave", f"I gave {name(d['to'])} {_qty(d['items'])}.", 0.45, 0.5, (d["to"], "gift"))
        if d.get("to") == me:
            return Impression("given", f"{name(actor)} gave me {_qty(d['items'])}, asking nothing back.",
                              0.7, 0.8, (actor, "gift"))
    if k == "talked" and d.get("promise"):
        if mine:
            return Impression("promised", f'I promised {name(d["to"])}: "{d["promise"]}".', 0.5, 0.2, (d["to"], "promise"))
        if d.get("to") == me:
            return Impression("promise", f'{name(actor)} promised me: "{d["promise"]}".', 0.6, 0.4, (actor, "promise"))
    if k == "talked" and d.get("request") and d.get("to") == me:
        return Impression("asked", f"{name(actor)} asked me for {_qty(d['request'])}.", 0.4, 0.0, (actor, "request"))
    if k == "talked":
        sh = d.get("shared")
        if mine and sh:
            return Impression("shared", f"I told {name(d['to'])} where to find {sh['resource']}.",
                              0.25, 0.3, (d["to"], sh["resource"]))
        if sh and d.get("to") == me:
            return Impression("told", f"{name(actor)} told me there is {sh['resource']} at {sh['pos']}.",
                              0.45, 0.4, (actor, sh["resource"]))
        if mine:
            if d.get("taught"):
                return Impression("taught", f"I showed {name(d['to'])} how to make a {d['taught']}.",
                                  0.5, 0.5, (d["to"], d["taught"]))
            return Impression("talked", f"I talked with {name(d['to'])}.", 0.2, 0.3, (d["to"],))
        if d.get("to") == me:
            said = f': "{d["message"]}"' if d.get("message") else "."
            return Impression("heard", f"{name(actor)} spoke to me{said}", 0.35, 0.4, (actor,))
    if k == "learned_recipe" and mine:
        return Impression("learned", f"{name(d['from'])} taught me how to make a {d['recipe']}.",
                          0.8, 0.7, (d["from"], d["recipe"]))
    if k == "born" and me in d["parents"]:
        other = [p for p in d["parents"] if p != me][0]
        return Impression("born", f"{name(other)} and I had a child, {d['name']}.", 1.0, 1.0, (other, d["child"], "family"))
    if k == "family_proposed" and d.get("to") == me:
        return Impression("asked", f"{name(actor)} asked me to start a family.", 0.6, 0.5, (actor, "family"))
    if k == "discovered" and mine:
        return Impression("discovered", f"I figured out how to make a {d['recipe']}.", 0.9, 0.9, (d["recipe"],))
    if k == "landmark_seen" and mine:                    # T6: a sight that stays with you
        called = f", {d['name']}," if d.get("name") else ""
        first = " No one had ever seen it before me." if d.get("first") else ""
        return Impression("landmark_seen", f"I saw {d['about']}{called} at {d['pos']}.{first}",
                          0.5 + 0.5 * d.get("wonder", 0.5), 0.8, (d["landmark"],))
    if k == "landmark_visited" and mine:
        what = d.get("name") or d["about"]
        top = " I stood on the summit." if d["kind"] == "peak" else ""
        return Impression("landmark_visited", f"I reached {what}.{top}", 0.6 + 0.4 * d.get("wonder", 0.5), 0.9,
                          (d["landmark"],))
    if k == "told_places" and d.get("to") == me:
        heard = "; ".join(f"{p['name']} ({p['kind']}, at {p['pos']})" for p in d["places"])
        return Impression("told_places", f"{name(actor)} told me of {heard}.", 0.45, 0.4,
                          tuple(p["landmark"] for p in d["places"]) + (actor,))
    if k == "starving" and mine:
        return Impression("starving", "I was starving and getting weaker.", 0.9, -0.9, ("food", "hunger"))
    if k == "hungry" and mine:
        return Impression("hungry", "My belly was completely empty.", 0.5, -0.5, ("food", "hunger"))
    if k == "died" and not mine:
        how = "of hunger" if d.get("cause") == "starvation" else "of old age"
        return Impression("death", f"{name(actor)} died {how}.", 1.0 if how == "of hunger" else 0.8, -1.0,
                          (actor, "death"))
    if k.startswith("god_") and me in e.get("involves", []):
        from civsim.mind.llm.prompt import god_text
        mine = d.get("person") == me
        return Impression("strange", god_text(e, me, names).replace("you ", "I ").replace("You ", "I ")
                          .replace("you", "me"), 0.9 if mine else 0.7, 0.4 if k in ("god_food", "god_bless") else -0.2,
                          ("strange", k[4:]))
    if k in ("ignited", "burned"):
        what = f"{d.get('material') or ''} {d['type']}".strip()
        own = d.get("owner")
        whose = "My" if own == me else (f"{name(own)}'s" if own else "The")
        if k == "ignited":
            return Impression("fire", f"{whose} {what} caught fire from the {d['from']}.",
                              0.75 if own == me else 0.45, -0.6 if own == me else -0.3,
                              ("fire", d.get("material") or "", d["type"]))
        return Impression("fire", f"{whose} {what} burned to the ground.",
                          0.95 if own == me else 0.6, -0.9 if own == me else -0.4,
                          ("fire", d.get("material") or "", d["type"]))
    if k == "cold" and mine:
        return Impression("cold", "I was freezing out in the winter night with nowhere warm to go.", 0.8, -0.8,
                          ("cold", "shelter", "winter"))
    if k == "soaked" and mine:
        return Impression("wet", "I got soaked in the rain.", 0.3, -0.3, ("rain", "shelter"))
    if k == "smoky" and mine:
        return Impression("smoke", "The room filled with smoke from the hearth; there was no way out for it.",
                          0.7, -0.6, ("smoke", "hearth", "door"))
    if k == "collapsed" and (me in d.get("owners", []) or me in e.get("involves", [])):
        own = me in d.get("owners", [])
        return Impression("collapse", f"{'My building' if own else 'A building'} at {d['pos'][0]},{d['pos'][1]} collapsed: "
                          f"{', '.join(d['pieces'])} fell.", 0.85 if own else 0.5, -0.7 if own else -0.2,
                          ("collapse", *sorted({p.split()[0] for p in d["pieces"]})))
    if k == "placed" and mine:
        return Impression("making", f"I placed a {d['material']} {d['shape']} ({d['slot'].replace('_', ' ')}) at "
                          f"{d['pos'][0]},{d['pos'][1]}.", 0.35, 0.4, (d["material"], d["shape"]))
    if k == "shaped" and mine:
        return Impression("making", f"I made a {d['material']} {d['shape']}.", 0.2, 0.3, (d["material"], d["shape"]))
    if k == "extinguished" and mine:
        return Impression("fire", f"I put out the fire in the {d['type']}.", 0.6, 0.6, ("fire", d["type"]))
    if k == "douse_failed" and mine:
        return Impression("fire", f"I tried to put out the burning {d['type']} but the flames kept going.",
                          0.35, -0.3, ("fire", d["type"]))
    if k == "action_rejected" and mine:
        a = d["action"]["type"]
        return Impression("failed", f"I tried to {a.replace('_', ' ')} but {d['error']}.", 0.15, -0.2, (a,))
    return None


# ------------------------------------------------------------------ interests

ACTIVITY_DRIVE = {"trading": "social", "talking": "social", "crafting": "ambition",
                  "building": "ambition", "exploring": "curiosity", "fishing": None, "foraging": None}
# Common, everyday outcomes move interests slowly; rarer accomplishments move them more.
POSITIVE_STEP = {"exploring": 0.025, "foraging": 0.015, "fishing": 0.04, "talking": 0.05,
                 "trading": 0.12, "crafting": 0.1, "building": 0.12}
NEGATIVE_STEP, DECAY = 0.05, 0.995
INTEREST_STRENGTH = 0.6


def activity_of(e: dict, me: str) -> tuple[str, int] | None:
    """(activity, +1/-1) for an event that says something about how an activity went for me."""
    k, d = e["kind"], e["data"]
    if k == "gathered" and e["actor"] == me:
        return ("fishing" if d["resource"] == "fish" else "foraging" if d["resource"] == "berries" else "crafting"), 1
    if k == "gather_failed" and e["actor"] == me:
        return "foraging", -1
    if k == "crafted" and e["actor"] == me:
        return "crafting", 1
    if k in ("built", "placed") and e["actor"] == me:
        return "building", 1
    if k == "trade_completed" and me in (d.get("from"), d.get("to")):
        return "trading", 1
    if k in ("trade_declined", "offer_expired") and d.get("from") == me:
        return "trading", -1
    if k == "talked" and me in (e["actor"], d.get("to")):
        return "talking", 1
    if k == "learned_recipe" and e["actor"] == me:
        return "talking", 1
    if k == "discovered" and e["actor"] == me:
        return "crafting", 1
    return None


@dataclass
class Interests:
    affinity: dict[str, float] = field(default_factory=dict)

    def update(self, events: list[dict], me: str, new_tiles: int = 0) -> None:
        for a in list(self.affinity):
            self.affinity[a] *= DECAY
        outcomes = [r for r in (activity_of(e, me) for e in events) if r]
        if new_tiles:
            outcomes.append(("exploring", 1))
        for activity, sign in outcomes:
            v = self.affinity.get(activity, 0.0)
            v += POSITIVE_STEP.get(activity, 0.05) * (1 - v) if sign > 0 else -NEGATIVE_STEP * (1 + v)
            self.affinity[activity] = max(-1.0, min(1.0, v))

    def drive_multipliers(self) -> dict[str, float]:
        out: dict[str, float] = {}
        for activity, v in self.affinity.items():
            d = ACTIVITY_DRIVE[activity]
            if d is None:
                continue
            out[d] = max(out.get(d, 1.0), 1 + INTEREST_STRENGTH * v) if v > 0 else min(out.get(d, 1.0), 1 + INTEREST_STRENGTH * v)
        return out

    def describe(self) -> tuple[list[str], list[str]]:
        likes = [a for a, v in sorted(self.affinity.items(), key=lambda kv: -kv[1]) if v >= 0.3]
        dislikes = [a for a, v in sorted(self.affinity.items(), key=lambda kv: kv[1]) if v <= -0.3]
        return likes, dislikes

    def to_dict(self) -> dict:
        return {a: round(v, 2) for a, v in sorted(self.affinity.items()) if abs(v) >= 0.05}


# ------------------------------------------------------------------ habituation

BOREDOM_WINDOW = 8
BOREDOM_CURIOSITY = 0.06


def action_signature(action) -> str:
    p = {k: v for k, v in (action.params or {}).items() if k not in ("message",)}
    return action.type + ":" + ",".join(f"{k}={p[k]}" for k in sorted(p))


@dataclass
class Habituation:
    history: deque = field(default_factory=lambda: deque(maxlen=BOREDOM_WINDOW))
    boredom: float = 0.0
    top: str | None = None

    def record(self, action, good_outcome: bool) -> None:
        self.history.append((action_signature(action), good_outcome))
        sigs = Counter(s for s, _ in self.history)
        self.top, n = sigs.most_common(1)[0]
        rewarded = sum(1 for s, g in self.history if s == self.top and g)
        # Repeating the same thing is boring; repeating it with nothing good coming of it more so.
        self.boredom = max(0.0, (n - 2) / (BOREDOM_WINDOW - 2)) * (1.0 - 0.5 * rewarded / n)

    def novelty(self, similar_recent: int) -> float:
        return 1.0 / (1.0 + 0.4 * similar_recent) * (1.0 - 0.5 * self.boredom)
