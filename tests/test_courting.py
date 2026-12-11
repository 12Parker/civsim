"""Courting: in society worlds, someone who wants a family but trusts nobody fertile talks to a possible partner,
not to whoever is nearest (often their own children: the live realms' births fell below deaths)."""
import json
from functools import lru_cache

from civsim.world.gen import generate
from civsim.world.world import World


@lru_cache(maxsize=1)
def _spec():
    return json.dumps(generate(seed=3, width=32, height=24, founders=4, society=True))


def _kin_choice(society: bool):
    from civsim.sim.runner import build_minds
    w = World(json.loads(_spec()), seed=1)
    minds = build_minds(w, "rule")
    a, child, other = sorted(w.living_ids())[:3]
    m = minds[a]
    m.children.add(child) if isinstance(m.children, set) else m.children.append(child)
    obs = w.observe(a)
    me = obs["self"]
    me.update(ready=True, fertile=True, near_hut=True, known_recipes=["hut"])
    if not society:
        me.pop("society", None)
    else:
        me["society"] = me.get("society") or {}
    pos = me["pos"]
    obs["people_nearby"] = [
        {"id": child, "name": "Kid", "pos": pos, "distance": 1, "fertile": False, "kin": True},
        {"id": other, "name": "Neighbour", "pos": pos, "distance": 1, "fertile": True, "kin": False},
    ]
    m.perceive(obs)
    m.relations.get(other).trust = 0.5                 # not yet trusted enough to ask
    return m.backend._kin(obs, m), child, other


def test_society_minds_court_a_possible_partner():
    action, child, other = _kin_choice(True)
    assert action.type == "talk" and action.params["to"] == other


def test_elsewhere_the_old_rule_holds_own_children_first():
    action, child, other = _kin_choice(False)
    assert action.type == "talk" and action.params["to"] == child
