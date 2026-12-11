"""C1: conversations, each person speaking from their own mind.

A conversation isn't a world object: each person keeps their own thread of what they said and heard (from
`talked` events), so a reply is written from one mind only, which knows what it knows. A line is a `talk`
action with a tone ("joking", "arguing", ...), maybe a recipe taught, a place shared, a request, a promise or
a belief put to the other, and `end` when it closes the conversation. The world validates all of it.

Each line is one model call from the speaker's mind (see build_prompt): their personality, feelings, values,
beliefs, creed and projects, how they feel about the other person, the gist of their past conversations
with them, and the thread so far. Townsfolk speak through the small model, protagonists through the main one.

What follows from a conversation (mind side): jokes and comfort warm the listener (affection, trust), arguments
sting (anger, trust down), a belief put to them is remembered for their next nightly reflection, which decides
whether it changes their mind. The gist of each finished conversation is kept, so the next one moves on.
"""
from __future__ import annotations

TONES = ("friendly", "joking", "teasing", "arguing", "comforting", "teaching", "serious", "apologizing", "sad")
MAX_LINES = 10            # a conversation ends by itself after this many lines
QUIET_TURNS = 3           # ...or when nobody has spoken for this many turns
KEEP_PAST = 3             # gists of past conversations kept per person
KEEP_HEARD = 6            # beliefs others put to me, waiting for my reflection
TALK_RANGE = 1

# tone heard -> (emotion, intensity, how it reads), trust change
TONE_FEELINGS = {
    "joking": ("joy", 0.35, "made me laugh", 0.03), "teasing": ("affection", 0.2, "teased me", 0.01),
    "comforting": ("gratitude", 0.45, "comforted me", 0.05), "apologizing": ("affection", 0.3, "said sorry", 0.04),
    "arguing": ("anger", 0.45, "argued with me", -0.05), "sad": ("sadness", 0.2, "was sad talking to me", 0.0),
}


def book(mind) -> dict:
    """The person's conversations: {"open": {pid: thread}, "past": {pid: [gists]}, "heard": [beliefs]}."""
    b = mind.__dict__.get("talks")
    if not isinstance(b, dict) or "open" not in b:
        b = {"open": {}, "past": {}, "heard": []}
        mind.__dict__["talks"] = b
    return b


# ---------------------------------------------------------------- hearing and saying (every turn)

def observe(mind, obs: dict) -> list[str]:
    """Fold this turn's talk into the threads. Returns the people whose conversation with me just ended."""
    b, me, now = book(mind), obs["self"]["id"], obs["turn"]
    ended = []
    for e in obs.get("last_events", []):
        if e["kind"] != "talked":
            continue
        d = e["data"]
        other = d["to"] if e["actor"] == me else e["actor"] if d.get("to") == me else None
        if other is None:
            continue
        th = b["open"].setdefault(other, {"lines": [], "started": now, "last": now, "gist": None})
        th["lines"].append({"by": e["actor"], "text": d.get("message") or "", "tone": d.get("tone") or "friendly",
                            "turn": now, **({"taught": d["taught"]} if d.get("taught") else {}),
                            **({"belief": d["belief"]} if d.get("belief") else {})})
        th["last"] = now
        if d.get("belief") and e["actor"] != me:
            b["heard"] = (b["heard"] + [{"from": e["actor"], "text": d["belief"], "turn": now}])[-KEEP_HEARD:]
        if d.get("end") or len(th["lines"]) >= MAX_LINES:
            ended.append(other)
    for other, th in list(b["open"].items()):
        if other not in ended and now - th["last"] > QUIET_TURNS:
            ended.append(other)
    for other in ended:
        close(mind, other)
    return ended


def close(mind, other: str) -> None:
    b = book(mind)
    th = b["open"].pop(other, None)
    if not th or not th["lines"]:
        return
    gist = th.get("gist") or " / ".join(f'{"I" if ln["by"] != other else "they"}: {ln["text"][:60]}'
                                        for ln in th["lines"][-2:])
    tones = sorted({ln["tone"] for ln in th["lines"]} - {"friendly"})
    b["past"].setdefault(other, []).append({"turn": th["started"], "gist": gist[:220], "tones": tones,
                                            "lines": len(th["lines"])})
    b["past"][other] = b["past"][other][-KEEP_PAST:]


def my_turn(mind, obs: dict) -> str | None:
    """Who is waiting for me to answer: the last line of an open thread was theirs and they're next to me."""
    near = {p["id"] for p in obs["people_nearby"] if p["distance"] <= TALK_RANGE}
    me = obs["self"]["id"]
    waiting = [(th["last"], pid) for pid, th in book(mind)["open"].items()
               if th["lines"] and th["lines"][-1]["by"] != me and pid in near]
    return max(waiting)[1] if waiting else None


def listening_to(mind, obs: dict) -> str | None:
    """Someone I just spoke to, still next to me, who hasn't answered yet (wait for them a turn or two)."""
    near = {p["id"] for p in obs["people_nearby"] if p["distance"] <= TALK_RANGE}
    me = obs["self"]["id"]
    for pid, th in book(mind)["open"].items():
        if th["lines"] and th["lines"][-1]["by"] == me and pid in near and obs["turn"] - th["last"] <= 2:
            return pid
    return None


def since_last(mind, other: str, now: int) -> int:
    """Turns since my last conversation with them ended or started (a large number if never)."""
    b = book(mind)
    if other in b["open"]:
        return 0
    past = b["past"].get(other)
    return now - past[-1]["turn"] if past else 10 ** 9


def appraise(e: dict, me: str, name) -> list[tuple]:
    """Feelings from how something was said to me: (emotion, about, cause, intensity)."""
    d = e["data"]
    if e["kind"] != "talked" or d.get("to") != me or e["actor"] == me:
        return []
    tone = TONE_FEELINGS.get(d.get("tone"))
    if not tone:
        return []
    kind, intensity, how, _ = tone
    return [(kind, e["actor"], f"{name(e['actor'])} {how}", intensity)]


def trust_change(e: dict, me: str) -> float:
    d = e["data"]
    if e["kind"] != "talked" or d.get("to") != me or e["actor"] == me:
        return 0.0
    return TONE_FEELINGS.get(d.get("tone"), (None, 0, "", 0.0))[3]


# ---------------------------------------------------------------- one line, from one mind

SYSTEM = ("You are one person in a small world of foragers, hunters and makers, talking with someone next to you. "
          "Speak only as yourself, in your own voice: one or two short sentences (under 30 words), the way people "
          "really talk. "
          "React to what was just said and move the conversation on; never repeat a line that's already been said. "
          "Be yourself: joke, tease, disagree, argue for what you believe, comfort, ask questions, tell stories, "
          "teach, or end the conversation when it has run its course. Answer only with JSON.")

SCHEMA = {
    "type": "object",
    "properties": {
        "say": {"type": "string"},
        "tone": {"type": "string", "enum": list(TONES)},
        "teach": {"type": ["string", "null"]},
        "share": {"type": ["string", "null"]},
        "ask": {"type": ["object", "null"], "additionalProperties": {"type": "integer"}},
        "promise": {"type": ["string", "null"]},
        "belief": {"type": ["string", "null"]},
        "end": {"type": "boolean"},
        "gist": {"type": ["string", "null"]},
    },
    "required": ["say", "tone", "end"],
}


def build_prompt(obs: dict, mind, other: str, opening: str | None = None) -> str:
    from civsim.mind import beliefs as B
    from civsim.mind import goals
    me = obs["self"]
    names = {p["id"]: p["name"] for p in obs["people_nearby"]} | dict(mind.names)
    them = names.get(other, other)
    b = book(mind)
    th = b["open"].get(other, {"lines": []})
    lines = [f"You are {me['name']}. Your personality: {'; '.join(mind.traits) or 'ordinary'}."]
    feel = mind.feelings.describe(names) if getattr(mind, "feelings", None) else ""
    if feel:
        lines.append(f"You feel {feel}.")
    body = []
    if me["satiety"] <= me["max_satiety"] * 0.3:
        body.append("hungry")
    if me["energy"] <= 3:
        body.append("tired")
    if me["health"] < me["max_health"] // 2:
        body.append("hurt")
    if body:
        lines.append(f"Right now you're {' and '.join(body)}.")
    if getattr(mind, "values", None):
        lines.append(B.describe_values(mind))
    beliefs = B.describe_beliefs(mind)[:4] if getattr(mind, "belief_book", None) else []
    if beliefs:
        lines.append("What you believe: " + " ".join(x.split(") ", 1)[-1] for x in beliefs))
    if getattr(mind, "creed", ""):
        lines.append(f"Your creed: {mind.creed}")
    if getattr(mind, "aspiration", ""):
        lines.append(f"What you want from life: {mind.aspiration}")
    act = goals.active(mind)
    if act:
        lines.append("What you're working on: " + "; ".join(p["title"] for p in act) + ".")
    # the other person, as I know them
    rel = mind.relations.describe(other) or "someone you know"
    about = [e for e in getattr(mind.feelings, "active", []) if e.about == other] if getattr(mind, "feelings", None) else []
    lines.append(f"{them} is {rel}" + (f"; you feel {', '.join(sorted({e.kind for e in about}))} toward them" if about else "") + ".")
    taught = sorted(mind.taught.get(other, set()))
    can_teach = [r for r in me["known_recipes"] if r not in taught]
    if can_teach:
        lines.append(f"Things you know how to make (you could teach one): {', '.join(can_teach[:8])}."
                     + (f" You've already taught them: {', '.join(taught)}." if taught else ""))
    known_places = sorted({res for t in mind.seen.values() if not t.get("hearsay")
                           for res, n in (t.get("resources") or {}).items() if n > 0})
    if known_places:
        lines.append(f"Things you know where to find (you could tell them where): {', '.join(known_places[:10])}.")
    past = b["past"].get(other, [])
    if past:
        lines.append(f"Your past conversations with {them} (don't go over the same ground): "
                     + " | ".join(p["gist"] for p in past))
    if th["lines"]:
        lines.append("The conversation so far:")
        for ln in th["lines"][-8:]:
            who = "You" if ln["by"] == me["id"] else them
            lines.append(f'  {who} ({ln["tone"]}): {ln["text"]}')
    elif opening:
        lines.append(f"You've come over to {them} to talk ({opening}). Open the conversation.")
    last = len(th["lines"]) >= MAX_LINES - 1
    lines.append(
        f"Now say your next line to {them}. Reply as JSON: "
        '{"say": your words, "tone": one of ' + ", ".join(TONES) + ', '
        '"teach": a thing you know how to make, if you teach it now, else null, '
        '"share": a resource you tell them where to find, else null, '
        '"ask": {item: count} if you ask them for something, else null, '
        '"promise": what you promise them, else null, '
        '"belief": only if you are arguing for a real conviction of yours (something they might dispute), that '
        'conviction in a few words; usually null, '
        '"end": true if this line ends the conversation, '
        '"gist": if ending, one sentence on what this conversation was about, else null}.'
        + (" This should be your last line: end it." if last else ""))
    return "\n".join(lines)


def read(reply, obs: dict, mind, other: str) -> dict:
    """The talk action's params from a model reply (anything doubtful is left out; the world checks the rest)."""
    if not isinstance(reply, dict) or not str(reply.get("say") or "").strip():
        raise ValueError("the reply had nothing to say")
    me = obs["self"]
    params = {"to": other, "message": str(reply["say"]).strip()[:200]}
    tone = str(reply.get("tone") or "friendly").strip().lower()
    params["tone"] = tone if tone in TONES else "friendly"
    teach = str(reply.get("teach") or "").strip().lower().replace(" ", "_")
    if teach in me["known_recipes"]:
        params["topic"] = teach
    share = str(reply.get("share") or "").strip().lower()
    if share:
        pos = tuple(me["pos"])
        spots = [p for p, t in mind.seen.items() if (t.get("resources") or {}).get(share, 0) > 0 and not t.get("hearsay")]
        if spots:
            spot = min(spots, key=lambda p: (abs(p[0] - pos[0]) + abs(p[1] - pos[1]), p))
            params["share"] = {"resource": share, "pos": list(spot)}
    ask = reply.get("ask")
    if isinstance(ask, dict):
        things = set(obs["catalog"]["resources"]) | set(obs["catalog"].get("recipes", {})) | set(me["inventory"])
        req = {str(k).strip().lower().replace(" ", "_"): int(v) for k, v in ask.items()
               if isinstance(v, (int, float)) and not isinstance(v, bool) and 0 < int(v) <= 20}
        req = {k: v for k, v in req.items() if k in things}            # only things that exist
        if req:
            params["request"] = dict(list(req.items())[:3])
    for key in ("promise", "belief"):
        v = str(reply.get(key) or "").strip()
        if v:
            params[key] = v[:200]
    th = book(mind)["open"].get(other, {"lines": []})
    if reply.get("end") is True or len(th["lines"]) >= MAX_LINES - 1:
        params["end"] = True
        gist = str(reply.get("gist") or "").strip()
        if gist and other in book(mind)["open"]:
            book(mind)["open"][other]["gist"] = gist[:220]
        elif gist:
            book(mind)["open"][other] = {"lines": [], "started": obs["turn"], "last": obs["turn"], "gist": gist[:220]}
    return params


def heard_lines(mind, names: dict) -> list[str]:
    """For the nightly reflection: beliefs others put to me lately."""
    return [f'{names.get(h["from"], h["from"])} told you: "{h["text"]}"' for h in book(mind)["heard"]]
