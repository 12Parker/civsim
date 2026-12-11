"""Emotions about something (P1 of docs/mind-plan.md).

A feeling here has an object and a cause: gratitude toward Denel because he gave me two fish; fear of
wolves after one attacked me; pride in the hut I built. Events are appraised against what this person
needs and how they stand with the people involved; some feelings come from ongoing situations instead
(nobody around for days, an empty belly and nothing to eat, a wolf close by, winter with no shelter).
Each emotion fades at its own pace, so grief outlasts joy. Mood is the running sum of what is felt.

Deterministic and model-free: rule bots get emotions too, and nothing here touches the world.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

# kind -> (valence, half-life in turns). Valence is how the feeling colours mood.
EMOTIONS: dict[str, tuple[float, float]] = {
    "joy": (1.0, 12), "pride": (0.9, 40), "gratitude": (0.8, 60), "relief": (0.6, 8), "awe": (0.5, 30),
    "affection": (0.7, 80), "hope": (0.6, 30),
    "fear": (-0.9, 10), "worry": (-0.6, 15), "anger": (-0.8, 25), "frustration": (-0.5, 10),
    "sadness": (-0.7, 30), "grief": (-1.0, 150), "shame": (-0.7, 40), "loneliness": (-0.6, 30),
    "disgust": (-0.5, 20), "misery": (-0.6, 8),
}
WORDS = {"joy": "glad", "pride": "proud", "gratitude": "grateful", "relief": "relieved", "awe": "in awe",
         "affection": "fond", "hope": "hopeful", "fear": "afraid", "worry": "worried", "anger": "angry",
         "frustration": "frustrated", "sadness": "sad", "grief": "grieving", "shame": "ashamed",
         "loneliness": "lonely", "disgust": "disgusted", "misery": "miserable"}
MAX_ACTIVE = 10
FLOOR = 0.05                 # weaker than this and it's gone

# Personality sharpens or dulls some feelings (trait keyword -> emotion -> multiplier), as drives.py does
TRAIT_FEELINGS: dict[str, dict[str, float]] = {
    "cautious": {"fear": 1.5, "worry": 1.4},
    "hoards food": {"worry": 1.4},
    "social": {"loneliness": 1.6, "gratitude": 1.2, "affection": 1.3},
    "shy": {"loneliness": 0.6, "shame": 1.3},
    "family": {"grief": 1.3, "affection": 1.3},
    "curious": {"awe": 1.5, "frustration": 0.8},
    "ambitious": {"pride": 1.3, "frustration": 1.3},
    "making things": {"pride": 1.4},
    "impatient": {"frustration": 1.5, "anger": 1.2},
    "bargain": {"frustration": 1.2, "joy": 1.1},
    "lazy": {"misery": 1.2, "pride": 0.8},
}


def feeling_multipliers(traits: list[str]) -> dict[str, float]:
    mult = {k: 1.0 for k in EMOTIONS}
    for trait in traits:
        t = trait.lower()
        for key, mods in TRAIT_FEELINGS.items():
            if key in t:
                for k, m in mods.items():
                    mult[k] *= m
    return mult


@dataclass
class Emotion:
    kind: str
    about: str | None            # a person id, a species, an item or a thing; None for a general feeling
    cause: str                   # why, in the person's words
    intensity: float             # 0..1
    turn: int                    # when it was last stirred

    @property
    def valence(self) -> float:
        return EMOTIONS[self.kind][0]

    def to_dict(self, names: dict | None = None) -> dict:
        about = (names or {}).get(self.about, self.about)
        return {"kind": self.kind, "about": about, "cause": self.cause, "intensity": round(self.intensity, 2),
                "turn": self.turn}


@dataclass
class Feelings:
    active: list[Emotion] = field(default_factory=list)
    mult: dict = field(default_factory=dict)
    alone_for: int = 0           # turns since anyone was in sight
    felt: dict = field(default_factory=dict)   # kind -> count, over a life: what this person has felt most

    def feel(self, kind: str, about, cause: str, intensity: float, now: int) -> Emotion | None:
        intensity = max(0.0, min(1.0, intensity * self.mult.get(kind, 1.0)))
        if intensity < FLOOR:
            return None
        for e in self.active:
            if e.kind == kind and e.about == about:
                # stirred again: stronger, never past 1; the newer cause is the one they'd give
                e.intensity = 1 - (1 - e.intensity) * (1 - intensity)
                e.cause, e.turn = cause, now
                return e
        e = Emotion(kind, about, cause, intensity, now)
        self.active.append(e)
        self.felt[kind] = self.felt.get(kind, 0) + 1
        if len(self.active) > MAX_ACTIVE:
            self.active.remove(min(self.active, key=lambda x: x.intensity))
        return e

    def fade(self) -> None:
        for e in self.active:
            e.intensity *= 0.5 ** (1 / EMOTIONS[e.kind][1])
        self.active = [e for e in self.active if e.intensity >= FLOOR]

    def net(self) -> float:
        """How the feelings sum up, -1 .. 1."""
        return math.tanh(sum(e.valence * e.intensity for e in self.active))

    def strongest(self, k: int = 4) -> list[Emotion]:
        return sorted(self.active, key=lambda e: (-e.intensity, e.kind))[:k]

    def describe(self, names: dict, k: int = 4) -> str:
        """'grateful to Denel (he gave me 2 fish), afraid of wolves (one attacked me)'"""
        bits = []
        for e in self.strongest(k):
            how = "deeply " if e.intensity >= 0.7 else "a little " if e.intensity < 0.3 else ""
            about = str(names.get(e.about, e.about)).replace("_", " ") if e.about else None
            word = WORDS[e.kind]
            prep = {"gratitude": "to", "anger": "with", "frustration": "with", "affection": "toward",
                    "fear": "of", "awe": "of", "pride": "of", "worry": "about", "grief": "for",
                    "disgust": "at", "shame": "about"}.get(e.kind, "about")
            bits.append(f"{how}{word}" + (f" {prep} {about}" if about else "") + f" ({e.cause})")
        return ", ".join(bits)

    def to_list(self, names: dict | None = None) -> list[dict]:
        return [e.to_dict(names) for e in self.strongest(MAX_ACTIVE)]


# ---------------------------------------------------------------- appraisal

def _qty(d: dict) -> str:
    return ", ".join(f"{v} {k}" for k, v in sorted(d.items())) or "nothing"


NEWS_INSPIRING = {"monument_finished", "designed", "discovered", "summit", "landfall", "hoard_found", "dungeon_cleared",
                  "settlement_grew", "site_founded"}
NEWS_EXPLORING = {"summit", "landfall", "hoard_found", "dungeon_cleared", "named_place", "stronghold_abandoned",
                  "settlement_founded"}
NEWS_MAKING = {"monument_finished", "site_founded", "designed", "discovered", "settlement_grew"}


def appraise(e: dict, me: str, names: dict, trust: dict, hunger: float, made_before: set) -> list[tuple]:
    """Feelings an event stirs in me: [(kind, about, cause, intensity)]. `trust` maps person -> 0..1."""
    k, d, actor = e["kind"], e["data"], e["actor"]
    name = lambda pid: names.get(pid, pid)          # noqa: E731
    mine = actor == me
    close = lambda pid: 0.4 + 0.8 * max(0.0, trust.get(pid, 0.5) - 0.3)   # noqa: E731  how much they matter to me
    out = []
    if k == "gave" and d.get("to") == me:
        out.append(("gratitude", actor, f"{name(actor)} gave me {_qty(d['items'])} for nothing", 0.7))
        out.append(("affection", actor, f"{name(actor)} looks out for me", 0.3))
    elif k == "learned_recipe" and mine:
        out.append(("gratitude", d["from"], f"{name(d['from'])} taught me to make a {d['recipe']}", 0.6))
        out.append(("joy", None, f"I can make a {d['recipe']} now", 0.4))
    elif k == "art_seen" and mine:                       # K3: moved by a work of art
        out.append(("awe", d["by"], f"{name(d['by'])}'s {d['kind']} \"{d['title']}\"", 0.35))
        out.append(("affection", d["by"], f"{name(d['by'])} made something beautiful", 0.15))
    elif k == "art_seen" and d.get("by") == me and not mine:
        out.append(("pride", actor, f"{name(actor)} was moved by my {d['kind']}", 0.3))
    elif k == "art_made" and mine:
        out.append(("joy", None, f"I made \"{d['title']}\"", 0.35))
    elif k == "monument_finished" and (mine or me in e.get("involves", ())):     # K4
        out.append(("pride", None, f"we finished the {d['blueprint'].replace('_', ' ')}", 0.7))
        out.append(("joy", None, f"the {d['blueprint'].replace('_', ' ')} stands", 0.5))
    elif k == "wrote" and mine:                           # writing
        out.append(("pride", None, f'I wrote "{d["title"]}"', 0.45))
    elif k == "read" and mine and d.get("first"):
        out.append(("joy", d["by"], f'I read "{d["title"]}"', 0.3))
        if d.get("learned"):
            out.append(("gratitude", d["by"], f"{name(d['by'])}'s book taught me to make a {d['learned']}", 0.5))
    elif k == "read" and d.get("by") == me and not mine:
        out.append(("pride", actor, f'{name(actor)} read my "{d["title"]}"', 0.3))
    elif k == "read_news" and mine:                       # N3: what the board says moves me a little
        items = d.get("items") or []
        grand = [i for i in items if i.get("kind") in NEWS_INSPIRING]
        if grand:
            out.append(("hope", None, f"the news: {grand[-1]['text']}", 0.35))
        lost = [i for i in items if i.get("kind") == "died"]
        if lost:
            out.append(("sadness", None, f"the news: {lost[-1]['text']}", 0.3))
    elif k == "summit" and mine:                          # climbing
        out.append(("awe", None, f"the world from {d['metres']} m up", 0.8))
        out.append(("pride", None, "I stood on the summit" + (", the first of anyone" if d.get("first") else ""),
                    0.7 if d.get("first") else 0.45))
    elif k == "hoard_found" and mine:                     # R3: what a barrow-king carried
        out.append(("awe", None, f"I found {d['name']} in the barrow: it holds {d['power']}", 0.8))
        out.append(("worry", None, f"{d['name']} belonged to the dead", 0.3))
    elif k == "wild_magic_felt" and mine:                # A6: an old place, awake
        out.append(("awe", None, f"the {d['kind']} is awake: the air hums", 0.6))
        out.append(("fear", None, f"something stirs at the {d['kind']}", 0.35))
    elif k == "attuned" and mine and d.get("first"):     # A1-A5: magic
        out.append(("awe", None, f"the {d['lode']} answers me: I have its talent ({d['power']})", 0.7))
        out.append(("joy", None, f"I can work {d['power']}", 0.4))
    elif k == "mastery" and mine:
        out.append(("pride", None, f"my {d['power']} grows stronger (level {d['level']})", 0.5))
    elif k == "ritual_done" and (mine or me in e.get("involves", ())):
        out.append(("awe", None, f"we worked a {d['kind']} together at a place of power", 0.75))
        out.append(("affection", None, "the others who stood with me in the ritual", 0.3))
    elif k == "enchanted" and mine:
        out.append(("pride", None, f"I bound {d['lode']} into {d['name']}", 0.8))
        out.append(("awe", None, f"{d['name']} holds {d['power']}", 0.5))
    elif k == "heirloom_grip" and mine:
        out.append(("worry", None, f"I can't bear to be parted from {d['name']}", 0.3 + 0.2 * d["strength"]))
    elif k == "burned_out" and mine:
        out.append(("frustration", None, f"my {d['lode']} ran out; the {d['power']} is gone", 0.3))
    elif k == "designed" and mine:                      # K1-K2: making something new
        out.append(("pride", None, f"I made {d['name']}", 0.25 + 0.1 * len(d["traits"])))
        if d.get("trimmed"):
            out.append(("frustration", None, f"{d['name']} can't do all I hoped", 0.15))
    elif k == "made" and d.get("inventor") == me and not mine:
        out.append(("pride", actor, f"{name(actor)} made one of my {d['name']}", 0.4))
    elif k == "improved" and d.get("by_before") == me and not mine:
        out.append(("pride", actor, f"{name(actor)} built on my design ({d['name']})", 0.3))
    elif k == "tinker_failed" and mine:
        out.append(("frustration", None, f"my tinkering came to nothing: {d['hint']}", 0.2))
    elif k == "landmark_visited" and mine:
        out.append(("joy", None, f"I reached {d.get('name') or d['about']}", 0.3 + 0.4 * d.get("wonder", 0.5)))
        out.append(("pride", None, f"I made it to {d.get('name') or d['about']}", 0.3))
    elif k == "landmark_seen" and mine:                  # T6: awe, as big as the sight
        out.append(("awe", None, f"I saw {d.get('name') or d['about']}", 0.3 + 0.6 * d.get("wonder", 0.5)))
    elif k == "talked" and mine and d.get("taught"):
        out.append(("pride", d["to"], f"I taught {name(d['to'])} to make a {d['taught']}", 0.4))
    elif k == "talked" and d.get("to") == me and not mine:
        out.append(("affection", actor, f"{name(actor)} came to talk to me", 0.15))
    elif k == "trade_completed" and me in (d["from"], d["to"]):
        other = d["to"] if d["from"] == me else d["from"]
        out.append(("joy", other, f"the trade with {name(other)} went through", 0.35))
    elif k == "trade_declined" and d.get("from") == me:
        out.append(("frustration", d["to"], f"{name(d['to'])} turned down my offer", 0.4))
    elif k == "offer_expired" and d.get("from") == me:
        out.append(("frustration", d["to"], f"{name(d['to'])} ignored my offer", 0.3))
    elif k in ("crafted", "built") and mine:
        thing = d.get("item") or d.get("type")
        first = thing not in made_before
        out.append(("pride", thing, f"I {'made' if k == 'crafted' else 'built'} {'my first' if first else 'a'} {thing.replace('_', ' ')}",
                    0.75 if first else 0.3))
    elif k == "invented" and mine:
        out.append(("pride", d["recipe"], f"I invented the {d['recipe'].replace('_', ' ')}", 1.0))
        out.append(("joy", None, "my idea worked", 0.7))
    elif k == "invention_failed" and mine:
        out.append(("frustration", "inventing", "my idea came to nothing", 0.25))
    elif k == "invented":
        out.append(("awe", actor, f"{name(actor)} invented the {d['recipe'].replace('_', ' ')}", 0.4))
    elif k == "hunted" and mine:
        out.append(("pride", None, f"I brought down a {d['species']}", 0.6))
    elif k == "attacked" and d.get("victim") == me:
        out.append(("fear", d["species"], f"a {d['species']} attacked me", 0.95))
    elif k == "attacked":
        out.append(("fear", d["species"], f"I saw a {d['species']} attack {name(d['victim'])}", 0.5))
        out.append(("worry", d["victim"], f"{name(d['victim'])} was hurt", 0.4 * close(d["victim"])))
    elif k == "died" and not mine:
        how = "starved" if d.get("cause") == "starvation" else "died"
        out.append(("grief", actor, f"{name(actor)} {how}", min(1.0, 0.5 * close(actor) + 0.3)))
    elif k == "sickened" and mine:
        out.append(("disgust", d["item"], f"{d['item']} made me sick", 0.8))
    elif k == "healed" and mine and d.get("by"):
        out.append(("relief", None, f"eating {d['by']} made me better", 0.6))
    elif k == "ate" and mine and hunger > 0.6:
        out.append(("relief", None, "I finally ate", 0.3 + 0.5 * hunger))
    elif k == "starving" and mine:
        out.append(("fear", "hunger", "I'm starving", 0.8))
    elif k == "cold" and mine:
        out.append(("misery", "cold", "I was freezing with nowhere warm to go", 0.7))
    elif k == "soaked" and mine:
        out.append(("misery", "rain", "I got soaked", 0.25))
    elif k in ("ignited", "burned") and d.get("owner") == me:
        what = d.get("type", "home")
        out.append(("sadness" if k == "burned" else "fear", what,
                    f"my {what} {'burned down' if k == 'burned' else 'caught fire'}", 0.9 if k == "burned" else 0.7))
    elif k == "collapsed" and me in d.get("owners", []):
        out.append(("sadness", "building", "my building fell down", 0.7))
    elif k == "gather_failed" and mine:
        others = [p for p in e.get("involves", []) if p != me]
        out.append(("frustration", others[0] if others else d["resource"],
                     f"{name(others[0]) + ' took' if others else 'someone took'} the last {d['resource']}", 0.3))
    elif k == "spell_cast" and not mine:
        out.append(("awe", actor, f"I saw {name(actor)} work magic", 0.6))
    elif k.startswith("god_") and me in e.get("involves", []):
        out.append(("awe", "the unseen", "something beyond us touched my life", 0.8))
    return out


def judged_promise(kept: bool, by: str, text: str, names: dict) -> tuple:
    who = names.get(by, by)
    if kept:
        return ("gratitude", by, f'{who} kept their promise: "{text}"', 0.5)
    return ("anger", by, f'{who} broke their promise: "{text}"', 0.6)


def situation(obs: dict, feelings: Feelings, hunger: float, now: int) -> list[tuple]:
    """Feelings from how things stand rather than from one event."""
    me, out = obs["self"], []
    if obs["people_nearby"]:
        feelings.alone_for = 0
    else:
        feelings.alone_for += 1
        if feelings.alone_for >= 15:
            days = feelings.alone_for // obs.get("world", {}).get("day_length", 10)
            out.append(("loneliness", None, f"I haven't seen anyone for {days} day{'s' if days != 1 else ''}"
                        if days else "I haven't seen anyone all day", min(0.6, 0.02 * feelings.alone_for)))
    food = set(obs["catalog"].get("food", {}))
    if hunger > 0.6 and not any(me["inventory"].get(f) for f in food):
        out.append(("worry", "food", "I'm hungry and have nothing to eat", 0.15 + 0.3 * hunger))
    danger = [a for a in obs.get("animals_nearby", []) if a.get("danger")]
    if danger:
        a = min(danger, key=lambda x: x["distance"])
        out.append(("fear", a["species"], f"a {a['species']} is {a['distance']} steps away",
                    0.6 if a["distance"] <= 1 else 0.3))
    season = obs.get("world", {}).get("season")
    if season in ("autumn", "winter") and "shelter" in me and not me["shelter"] and obs["turn"] % 5 == 0:   # climate worlds
        out.append(("worry", "winter", f"it's {season} and I have no warm shelter", 0.15))
    return out
