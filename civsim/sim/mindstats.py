"""How human do the minds read? Measures from a run log (docs/mind-plan.md, section 6).

    python -m civsim.sim.mindstats runs/live-pair/run.jsonl

Per person: journal repetition (word-trigram overlap between consecutive entries), how specific their
beliefs are (naming a person, a resource, a place or a number), how much their beliefs overlap with
everyone else's, how varied their plans are, which projects they chose and how they ended, and how often
they kept their nightly resolve. Standard library only.
"""
from __future__ import annotations

import argparse
import json
import re
from collections import defaultdict
from itertools import combinations
from pathlib import Path

STOP = set("a an the and or of to in on for with is are be i my me we our it its that this they them their at as by"
           " from so but not no".split())


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z']+", text.lower())


def _trigrams(text: str) -> set:
    w = _words(text)
    return {tuple(w[i:i + 3]) for i in range(len(w) - 2)}


def _jaccard(a: set, b: set) -> float:
    return len(a & b) / len(a | b) if a | b else 0.0


def read(path: str | Path) -> dict:
    """Collect what each mind showed over the run."""
    out = {"people": {}, "names": {}, "resources": set(), "day_length": 10, "turns": 0}
    people = defaultdict(lambda: {"journals": {}, "beliefs": [], "plans": [], "projects": {}, "aspirations": [],
                                  "follow": None})
    from civsim.sim.log import read_lines
    for d in read_lines(path):
        if d.get("type") == "header":
            spec = d["world"]
            out["names"] = {p["id"]: p["name"] for p in spec.get("people", [])}
            out["resources"] = set(spec.get("resources", {}))
            out["day_length"] = int(spec.get("day_length", 10))
            continue
        if d.get("type") != "turn":
            continue
        out["turns"] = d["turn"]
        for e in d.get("events", []):
            if e.get("kind") == "born":
                out["names"][e["data"]["child"]] = e["data"]["name"]
        for pid, m in (d.get("minds") or {}).items():
            p = people[pid]
            j = m.get("journal")
            if j:
                p["journals"][j["day"]] = j["text"]
            if m.get("beliefs"):
                p["beliefs"] = list(m["beliefs"])
            plan = (m.get("debug") or {}).get("plan")
            if plan and (not p["plans"] or p["plans"][-1][1] != plan):
                p["plans"].append((d["turn"], plan))
            for pr in m.get("projects", []):
                p["projects"][pr["id"]] = pr
            a = m.get("aspiration")
            if a and (not p["aspirations"] or p["aspirations"][-1] != a):
                p["aspirations"].append(a)
            if m.get("follow_through"):
                p["follow"] = m["follow_through"]
    out["people"] = dict(people)
    return out


def specific(belief: str, names: set, resources: set) -> bool:
    w = set(_words(belief))
    return bool(w & names) or bool(w & resources) or bool(re.search(r"\d", belief))


def measure(run: dict) -> dict:
    names = {n.lower() for n in run["names"].values()}
    resources = {r.lower() for r in run["resources"]} | {r.lower().rstrip("s") for r in run["resources"]}
    days = max(1, run["turns"] // run["day_length"])
    report = {}
    for pid, p in sorted(run["people"].items()):
        entries = [p["journals"][k] for k in sorted(p["journals"])]
        reps = [_jaccard(_trigrams(a), _trigrams(b)) for a, b in zip(entries, entries[1:])]
        projects = list(p["projects"].values())
        report[pid] = {
            "name": run["names"].get(pid, pid),
            "journals": len(entries),
            "journal_repetition": round(sum(reps) / len(reps), 3) if reps else None,
            "beliefs": len(p["beliefs"]),
            "specific_beliefs": round(sum(specific(b, names, resources) for b in p["beliefs"]) / len(p["beliefs"]), 2)
            if p["beliefs"] else None,
            "distinct_plans_per_10_days": round(len({t for _, t in p["plans"]}) * 10 / days, 1),
            "projects": len(projects),
            "projects_done": sum(1 for x in projects if x["status"] == "done"),
            "projects_dropped": sum(1 for x in projects if x["status"] == "dropped"),
            "project_titles": [x["title"] for x in projects],
            "aspirations": p["aspirations"],
            "follow_through": p["follow"],
        }
    sets = {pid: set(w for b in p["beliefs"] for w in _words(b)) - STOP for pid, p in run["people"].items() if p["beliefs"]}
    pairs = [_jaccard(sets[a], sets[b]) for a, b in combinations(sorted(sets), 2)]
    return {"turns": run["turns"], "days": days, "people": report,
            "belief_overlap": round(sum(pairs) / len(pairs), 3) if pairs else None}


def main(argv=None):
    ap = argparse.ArgumentParser(description="How human do the minds read? Measures from a run log.")
    ap.add_argument("log")
    ap.add_argument("--json", action="store_true", help="print the report as JSON")
    args = ap.parse_args(argv)
    r = measure(read(args.log))
    if args.json:
        print(json.dumps(r, indent=1))
        return
    print(f"{r['turns']} turns, {r['days']} days; belief overlap between people: {r['belief_overlap']}")
    for pid, p in r["people"].items():
        ft = p["follow_through"]
        print(f"\n{p['name']} ({pid}): {p['journals']} journals, repetition {p['journal_repetition']}; "
              f"{p['beliefs']} beliefs, {p['specific_beliefs']} specific; "
              f"{p['distinct_plans_per_10_days']} distinct plans per 10 days")
        print(f"  projects: {p['projects']} ({p['projects_done']} done, {p['projects_dropped']} dropped) "
              f"{p['project_titles'][:6]}")
        if p["aspirations"]:
            print(f"  aspirations: {p['aspirations']}")
        if ft:
            print(f"  kept {ft['kept']} of {ft['judged']} resolves")


if __name__ == "__main__":
    main()
