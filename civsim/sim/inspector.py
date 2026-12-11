"""One person in full, for the viewer's Debug tab, `GET /inspect` and the console (RimWorld's dev mode, DFHack).

What they are (the world's record), what they saw and chose last turn and why, what happened to them, and what
their mind is holding: drives, memory, beliefs, plan, the backend's own counters. Reads only: nothing here may
change the world or the mind (it runs between turns, under the sim's lock).
"""
from __future__ import annotations

import json

SMALL = (int, float, str, bool, type(None))


def _safe(v, depth: int = 0, limit: int = 40):
    """A JSON-able, size-capped copy of a value (sets become sorted lists, objects their class name)."""
    if isinstance(v, SMALL):
        return v if not isinstance(v, str) or len(v) < 600 else v[:600] + "..."
    if depth > 3:
        return f"<{type(v).__name__}>"
    if isinstance(v, dict):
        items = list(v.items())
        out = {str(k): _safe(x, depth + 1) for k, x in items[:limit]}
        if len(items) > limit:
            out["..."] = f"{len(items) - limit} more"
        return out
    if isinstance(v, (list, tuple, set, frozenset)):
        xs = sorted(v, key=str) if isinstance(v, (set, frozenset)) else list(v)
        return [_safe(x, depth + 1) for x in xs[-limit:]] + ([f"... {len(xs) - limit} earlier"] if len(xs) > limit else [])
    if hasattr(v, "to_dict"):
        try:
            return _safe(v.to_dict(), depth + 1)
        except Exception:
            pass
    return f"<{type(v).__name__}>"


def backend_state(be) -> dict:
    """The backend's working state: its plain fields (plan, task, counters, flags), not clients or caches."""
    if be is None:
        return {}
    out = {"type": type(be).__name__}
    for k, v in sorted(vars(be).items()):
        if k.startswith("_") or k in ("client", "small_client", "rng", "talker"):
            continue
        if callable(v):
            continue
        out[k] = _safe(v)
    plan = getattr(be, "plan", None)
    if plan is not None and hasattr(plan, "__dict__"):
        out["plan"] = _safe(vars(plan))
    try:
        json.dumps(out)
    except TypeError:
        out = json.loads(json.dumps(out, default=str))
    return out


def inspect_person(world, minds, pid: str, last_turn: dict | None = None) -> dict | None:
    p = world.people.get(pid)
    if p is None:
        return None
    mind = minds.get(pid) if hasattr(minds, "get") else None
    last = last_turn or {}
    events = [e for e in last.get("events", []) if e.get("actor") == pid or pid in (e.get("involves") or [])]
    obs = (last.get("observations") or {}).get(pid)
    options = obs.get("options") if isinstance(obs, dict) else None
    out = {
        "id": pid, "name": p.name, "alive": p.alive, "turn": world.turn,
        "person": p.to_dict(),
        "extra": {k: _safe(v) for k, v in sorted(p.__dict__.items())
                  if k not in p.to_dict() and not k.startswith("_") and k not in ("inventory", "known_recipes")},
        "last_turn": last.get("turn"),
        "action": (last.get("actions") or {}).get(pid),
        "events": events,
        "observation": _safe({k: v for k, v in obs.items() if k != "options"}) if isinstance(obs, dict) else None,
        "options": [o if isinstance(o, dict) else _safe(o) for o in (options or [])][:60],
        "stats": {k: dict(v) for k, v in sorted(world.stats[pid].items()) if v.get("ok") or v.get("rejected")},
        "experience": dict(world.experience.get(pid, {}).most_common(20)) if pid in world.experience else {},
    }
    if mind is not None:
        try:
            out["mind"] = _safe(mind.state())
        except Exception as e:                      # a broken mind still shows the rest
            out["mind"] = {"error": str(e)}
        out["backend"] = backend_state(getattr(mind, "backend", None))
    return out
