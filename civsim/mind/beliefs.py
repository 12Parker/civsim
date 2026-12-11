"""Beliefs held honestly, values that shift, and a creed (P3 of docs/mind-plan.md).

- Beliefs: each has how sure they are (0..1), where it came from (lived it, told by someone, worked it out),
  when it formed, and a history of how it changed. The nightly reflection proposes a few changes (new,
  stronger, weaker, revised, dropped) rather than rewriting the list, and a strongly held belief only falls
  after it has been weakened: one bad night can't overturn it.
- Values: what this person holds important, as weights. Seeded from their personality, they shift with what
  happens to them (a gift raises generosity; a broken promise, fairness; starving, survival) and with what
  the reflection decides. Per Cameron's decision they move quickly for now, while we test.
- Creed: every few days, their outlook in two or three sentences of their own, kept with its history.

Value changes from events are deterministic and model-free; nothing here touches the world.
"""
from __future__ import annotations

VALUES = ("survival", "kin", "fairness", "generosity", "knowledge", "freedom", "tradition", "comfort")
VALUE_WORDS = {"survival": "staying alive", "kin": "family and friends", "fairness": "fairness",
               "generosity": "giving", "knowledge": "learning", "freedom": "doing as they please",
               "tradition": "the old ways", "comfort": "comfort and ease"}
# trait keyword -> value -> change from 0.5 (matched as substrings, as drives.py does)
TRAIT_VALUES = {
    "cautious": {"survival": 0.2, "freedom": -0.1}, "hoards food": {"survival": 0.2, "generosity": -0.15},
    "social": {"kin": 0.15, "generosity": 0.1}, "family": {"kin": 0.25}, "curious": {"knowledge": 0.2, "freedom": 0.1},
    "making things": {"knowledge": 0.15, "comfort": 0.05}, "ambitious": {"comfort": 0.1, "knowledge": 0.1},
    "bargain": {"fairness": 0.15}, "shy": {"freedom": 0.1, "kin": -0.05}, "lazy": {"comfort": 0.2, "survival": -0.05},
    "impatient": {"freedom": 0.15, "tradition": -0.1},
    # R2: the peoples (realms worlds); a founder's trait "one of the river folk" leans their values
    "forest folk": {"tradition": 0.15, "kin": 0.1}, "hill folk": {"survival": 0.1, "fairness": 0.15},
    "river folk": {"generosity": 0.15, "fairness": 0.1}, "mountain delvers": {"knowledge": 0.2, "tradition": 0.1},
    "coast folk": {"freedom": 0.15, "generosity": 0.1}, "steppe riders": {"freedom": 0.2, "kin": 0.1},
}
EVENT_STEP = 0.04          # fast, for testing (Cameron, 14 Nov 2026)
REFLECTION_STEP = 0.12
LOW, HIGH = 0.05, 0.95

MAX_BELIEFS = 12
MAX_CHANGES = 4            # belief changes a night
CREED_EVERY = 3            # days between creeds
KEEP_CREEDS = 10
CHANGES = ("new", "stronger", "weaker", "revise", "drop")


def _clamp(v: float) -> float:
    return max(LOW, min(HIGH, v))


# ---------------------------------------------------------------- values

def seed_values(traits: list[str]) -> dict[str, float]:
    v = {k: 0.5 for k in VALUES}
    for trait in traits:
        t = trait.lower()
        for key, mods in TRAIT_VALUES.items():
            if key in t:
                for k, d in mods.items():
                    v[k] = _clamp(v[k] + d)
    return {k: round(x, 3) for k, x in v.items()}


def value_nudges(e: dict, me: str) -> dict[str, float]:
    """How one event moves my values (+1 = a step up)."""
    k, d, actor = e["kind"], e["data"], e["actor"]
    if k == "gave" and d.get("to") == me:
        return {"generosity": 1, "kin": 0.5}
    if k == "gave" and actor == me:
        return {"generosity": 0.5}
    if k == "learned_recipe" and actor == me:
        return {"knowledge": 1}
    if k == "talked" and actor == me and d.get("taught"):
        return {"knowledge": 0.5, "generosity": 0.5}
    if k in ("starving",) and actor == me:
        return {"survival": 1, "comfort": -0.5}
    if k == "attacked" and d.get("victim") == me:
        return {"survival": 1}
    if k == "died" and actor != me:
        return {"kin": 1, "survival": 0.5}
    if k == "trade_completed" and me in (d.get("from"), d.get("to")):
        return {"fairness": 0.5}
    if k == "trade_declined" and d.get("from") == me:
        return {"fairness": 0.5}
    if k == "invented" and actor == me:
        return {"knowledge": 1, "freedom": 0.5, "tradition": -0.5}
    if k == "festival" and me in (d.get("attendees") or ()):
        return {"tradition": 1, "kin": 0.5}
    if k == "cold" and actor == me:
        return {"comfort": 0.5, "survival": 0.5}
    return {}


def nudge_values(mind, e: dict) -> None:
    for k, sign in value_nudges(e, mind.person_id).items():
        mind.values[k] = round(_clamp(mind.values[k] + EVENT_STEP * sign), 3)


def shift_value(mind, value: str, direction: str, because: str, day: int) -> bool:
    if value not in VALUES or direction not in ("up", "down"):
        return False
    if not mind.values:                                # a mind from an older checkpoint that hasn't perceived yet
        mind.values = seed_values(mind.traits)
    old = mind.values[value]
    mind.values[value] = round(_clamp(old + (REFLECTION_STEP if direction == "up" else -REFLECTION_STEP)), 3)
    mind.value_shifts.append({"day": day, "value": value, "from": old, "to": mind.values[value], "because": because[:160]})
    del mind.value_shifts[:-20]
    return True


def describe_values(mind) -> str:
    ranked = sorted(mind.values.items(), key=lambda kv: (-kv[1], kv[0]))
    top = [VALUE_WORDS[k] for k, v in ranked[:3] if v >= 0.55]
    low = [VALUE_WORDS[k] for k, v in ranked[-2:] if v <= 0.4]
    out = ""
    if top:
        out = "What matters most to them: " + ", ".join(top) + "."
    if low:
        out += (" " if out else "") + "What matters least: " + ", ".join(low) + "."
    return out


# ---------------------------------------------------------------- beliefs

def sure_word(c: float) -> str:
    return "firmly" if c >= 0.75 else "fairly sure" if c >= 0.5 else "unsure"


def _find(mind, ref) -> dict | None:
    if isinstance(ref, int) and not isinstance(ref, bool):
        return next((b for b in mind.belief_book if b["id"] == ref), None)
    if isinstance(ref, str) and ref.strip():
        t = ref.strip().lower().rstrip(".")
        if t.isdigit():
            return _find(mind, int(t))
        return next((b for b in mind.belief_book if b["text"].lower().rstrip(".") == t), None) or \
            next((b for b in mind.belief_book if t in b["text"].lower() or b["text"].lower().rstrip(".") in t), None)
    return None


def _origin(src: str, names: dict) -> str:
    s = (src or "").strip().lower()
    if not s or s in ("lived", "experience", "i lived it", "saw it", "myself"):
        return "lived"
    if s in ("thought", "thinking", "worked it out", "reasoned"):
        return "thought"
    if s in ("board", "notice", "the board", "news"):           # B3/B6: read on a board
        return "read on the board"
    if s in ("dream", "omen", "rumour", "rumor"):               # B5: what came in the night
        return "a " + ("rumour" if s == "rumor" else s)
    for pid, n in names.items():
        if s in (pid.lower(), n.lower()):
            return f"told by {n}"
    return "lived"


def add_belief(mind, text: str, origin: str, day: int, confidence: float | None = None) -> dict | None:
    text = text.strip()[:160]
    if not text or _find(mind, text) is not None:
        return None
    mind._next_belief = getattr(mind, "_next_belief", 0) + 1
    c = confidence if confidence is not None else 0.6 if origin == "lived" else 0.45
    b = {"id": mind._next_belief, "text": text, "confidence": round(c, 2), "origin": origin, "since_day": day,
         "changed_day": day, "history": []}
    mind.belief_book.append(b)
    if len(mind.belief_book) > MAX_BELIEFS:                 # the least sure goes
        mind.belief_book.remove(min(mind.belief_book, key=lambda x: (x["confidence"], x["changed_day"])))
    return b


def apply_belief_changes(mind, changes: list[dict], day: int) -> list[str]:
    """Install a night's belief changes; returns what changed, in words, for the record."""
    done = []
    for ch in changes[:MAX_CHANGES]:
        kind, because = ch.get("change"), (ch.get("because") or "")[:160]
        origin = _origin(ch.get("from", ""), mind.names)
        if kind == "new":
            b = add_belief(mind, ch.get("belief", ""), origin, day)
            if b:
                done.append(f"came to believe: {b['text']}")
            continue
        b = _find(mind, ch.get("id")) or _find(mind, ch.get("belief"))
        if b is None:
            if kind in ("revise", "stronger") and (ch.get("to") or ch.get("belief")):
                nb = add_belief(mind, ch.get("to") or ch.get("belief"), origin, day)   # a belief they never had: new
                if nb:
                    done.append(f"came to believe: {nb['text']}")
            continue
        old = dict(b)
        if kind == "stronger":
            b["confidence"] = round(min(0.98, b["confidence"] + 0.15), 2)
        elif kind == "weaker":
            b["confidence"] = round(max(0.05, b["confidence"] - 0.2), 2)
        elif kind == "revise" and (ch.get("to") or "").strip():
            b["text"] = ch["to"].strip()[:160]
            b["confidence"] = round(max(0.4, b["confidence"] - 0.1), 2)
        elif kind == "drop":
            if b["confidence"] >= 0.6:                      # strongly held: it weakens first
                b["confidence"] = round(b["confidence"] - 0.25, 2)
                kind = "weaker"
            else:
                mind.belief_book.remove(b)
                mind.dropped_beliefs.append({"day": day, "text": b["text"], "because": because})
                del mind.dropped_beliefs[:-12]
                done.append(f"stopped believing: {b['text']}")
                continue
        else:
            continue
        b["changed_day"] = day
        b["history"].append({"day": day, "change": kind, "text": old["text"], "confidence": old["confidence"],
                             "because": because})
        del b["history"][:-6]
        done.append(f"{kind}: {b['text']}")
    sync(mind)
    return done


def seed_from_list(mind, texts: list[str], day: int) -> None:
    """Older journals (and small models) return a plain list: take it as the starting book."""
    for t in texts:
        add_belief(mind, t, "lived", day, 0.5)
    sync(mind)


def sync(mind) -> None:
    """The plain list other code and the old viewer read: the beliefs, surest first."""
    mind.beliefs = [b["text"] for b in sorted(mind.belief_book, key=lambda x: (-x["confidence"], x["id"]))][:8]


def describe_beliefs(mind) -> list[str]:
    return [f'[{b["id"]}] ({sure_word(b["confidence"])}) {b["text"].rstrip(".")}.'
            + ("" if b["origin"] == "lived" else f' ({b["origin"]})')
            for b in sorted(mind.belief_book, key=lambda x: (-x["confidence"], x["id"]))]


# ---------------------------------------------------------------- creed

def creed_due(mind, day: int) -> bool:
    last = mind.creeds[-1]["day"] if mind.creeds else None
    return last is None or day - last >= CREED_EVERY


def set_creed(mind, text: str, day: int) -> bool:
    text = (text or "").strip()[:400]
    if not text:
        return False
    mind.creed = text
    mind.creeds.append({"day": day, "text": text})
    del mind.creeds[:-KEEP_CREEDS]
    return True
