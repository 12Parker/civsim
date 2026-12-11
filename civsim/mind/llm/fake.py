"""Offline stand-in for the Decisions API.

Validates requests against the documented limits (so tests catch malformed requests) and
returns responses in the documented shape. Its "judgement" is a crude keyword heuristic:
it reads the feelings line in the input and boosts options that address strong feelings.
It is for tests and offline demos, not a model of what Gemini would choose.
"""
from __future__ import annotations

import zlib

import math
import re

from civsim.mind.llm.client import Usage

KEY_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

# feeling word in the prompt -> option key prefixes that address it
ADDRESSES = {
    "hunger": ("eat_", "gather_berries", "gather_fish", "seek_food"),
    "tiredness": ("rest",),
    "feeling unwell": ("eat_", "rest"),
    "curiosity": ("explore", "move_"),
    "loneliness": ("chat_", "teach_", "tell_", "offer_", "accept_", "seek_ada", "seek_bram", "seek_cleo"),
    "longing for a family": ("family_",),
    "ambition": ("craft_", "build_", "gather_wood", "gather_stone", "accept_", "seek_wood", "seek_stone"),
}
LEVEL = {"low": 0.0, "moderate": 1.0, "strong": 2.5, "desperate": 5.0}
BODY_FIRST = {"hunger": 2.0, "tiredness": 1.5, "feeling unwell": 2.0}   # the prompt says urgent needs come first


class FakeDecisionsError(RuntimeError):
    pass


def validate_request(input, questions: dict) -> None:
    if not isinstance(questions, dict) or not 1 <= len(questions) <= 1000:
        raise FakeDecisionsError("400: questions must be a map of 1-1000 entries")
    for qk, q in questions.items():
        if not KEY_RE.match(qk):
            raise FakeDecisionsError(f"400: bad question key {qk!r}")
        if q.get("type") not in ("noul", "choice", "score"):
            raise FakeDecisionsError(f"400: bad question type {q.get('type')!r}")
        if not isinstance(q.get("instructions"), str) or not q["instructions"]:
            raise FakeDecisionsError("400: instructions must be non-empty text")
        crit = q.get("criteria")
        if q["type"] == "choice":
            if not isinstance(crit, dict) or not 2 <= len(crit) <= 255:
                raise FakeDecisionsError("400: choice needs 2-255 options in criteria")
            for ok, desc in crit.items():
                if not isinstance(ok, str) or not 1 <= len(ok) <= 128 or len(ok.encode()) > 512:
                    raise FakeDecisionsError(f"400: bad option key {ok!r}")
                if not isinstance(desc, str):
                    raise FakeDecisionsError("400: option descriptions must be strings")
        if q["type"] == "score" and (not isinstance(crit, list) or not 2 <= len(crit) <= 255):
            raise FakeDecisionsError("400: score needs 2-255 levels")


class FakeDecisionsClient:
    def __init__(self, fail_every: int = 0):
        self.usage = Usage()
        self.requests: list[dict] = []
        self.fail_every = fail_every

    def create(self, input, questions: dict) -> dict:
        validate_request(input, questions)
        self.requests.append({"input": input, "questions": questions})
        if self.fail_every and len(self.requests) % self.fail_every == 0:
            self.usage.errors += 1
            raise FakeDecisionsError("503: simulated outage")
        text = input if isinstance(input, str) else str(input)
        tokens = (len(text) + len(str(questions))) // 4
        self.usage.requests += 1
        self.usage.input_tokens += tokens
        return {"answers": {k: self._answer(text, q) for k, q in questions.items()},
                "usage": {"total_input_tokens": tokens, "total_output_tokens": 0, "total_tokens": tokens}}

    def _answer(self, text: str, q: dict) -> dict:
        if q["type"] == "choice":
            weights = self._feelings(text)
            # A feeling's pull is shared among the options that address it, so many similar
            # options (e.g. trade offers) don't win just by being numerous.
            n_matching = {f: max(1, sum(1 for k in q["criteria"] if k.startswith(p)))
                          for f, p in ADDRESSES.items()}
            scores = {}
            for key in q["criteria"]:
                s = 0.0
                for feeling, prefixes in ADDRESSES.items():
                    if key.startswith(prefixes):
                        s += weights.get(feeling, 0.0) - math.log(n_matching[feeling])
                if key == "wait":
                    s -= 2.0
                scores[key] = s
            m = max(scores.values())
            exp = {k: math.exp(v - m) for k, v in scores.items()}
            z = sum(exp.values())
            probs = {k: v / z for k, v in exp.items()}
            best = max(probs, key=lambda k: (probs[k], k))
            return {"type": "choice", "choice": best, "probabilities": probs, "confidence": probs[best]}
        if q["type"] == "score":
            n = len(q["criteria"])
            mood = "low" if "mood: low" in text else "good" if "mood: good" in text else "okay"
            centre = {"low": 0.2, "okay": 0.5, "good": 0.8}[mood] * (n - 1)
            raw = {str(i): math.exp(-((i - centre) ** 2)) for i in range(n)}
            z = sum(raw.values())
            probs = {k: v / z for k, v in raw.items()}
            top = max(probs, key=probs.get)
            return {"type": "score", "score": sum(int(k) * v for k, v in probs.items()),
                    "probabilities": probs, "legend": {str(i): c for i, c in enumerate(q["criteria"])},
                    "confidence": probs[top]}
        return {"type": "noul", "noul": 0.5, "confidence": 0.5}

    @staticmethod
    def _feelings(text: str) -> dict[str, float]:
        line = next((l for l in text.splitlines() if l.startswith("Feelings:")), "")
        out = {}
        for feeling in ADDRESSES:
            m = re.search(rf"{feeling} (low|moderate|strong|desperate)", line)
            if m:
                out[feeling] = LEVEL[m.group(1)] * BODY_FIRST.get(feeling, 1.0)
        return out


FAKE_LINES = [("Good to see you! How's the foraging going?", "friendly"),
              ("Ha, you look like you wrestled a bear for those berries.", "joking"),
              ("I don't agree. We should store food before we build anything.", "arguing"),
              ("Don't worry, we'll get through the winter together.", "comforting"),
              ("Watch closely, it's easier than it looks.", "teaching"),
              ("Sorry about earlier, I was tired.", "apologizing")]


class FakePlanClient:
    """Offline stand-in for a generative model writing plans (tests and demos only).

    Reads the body and carrying lines from the prompt and returns a plausible plan: food when
    hungry, rest when tired, otherwise a rotation of gathering, exploring and talking.
    """

    def __init__(self, fail_every: int = 0):
        self.usage = Usage(price_per_m=0.0)
        self.fail_every = fail_every
        self.prompts: list[str] = []

    def complete_json(self, system: str, user: str, schema=None, max_tokens: int = 400) -> dict:
        self.prompts.append(user)
        self.usage.requests += 1
        self.usage.input_tokens += len(user) // 4
        if self.fail_every and self.usage.requests % self.fail_every == 0:
            self.usage.errors += 1
            raise FakeDecisionsError("503: simulated outage")
        if "say your next line" in user:                  # a line in a conversation (C1)
            k = zlib.crc32(user.encode()) % len(FAKE_LINES)
            text, tone = FAKE_LINES[k]
            ending = "This should be your last line" in user or user.count("\n  ") >= 4
            teach = re.search(r"you could teach one\): ([a-z_]+)", user)
            return {"say": text, "tone": tone, "teach": teach.group(1) if teach and k % 3 == 0 else None,
                    "share": None, "ask": None, "promise": None,
                    "belief": "Sharing food keeps us alive." if k % 4 == 1 else None,
                    "end": bool(ending), "gist": "We talked about the day." if ending else None}
        if "chapter" in user and "life, days" in user:      # a chapter of their story (P4)
            span = re.search(r"days (\d+) to (\d+)", user)
            return {"title": "The week of wood and rain", "summary":
                    f"Days {span.group(1)} to {span.group(2)} were hard but I learned to keep going. The others helped."}
        if "journal" in system:
            hungry = re.search(r"fullness (\d+)/", user)
            low = hungry and int(hungry.group(1)) <= 4
            owed = [int(i) for i in re.findall(r"\[id (\d+)\]", user)]
            return {"entry": "Today was long. I kept busy and thought about the others." + (" I am hungry." if low else ""),
                    "beliefs": ["Food is never far if I keep looking.", "The others mean well."],
                    "intention": "Find food first." if low else "Gather wood and see who is around.",
                    "promises": [{"id": i, "kept": True} for i in owed], "feeling": 1 if low else 3,
                    "aspiration": "To have a warm hut and good neighbours.",
                    "projects": ([{"id": int(i), "status": "active"} for i in re.findall(r"Project \[(\d+)\]", user)]
                                 or [{"title": "Build a hut", "why": "winter is coming"}]),
                    **({"resolved_kept": True} if "Last night they resolved" in user else {}),
                    "belief_changes": ([{"change": "new", "belief": "Wood is plentiful near the hut.", "because": "I found it",
                                         "from": "lived"},
                                        {"change": "new", "belief": "The others mean well.", "from": "thought"}]
                                       if "hold no settled beliefs" in user else
                                       [{"change": "stronger", "id": 1, "because": "I found more today"}]),
                    **({"value_shift": {"value": "kin", "direction": "up", "because": "they helped me"}}
                       if "The others mean well" in user else {}),
                    **({"creed": "Keep busy, keep warm, and look after the others."} if '"creed":' in user else {})}
        body = re.search(r"fullness (\d+)/(\d+), energy (\d+)/", user)
        full, energy = (int(body.group(1)), int(body.group(3))) if body else (10, 10)
        carrying = re.search(r"Carrying: (.*?) \(", user)
        carrying = carrying.group(1) if carrying else ""
        people = re.findall(r'\("([a-z0-9_]+)"\)', user)
        if full <= 5:
            food = "fish" if "fish" in carrying else "berries"
            steps = ([{"do": "eat", "item": food, "amount": 2}] if food in carrying
                     else [{"do": "gather", "resource": "berries", "amount": 3}, {"do": "eat", "item": "berries"}])
            return {"thought": "I need food.", "plan": "Get fed", "steps": steps, "feeling": 1}
        if energy <= 3:
            return {"thought": "So tired.", "plan": "Rest up", "steps": [{"do": "rest", "until": 8}], "feeling": 2}
        turn = zlib.crc32(user.encode()) % 3      # from the prompt, not a shared counter: same reply in any call order
        if turn == 0 and people:
            return {"thought": "I'll see how they are.", "plan": f"Visit {people[0]}",
                    "steps": [{"do": "talk", "to": people[0], "message": "Hello! How are things?"}], "feeling": 3}
        if turn == 1:
            return {"thought": "Let's see what's out there.", "plan": "Explore",
                    "steps": [{"do": "explore", "turns": 4}], "feeling": 3}
        held = sum(int(n) for n in re.findall(r"(\d+) [a-z_]+", carrying))
        if held >= 10:
            return {"thought": "I've got plenty; I'll look around.", "plan": "Explore",
                    "steps": [{"do": "explore", "turns": 4}], "feeling": 3}
        project = re.search(r"\[(\d+)\] ", user.split("Their projects", 1)[1]) if "Their projects" in user else None
        return {"thought": "Wood is always useful.", "plan": "Collect wood",
                "steps": [{"do": "gather", "resource": "wood", "amount": 3}], "feeling": 3,
                **({"project": int(project.group(1))} if project else {})}
