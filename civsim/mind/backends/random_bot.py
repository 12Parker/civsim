"""Random bot: picks a weighted-random action and fills params from what it can see.

Many of its actions will be invalid on purpose; that exercises every validator.
"""
from __future__ import annotations

import random

from civsim.protocol.actions import Action

WEIGHTS = {
    "move": 3, "gather": 3, "eat": 1, "craft": 1, "build": 1, "offer_trade": 1,
    "respond_trade": 1, "talk": 1, "rest": 1, "wait": 0.5,
}


class RandomBackend:
    def __init__(self, seed: int):
        self.rng = random.Random(seed)

    def decide(self, obs: dict, mind) -> Action:
        r = self.rng
        names = [a["name"] for a in obs["catalog"]["actions"]]
        t = r.choices(names, weights=[WEIGHTS.get(n, 1) for n in names])[0]

        me = obs["self"]
        nearby = [p["id"] for p in obs["people_nearby"]]
        recipes = obs["catalog"]["recipes"]
        resources = obs["catalog"]["resources"]
        inventory = list(me["inventory"])

        def pick(options, fallback):
            return r.choice(options) if options else fallback

        if t == "move":
            params = {"dir": r.choice(obs["world"].get("directions", ["n", "e", "s", "w"]))}
        elif t == "gather":
            params = {"resource": r.choice(resources)}
        elif t == "eat":
            params = {"item": pick([i for i in inventory if i in obs["catalog"]["food"]], "berries")}
        elif t == "craft":
            params = {"item": pick([n for n, v in recipes.items() if v["kind"] == "item"], "nothing")}
        elif t == "build":
            params = {"type": pick([n for n, v in recipes.items() if v["kind"] == "building"], "nothing")}
        elif t == "offer_trade":
            params = {"to": pick(nearby, "nobody"),
                      "give": {pick(inventory, r.choice(resources)): 1},
                      "want": {r.choice(resources): 1}}
        elif t == "respond_trade":
            offers = obs["offers_to_me"]
            params = {"offer_id": pick([o["id"] for o in offers], "none"), "accept": r.random() < 0.6}
        elif t in ("shape", "place", "take"):
            shapes = obs["catalog"].get("shapes") or {}
            dirs = obs["world"].get("directions", ["n", "e", "s", "w"])
            levels = obs["catalog"].get("levels")
            slot = r.choice((["floor", "centre", "roof"] if levels else ["ground", "top"])
                            + [f"{'wall' if levels else 'edge'}_{d}" for d in dirs])
            if t == "shape":
                name = pick(sorted(shapes), "log")
                params = {"shape": name, "material": pick(sorted((shapes.get(name) or {}).get("from", {})), "wood")}
            elif t == "place":
                items = [f"{m}_{n}" for n, sh in shapes.items() for m in sh["from"]]
                carried = [i for i in inventory if i in items]
                params = {"part": pick(carried, pick(items, "wood_log")), "slot": slot,
                          "where": r.choice(["here"] + list(dirs))}
            else:
                params = {"slot": slot, "where": "here"}
            if levels:
                params["level"] = r.choice([0, 0, 1, 2])
        elif t == "talk":
            params = {"to": pick(nearby, "nobody"), "topic": pick(sorted(recipes), "the weather")}
        else:
            params = {}
        return Action(t, params, reason="random")
