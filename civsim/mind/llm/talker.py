"""Words for `talk` actions. The Decisions API can't generate text, so lines come from here."""
from __future__ import annotations

import random

from civsim.mind.llm.client import DecisionsError, GeminiTextClient
from civsim.mind.llm.prompt import render

CHAT = {
    "good": ["Good day! The berries are thick over here.", "Nice to see a friendly face.",
             "I've been busy. Things are going well.", "Want to work together on something?"],
    "okay": ["Hello. How are you getting on?", "Seen anything useful out there?",
             "It's quiet today.", "Any idea where the stone is?"],
    "low": ["I'm struggling a bit.", "Have you got any food to spare?",
            "It's been a hard few days.", "I could use some help."],
}


class TemplateTalker:
    def __init__(self, seed: int = 0):
        self.rng = random.Random(seed)

    def line(self, obs: dict, mind, params: dict) -> str:
        topic = params.get("topic")
        if params.get("share"):
            sh = params["share"]
            return f"If you need {sh['resource']}, there's some at {sh['pos']}."
        if topic:
            return self.rng.choice([f"Let me show you how to make a {topic}.",
                                    f"Here's a trick: you can make a {topic}.",
                                    f"Want to learn the {topic}? It's not hard."])
        mood = "good" if mind.mood > 0.6 else "okay" if mind.mood > 0.35 else "low"
        return self.rng.choice(CHAT[mood])


class GeminiTalker:
    """One short in-character line per talk, from a text model (Gemini, or a local model when a
    client with `generate(prompt)` is passed in). Falls back to templates on error."""

    def __init__(self, model: str, seed: int = 0, client: GeminiTextClient | None = None):
        self.client = client if client is not None else GeminiTextClient(model)
        self.fallback = TemplateTalker(seed)

    def line(self, obs: dict, mind, params: dict) -> str:
        other = next((p["name"] for p in obs["people_nearby"] if p["id"] == params["to"]), params["to"])
        goal = f"explain how to make a {params['topic']}" if params.get("topic") else "make conversation"
        prompt = (render(obs, mind) + f"\n\n{obs['self']['name']} turns to {other} to {goal}. "
                  "Write the one short line (under 20 words) they say, in character. Output only the line.")
        try:
            text = self.client.generate(prompt).strip().strip('"')
            return text[:200] or self.fallback.line(obs, mind, params)
        except (DecisionsError, KeyError, IndexError):
            return self.fallback.line(obs, mind, params)
