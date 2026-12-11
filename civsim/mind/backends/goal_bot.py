"""S5 of docs/llm-scale-plan.md: a rule bot steered by the person's own projects and values.

Townsfolk write a nightly reflection (aspiration, projects, beliefs, values, creed) but have no model by day.
This bot gives them days that match what they wrote:

- **Projects**: what they make next is a recipe their aspiration or active projects talk about ("a warm hut"
  -> hut), when one is makeable; otherwise the cheapest, as the plain rule bot does.
- **Values** reorder their drives: learning lifts curiosity, family and friends lift company, giving lifts
  company too (and they hand over what someone asked them for), comfort lifts rest and making things.
- **Survival** makes them step away from wolves and bears sooner.

Everything else is the rule bot. With no projects and values at 0.5 it decides exactly as the rule bot does.
"""
from __future__ import annotations

from civsim.mind import goals
from civsim.mind.backends.rule_bot import RuleBackend
from civsim.protocol.actions import Action

# value -> {drive: weight on how far the value is from 0.5}; urgencies are multiplied by 1 + weight * (v - 0.5)
VALUE_DRIVES = {
    "knowledge": {"curiosity": 1.2},
    "kin": {"social": 1.0, "kin": 1.0},
    "generosity": {"social": 0.6},
    "comfort": {"rest": 0.8, "ambition": 0.6},
    "freedom": {"curiosity": 0.8},
    "survival": {"safety": 1.0, "hunger": 0.4},
    "tradition": {"ambition": 0.4},
}


class GoalRuleBackend(RuleBackend):
    def _drive_order(self, obs, mind):
        values = getattr(mind, "values", None) or {}
        urgency = mind.drives.urgency()
        if values:
            for value, weights in VALUE_DRIVES.items():
                v = values.get(value, 0.5)
                for drive, w in weights.items():
                    if drive in urgency:
                        urgency[drive] *= max(0.2, 1 + w * (v - 0.5))
        return sorted(urgency.items(), key=lambda kv: (-kv[1], kv[0]))

    def _flee_dist(self, mind) -> int:
        return self.FLEE_DIST + (1 if (getattr(mind, "values", None) or {}).get("survival", 0.5) >= 0.65 else 0)

    def _task_today(self, obs, mind) -> dict | None:
        """A4: the task the council gave me for today (civsim.sim.council), if any."""
        t = mind.__dict__.get("band_task")
        return t if t and t["day"] == obs["turn"] // obs["world"]["day_length"] else None

    def _decide(self, obs, mind):
        t = self._task_today(obs, mind)
        me = obs["self"]
        free = (t is not None and me["satiety"] >= 0.5 * me["max_satiety"] and me["energy"] >= 4
                and not any(a.get("danger") and a["distance"] <= 3 for a in obs.get("animals_nearby", []))
                and (me.get("routine") or {}).get("now", "work") == "work")
        if free:
            what = t["what"]
            if t["do"] == "gather" and what in obs["catalog"]["resources"] and me["inventory"].get(what, 0) < 8:
                act = self._get_resource(obs, mind, {what: None}, f"gathering {what} for my people")
                if act is not None:
                    return self._task(mind, "band", act)
            if t["do"] == "project" and "projects" in me:
                act = self._project(obs, mind, me.get("trade") or mind.__dict__.get("trade"))
                if act is not None:
                    return self._task(mind, "band", act)
        return super()._decide(obs, mind)

    def _pick_goal(self, obs, mind):
        recipes = obs["catalog"]["recipes"]
        t = self._task_today(obs, mind)
        if t and t["do"] == "make" and t["what"] in recipes:          # A4: the council asked me to make this
            r = recipes[t["what"]]
            inv, known = obs["self"]["inventory"], set(obs["self"]["known_recipes"])
            if t["what"] in known and all(dep in known for dep in r["requires_known"]):
                mind.goal_name = t["what"]
                return t["what"], r, {k: v - inv.get(k, 0) for k, v in r["cost"].items() if inv.get(k, 0) < v}
        wanted = goals.relevant_recipes(mind, recipes) if goals.active(mind) or getattr(mind, "aspiration", "") else set()
        inv, known = obs["self"]["inventory"], set(obs["self"]["known_recipes"])
        best = None
        for name in sorted(wanted):
            r = recipes[name]
            if name in mind.made or inv.get(name, 0) or any(dep not in known for dep in r["requires_known"]):
                continue
            missing = {k: v - inv.get(k, 0) for k, v in r["cost"].items() if inv.get(k, 0) < v}
            if best is None or sum(missing.values()) < best[0]:
                best = (sum(missing.values()), name, r, missing)
        if best:
            mind.goal_name = best[1]
            return best[1:]
        return super()._pick_goal(obs, mind)

    def _social(self, obs, mind):
        """Generous people hand over what someone next to them asked for, if they can spare it."""
        if (getattr(mind, "values", None) or {}).get("generosity", 0.5) >= 0.6:
            inv = obs["self"]["inventory"]
            near = {p["id"] for p in obs["people_nearby"] if p["distance"] <= 1}
            for req in getattr(mind, "requests", []):
                if req["by"] in near:
                    give = {k: min(v, inv.get(k, 0)) for k, v in req["items"].items() if inv.get(k, 0)}
                    if give:
                        return Action("give", {"to": req["by"], "items": give}, reason=f"giving what {req['by']} asked for")
        return super()._social(obs, mind)
