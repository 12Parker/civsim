"""Decisions backend: a closed-set chooser (Gemini Decisions API) picks from the world's legal options.

Per turn, one request per person with two questions over the same rendered situation:
  - `action` (choice): which legal option this person takes
  - `feeling` (score, optional): how they feel overall, blended into mood

The returned probabilities are sampled with a temperature and a penalty on recently repeated
choices, to keep characters from looping. Any API failure falls back to the rule bot for that
turn, so a flaky network never stalls the world.
"""
from __future__ import annotations

import math
import random
from collections import Counter, deque

from civsim.mind.backends.rule_bot import RuleBackend
from civsim.mind.llm.prompt import render
from civsim.mind.llm.talker import TemplateTalker
from civsim.protocol.actions import Action

FEELING_LEVELS = [
    "Miserable: suffering, nothing is going right.",
    "Unhappy: struggling or frustrated.",
    "Okay: getting by.",
    "Content: needs mostly met, things going fine.",
    "Happy: thriving and satisfied.",
]
FEELING_BLEND = 0.3
MEMORABILITY_LEVELS = [
    "Forgettable: routine, gone by tomorrow.",
    "Minor: a small thing.",
    "Notable: worth remembering for a while.",
    "Important: changes how they see things.",
    "Unforgettable: a defining moment.",
]
MEMORABILITY_BLEND = 0.5      # how much the model's rating replaces the rule-based salience
MAX_RATED_MEMORIES = 5

# For comparing with the rule bot's per-drive task counts.
CATEGORY = {"eat": "hunger", "rest": "rest", "move": "curiosity", "talk": "social", "give": "social", "invent": "ambition", "drop": "idle", "hunt": "hunger", "cast": "ambition",
            "offer_trade": "trading", "respond_trade": "trading", "craft": "ambition",
            "build": "ambition", "douse": "safety", "shape": "ambition", "place": "ambition", "take": "ambition", "wait": "idle"}
FOOD_GATHER = {"berries", "fish"}
REPEAT_EXEMPT = ("eat_", "rest")      # needs, not habits


class DecisionsBackend:
    needs_options = True
    def __init__(self, seed: int, client=None, talker=None, temperature: float = 0.7,
                 repeat_penalty: float = 0.6, history: int = 4, ask_feeling: bool = True,
                 min_confidence: float = 0.0, top_p: float = 0.9):
        self.rng = random.Random(seed)
        self._client = client
        self.talker = talker or TemplateTalker(seed)
        self.temperature = temperature
        self.repeat_penalty = repeat_penalty
        self.recent: deque[str] = deque(maxlen=history)
        self.ask_feeling = ask_feeling
        self.min_confidence = min_confidence
        self.top_p = top_p
        self.fallback = RuleBackend(seed)
        self.stats = Counter()
        self._mind = None

    @property
    def client(self):
        if self._client is None:
            from civsim.mind.llm.client import DecisionsClient
            self._client = DecisionsClient()
        return self._client

    # ------------------------------------------------------------ main

    def decide(self, obs: dict, mind) -> Action:
        self._mind = mind
        options = {o["key"]: o for o in obs["options"]}
        options.update(self.intent_options(obs, mind, options))
        if len(options) < 2:
            only = next(iter(options.values()), None)
            return Action.from_dict(only["action"]) if only else Action("wait")

        try:
            result = self.client.create(input=render(obs, mind), questions=self.questions(obs, options))
            answers = result["answers"]
            answer = answers["action"]
            probs = {}
            for k, v in answer["probabilities"].items():
                if k in options:
                    p = float(v)
                    if not math.isfinite(p) or p < 0:
                        raise ValueError(f"bad probability for {k}: {v!r}")
                    probs[k] = p
            if not probs or sum(probs.values()) <= 0:
                raise ValueError("no usable probabilities in response")
            confidence = answer.get("confidence")
            if isinstance(confidence, bool) or not isinstance(confidence, (int, float)) or not math.isfinite(confidence):
                confidence = max(probs.values())
            key = self._sample(probs) if confidence >= self.min_confidence else None
        except Exception as e:  # network, quota, safety block, malformed response
            self.stats["fallbacks"] += 1
            action = self.fallback.decide(obs, mind)
            action.reason = f"fallback ({type(e).__name__}): {action.reason}"[:200]
            mind.debug = {"fallback": str(e)[:200]}
            return action

        self.stats["calls"] += 1
        if key is None:
            self.stats["low_confidence"] += 1
            action = self.fallback.decide(obs, mind)
            action.reason = f"low confidence {confidence:.2f}: {action.reason}"[:200]
            return action

        self.recent.append(key)
        try:                                           # mood and memory ratings are extras: never fatal
            if self.ask_feeling and "feeling" in answers:
                self._feel(mind, answers["feeling"])
            self._rate_memories(mind, answers)
        except Exception:
            self.stats["bad_extras"] += 1

        action = Action.from_dict(options[key]["action"])
        if action.type == "talk" and not action.params.get("message"):
            action.params["message"] = self.talker.line(obs, mind, action.params)[:200]
        action.reason = f"chose {key} (p={probs[key]:.2f}, model top={answer.get('choice')} {confidence:.2f})"
        mind.current_task = self._category(action)
        top = sorted(probs.items(), key=lambda kv: -kv[1])[:5]
        mind.debug = {"chosen": key, "top": {k: round(v, 3) for k, v in top}}
        return action

    # ------------------------------------------------------------ intents

    def intent_options(self, obs: dict, mind, legal: dict) -> dict:
        """Multi-step goals the chooser can pick, each resolved to this turn's step by rule-bot pathing.

        Only offered when the step is itself a legal move, so these can never be invalid either.
        """
        rb = self.fallback
        me = obs["self"]
        pos = tuple(me["pos"])
        out = {}

        def offer(key: str, action, desc: str) -> None:
            if action is None or action.type != "move":
                return
            step_key = f"move_{action.params['dir']}"
            if step_key in legal:
                out[key] = {"key": key, "action": legal[step_key]["action"], "description": desc}

        # food you remember but aren't standing on
        sources = {f: None for f in rb._food_sources(obs, mind)}
        food_tiles = {f: rb._resource_tiles(mind, f) for f in sources}
        if any(food_tiles.values()) and not any(k.startswith("gather_") and k[7:] in sources for k in legal):
            nearest = min(((mind.grid.path_distance(pos, p), f) for f, ps in food_tiles.items() for p in ps),
                          default=None)
            if nearest:
                offer("seek_food", rb._get_resource(obs, mind, sources, "seeking food"),
                      f"Head toward the nearest food you know of ({nearest[1]}, {nearest[0]} steps away).")

        # materials for the cheapest thing you could make
        goal = rb._pick_goal(obs, mind)
        if goal and goal[2]:
            name, _, missing = goal
            for res in sorted(missing):
                tiles = rb._resource_tiles(mind, res)
                if tiles and f"gather_{res}" not in legal:
                    offer(f"seek_{res}", rb._get_resource(obs, mind, {res: tiles}, f"fetching {res}"),
                          f"Head toward {res} you remember (needed for a {name}).")

        # people you've seen recently
        visible = {p["id"]: p for p in obs["people_nearby"]}
        for pid, (ppos, turn) in sorted(mind.people_seen.items()):
            if obs["turn"] - turn > 30:
                continue
            p = visible.get(pid)
            if p and p["distance"] <= 1:
                continue
            target = tuple(p["pos"]) if p else ppos
            name = p["name"] if p else pid.capitalize()
            offer(f"seek_{pid}", rb._step_toward(obs, mind, target, f"going to {name}"),
                  f"Go to {name} ({'in sight' if p else 'last seen ' + str(obs['turn'] - turn) + ' turns ago'}).")

        offer("explore", rb._explore(obs, mind), "Explore toward places you haven't seen yet.")

        # tell someone next to you where a resource is
        for p in obs["people_nearby"]:
            if p["distance"] > 1 or f"chat_{p['id']}" not in legal:
                continue
            for res in rb.SHARE_PRIORITY:
                if (p["id"], res) in mind.shared:
                    continue
                tiles = [t for t, d in mind.seen.items()
                         if d.get("resources", {}).get(res, 0) > 0 and not d.get("hearsay")]
                if not tiles:
                    continue
                spot = min(tiles, key=lambda t: (mind.grid.path_distance(pos, t), t))
                key = f"tell_{p['id']}_{res}"
                out[key] = {"key": key, "description": f"Tell {p['name']} where to find {res} ({list(spot)}).",
                            "action": {"type": "talk", "params": {"to": p["id"], "share": {"resource": res, "pos": list(spot)}},
                                       "reason": ""}}
        return out

    # ------------------------------------------------------------ request

    def questions(self, obs: dict, options: dict) -> dict:
        name = obs["self"]["name"]
        q = {
            "action": {
                "type": "choice",
                "instructions": (
                    f"Which option does {name} choose this turn? Pick what this person would most plausibly do, "
                    f"given their personality, feelings, body and surroundings. Urgent needs (desperate hunger, "
                    f"exhaustion, poor health) come first; otherwise follow their personality and interests, and "
                    f"avoid pointlessly repeating the same thing."),
                "criteria": {k: o["description"] for k, o in options.items()},
            }
        }
        if self.ask_feeling:
            q["feeling"] = {"type": "score",
                            "instructions": f"Overall, how does {name} feel about their situation right now?",
                            "criteria": FEELING_LEVELS}
        for m in self._memories_to_rate(self._mind):
            q[f"mem_{m.id}"] = {"type": "score",
                                "instructions": f"How memorable is this for {name}, given who they are? \"{m.text}\"",
                                "criteria": MEMORABILITY_LEVELS}
        return q

    @staticmethod
    def _memories_to_rate(mind) -> list:
        if mind is None:
            return []
        fresh = [m for m in getattr(mind, "new_memories", []) if m.strength >= 0.15]
        return sorted(fresh, key=lambda m: -m.strength)[:MAX_RATED_MEMORIES]

    def _rate_memories(self, mind, answers: dict) -> None:
        levels = len(MEMORABILITY_LEVELS) - 1
        for m in self._memories_to_rate(mind):
            a = answers.get(f"mem_{m.id}")
            if isinstance(a, dict) and isinstance(a.get("score"), (int, float)) \
                    and not isinstance(a["score"], bool) and math.isfinite(a["score"]):
                rated = max(0.0, min(1.0, a["score"] / levels))
                m.strength = (1 - MEMORABILITY_BLEND) * m.strength + MEMORABILITY_BLEND * rated
                self.stats["memories_rated"] += 1

    # ------------------------------------------------------------ helpers

    def _sample(self, probs: dict[str, float]) -> str:
        """Nucleus sampling over the model's probabilities, with a penalty on recent repeats.

        Only the options that make up the top `top_p` of probability are eligible, so a 5% whim
        can't win over a 34% need. Needs (eating, resting) are exempt from the repeat penalty:
        eating again is not a loop.
        """
        ranked = sorted(probs.items(), key=lambda kv: (-kv[1], kv[0]))
        nucleus, total = {}, 0.0
        for k, p in ranked:
            nucleus[k] = p
            total += p
            if total >= self.top_p:
                break
        counts = Counter(self.recent)
        adjusted = {}
        for k, p in nucleus.items():
            w = max(p, 1e-9)
            if self.temperature > 0:
                w = w ** (1.0 / self.temperature)
            if not k.startswith(REPEAT_EXEMPT):
                w *= self.repeat_penalty ** counts.get(k, 0)
            adjusted[k] = w
        if self.temperature <= 0:
            return max(adjusted, key=lambda k: (adjusted[k], k))
        keys = sorted(adjusted)
        return self.rng.choices(keys, weights=[adjusted[k] for k in keys])[0]

    @staticmethod
    def _feel(mind, answer: dict) -> None:
        levels = len(FEELING_LEVELS) - 1
        score = answer.get("score") if isinstance(answer, dict) else None
        if isinstance(score, (int, float)) and not isinstance(score, bool) and math.isfinite(score):
            mind.mood += FEELING_BLEND * (max(0.0, min(1.0, score / levels)) - mind.mood)

    @staticmethod
    def _category(action: Action) -> str:
        if action.type == "gather":
            return "hunger" if action.params.get("resource") in FOOD_GATHER else "ambition"
        return CATEGORY.get(action.type, action.type)
