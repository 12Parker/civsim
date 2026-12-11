"""How many LLM minds can this machine run? (S1 of docs/llm-scale-plan.md)

    python -m civsim.sim.llmbench --world worlds/realm.json --people 8 \\
        --models qwen2.5:7b-instruct,qwen2.5:3b-instruct --concurrency 1,2,4

Captures real prompts (plans and nightly reflections) from people on the given world after a stretch of
rule-bot play, then sends them to a local Ollama server exactly as planner minds do (same system text, JSON
schema and token limits), at each level of concurrency. Reports seconds per call, requests per minute,
tokens per call, how fast prompts are read and replies written, and how many replies were usable.

Parallel requests only help if the server is started with room for them, e.g. OLLAMA_NUM_PARALLEL=4.
Standard library only.
"""
from __future__ import annotations

import argparse
import json
import statistics
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from civsim.mind.llm.plan_prompt import (JOURNAL_SCHEMA, JOURNAL_SYSTEM, PLAN_SCHEMA, build_journal_prompt, plan_schema, plan_system,
                                         build_plan_prompt, normalize_steps, read_journal)
from civsim.mind.llm.local import parse_reply

TOKENS = {"plan": 400, "journal": 800}


def capture(world_path: str, people: int, turns: int, seed: int) -> list[dict]:
    """Plan and reflection prompts from `people` living people after `turns` turns of rule-bot play."""
    from civsim.sim.runner import build_minds, step
    from civsim.world.world import World
    w = World.from_file(world_path, seed=seed)
    minds = build_minds(w, "rule")
    for _ in range(turns):
        step(w, minds)
    living = sorted(w.living_ids())
    chosen = living[:: max(1, len(living) // people)][:people]
    out = []
    for pid in chosen:
        m, obs = minds[pid], w.observe(pid)
        reason = ""
        if obs["world"].get("time") and obs["self"].get("routine"):       # B5: a real day's morning plan
            reason = (f"A new day begins ({obs['world']['time']['clock']}). Plan your morning: 2 to 4 steps, each with "
                      f"\"hours\" (they add up to about {obs['self']['routine']['work_hours'] / 2:g} hours of work).")
        out.append({"pid": pid, "kind": "plan", "system": plan_system(obs), "user": build_plan_prompt(obs, m, reason=reason),
                    "schema": plan_schema(obs) if PLAIN_SCHEMA[0] is False else PLAN_SCHEMA, "known": sorted(set(obs["catalog"]["resources"]) | set(obs["catalog"]["recipes"]))})
        out.append({"pid": pid, "kind": "journal", "system": JOURNAL_SYSTEM, "user": build_journal_prompt(obs, m),
                    "schema": JOURNAL_SCHEMA})
    return out


def capture_checkpoint(path: str, model: str = "qwen2.5:7b-instruct") -> list[dict]:
    """Plan and reflection prompts from the model-minded people in a live checkpoint (full inner lives)."""
    from civsim.sim import checkpoint as C
    from civsim.sim.runner import LLMOptions
    w, minds, *_ = C.load(path, LLMOptions(local_model=model))
    out = []
    for pid, m in sorted(minds.items()):
        if not w.people[pid].alive or not hasattr(m.backend, "day_plans"):
            continue
        obs = w.observe(pid)
        m.perceive(obs)
        out.append({"pid": pid, "kind": "plan", "system": plan_system(obs), "user": build_plan_prompt(obs, m), "schema": plan_schema(obs) if PLAIN_SCHEMA[0] is False else PLAN_SCHEMA})
        out.append({"pid": pid, "kind": "journal", "system": JOURNAL_SYSTEM, "user": build_journal_prompt(obs, m),
                    "schema": JOURNAL_SCHEMA})
    return out


THINK: dict = {"think": None}      # B2: "think": False/True sent with every request when set (--think)
REPLIES: list = []                 # B5: what came back, for reading (--replies)


PLAIN_SCHEMA = [False]     # --plain-schema: the plan schema from before hours were required (for comparison)


def ask(url: str, model: str, p: dict, timeout: float = 600) -> dict:
    body = {"model": model, "stream": False, "format": p["schema"],
            "messages": [{"role": "system", "content": p["system"]}, {"role": "user", "content": p["user"]}],
            "options": {"temperature": 0.7, "num_predict": TOKENS[p["kind"]]}}
    if THINK["think"] is not None:
        body["think"] = THINK["think"]
    req = urllib.request.Request(url + "/api/chat", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            r = json.loads(resp.read())
    except Exception as e:                                   # noqa: BLE001 - a failed call is a result too
        if hasattr(e, "read"):                               # an HTTP error: the server's own words say why
            try:
                e = RuntimeError(f"{e} {e.read().decode(errors='replace')[:200]}")
            except Exception:                                # noqa: BLE001
                pass
        if ("think" in body and "think" in str(e).lower()) or "structured output" in str(e).lower() \
                or ("think" in body and "400" in str(e)):        # no thinking, or no constrained JSON: ask plainly
            if "structured output" in str(e).lower():
                body.pop("format", None)                     # (keep "think": dropping it lets the model think)
            else:
                body.pop("think", None)
            try:
                req = urllib.request.Request(url + "/api/chat", data=json.dumps(body).encode(),
                                             headers={"Content-Type": "application/json"})
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    r = json.loads(resp.read())
            except Exception as e2:                          # noqa: BLE001
                return {"kind": p["kind"], "ok": False, "error": str(e2)[:200], "seconds": time.time() - t0}
        else:
            return {"kind": p["kind"], "ok": False, "error": str(e)[:200], "seconds": time.time() - t0}
    content = (r.get("message") or {}).get("content") or ""
    if r.get("error") or not content.strip():                # an empty answer (a model that couldn't load) is a failure
        return {"kind": p["kind"], "ok": False, "seconds": time.time() - t0,
                "error": str(r.get("error") or f"empty reply ({r.get('done_reason')})")[:200]}
    usable, steps, hours, unknown = False, 0, 0, 0
    try:
        reply = parse_reply(r["message"]["content"])
        if p["kind"] == "plan":
            st = normalize_steps(reply.get("steps"), {})[0]
            usable, steps = bool(st), len(st)
            hours = sum(1 for s in st if s.get("hours"))
            known = set(p.get("known") or ())
            unknown = sum(1 for s in st for f in ("resource", "item", "building") if known and s.get(f)
                          and str(s[f]).lower().replace(" ", "_") not in known)    # B4: things that don't exist here
        else:
            usable = bool(read_journal(reply))
        REPLIES.append({"model": model, "kind": p["kind"], "pid": p.get("pid"), "reply": reply})
    except Exception:                                         # noqa: BLE001
        pass
    ns = 1e9
    return {"kind": p["kind"], "ok": True, "usable": usable, "seconds": time.time() - t0,
            "steps": steps, "hours_steps": hours, "unknown": unknown,
            "prompt_tokens": r.get("prompt_eval_count", 0), "output_tokens": r.get("eval_count", 0),
            "prompt_seconds": r.get("prompt_eval_duration", 0) / ns, "output_seconds": r.get("eval_duration", 0) / ns,
            "load_seconds": r.get("load_duration", 0) / ns}


def bench(url: str, model: str, prompts: list[dict], concurrency: int, fresh: bool = True) -> dict:
    """fresh: start every prompt with a line no earlier request had, so the server can't reuse prompts it has
    already read (real minds send new prompts every time; replaying the same ones would flatter the numbers)."""
    import uuid
    if fresh:
        tag = uuid.uuid4().hex[:12]
        prompts = [{**p, "user": f"(Request {tag}-{i}.)\n" + p["user"]} for i, p in enumerate(prompts)]
    ask(url, model, {**prompts[0], "user": "(warm-up)\n" + prompts[0]["user"]})   # load the model before timing
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        results = list(pool.map(lambda p: ask(url, model, p), prompts))
    wall = time.time() - t0
    ok = [r for r in results if r["ok"]]

    def mean(key, kind=None):
        xs = [r[key] for r in ok if kind is None or r["kind"] == kind]
        return round(statistics.mean(xs), 2) if xs else None

    def rate(tok, sec):
        t, s = sum(r[tok] for r in ok), sum(r[sec] for r in ok)
        return round(t / s, 1) if s else None
    return {"model": model, "concurrency": concurrency, "requests": len(prompts), "failed": len(prompts) - len(ok),
            "first_error": next((r.get("error") for r in results if not r["ok"]), None),
            "usable": sum(1 for r in ok if r["usable"]), "wall_seconds": round(wall, 1),
            "usable_by_kind": {k: f'{sum(1 for r in ok if r["kind"] == k and r["usable"])}/{sum(1 for r in results if r["kind"] == k)}'
                               for k in ("plan", "journal")},
            "hit_token_limit": {k: sum(1 for r in ok if r["kind"] == k and r.get("output_tokens", 0) >= TOKENS[k])
                                for k in ("plan", "journal")},
            "steps_with_hours": f'{sum(r.get("hours_steps", 0) for r in ok)}/{sum(r.get("steps", 0) for r in ok)}',
            "unknown_names": sum(r.get("unknown", 0) for r in ok),
            "requests_per_minute": round(len(prompts) * 60 / wall, 2),
            "model_seconds_per_request": round(wall / len(prompts), 2),
            "latency": {"plan": mean("seconds", "plan"), "journal": mean("seconds", "journal")},
            "prompt_tokens": {"plan": mean("prompt_tokens", "plan"), "journal": mean("prompt_tokens", "journal")},
            "output_tokens": {"plan": mean("output_tokens", "plan"), "journal": mean("output_tokens", "journal")},
            "prompt_tokens_per_second": rate("prompt_tokens", "prompt_seconds"),
            "output_tokens_per_second": rate("output_tokens", "output_seconds")}


def main(argv=None):
    ap = argparse.ArgumentParser(description="Measure how many LLM minds a local model server can run.")
    ap.add_argument("--world", default="worlds/realm.json")
    ap.add_argument("--people", type=int, default=8)
    ap.add_argument("--turns", type=int, default=120, help="rule-bot turns before capturing prompts")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--models", default="qwen2.5:7b-instruct")
    ap.add_argument("--concurrency", default="1,2,4")
    ap.add_argument("--kinds", default="plan,journal")
    ap.add_argument("--url", default="http://127.0.0.1:11434")
    ap.add_argument("--checkpoint", action="append", default=[],
                    help="also use prompts from the model-minded people in this live checkpoint (repeatable)")
    ap.add_argument("--reuse", action="store_true", help="send the same prompts every run (lets the server reuse them)")
    ap.add_argument("--out", help="write the results as JSON here")
    ap.add_argument("--think", choices=["off", "on"], default=None, help="B2: send think false/true (Qwen3 and later)")
    ap.add_argument("--plain-schema", action="store_true", help="the plan schema without required hours (to compare)")
    ap.add_argument("--replies", default=None, help="B5: write every reply here (JSON lines) for reading")
    args = ap.parse_args(argv)
    THINK["think"] = {"off": False, "on": True}.get(args.think)
    PLAIN_SCHEMA[0] = args.plain_schema
    kinds = set(args.kinds.split(","))
    prompts = [p for p in capture(args.world, args.people, args.turns, args.seed) if p["kind"] in kinds]
    for ck in args.checkpoint:
        prompts += [p for p in capture_checkpoint(ck) if p["kind"] in kinds]
    sizes = {k: [len(p["user"]) // 4 for p in prompts if p["kind"] == k] for k in kinds}
    print(f"{len(prompts)} prompts ({args.people} people on {args.world} after {args.turns} turns"
          + (f", plus {len(args.checkpoint)} checkpoint(s)" if args.checkpoint else "") + "); about "
          + ", ".join(f"{k} {sum(v) // max(1, len(v))} tokens" for k, v in sizes.items()))
    rows = []
    for model in args.models.split(","):
        for c in (int(x) for x in args.concurrency.split(",")):
            r = bench(args.url, model, prompts, c, fresh=not args.reuse)
            rows.append(r)
            print(f"{model} x{c}: {r['model_seconds_per_request']} s/request ({r['requests_per_minute']}/min); "
                  f"latency plan {r['latency']['plan']} s, journal {r['latency']['journal']} s; "
                  f"prompt {r['prompt_tokens']} tok at {r['prompt_tokens_per_second']}/s; "
                  f"output {r['output_tokens']} tok at {r['output_tokens_per_second']}/s; "
                  f"usable {r['usable']}/{r['requests']} {r['usable_by_kind']}, at the token limit {r['hit_token_limit']}, "
                  f"failed {r['failed']}" + (f" ({r['first_error']})" if r.get("first_error") else "") + f"; steps with hours {r['steps_with_hours']}, unknown names {r['unknown_names']}",
                  flush=True)
    if args.out:
        Path(args.out).write_text(json.dumps({"world": args.world, "people": args.people, "rows": rows}, indent=1))
    if args.replies:
        Path(args.replies).write_text("".join(json.dumps(r) + "\n" for r in REPLIES))


if __name__ == "__main__":
    main()
