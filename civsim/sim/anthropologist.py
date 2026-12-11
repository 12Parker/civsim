"""B4 of docs/research-ideas.md: an anthropologist's report on a finished run (after TerraLingua's AI Anthropologist).

It reads a run log and never touches the run, so nobody in the world can play to it. Four parts:

- **Communities.** A signed graph of who dealt with whom: talk, gifts, trades, lessons, apprentices, work
  orders, projects together and kin count for; declined offers and drive-offs count against. Label propagation
  (deterministic) finds communities. For each: members, which bands they come from, how much of their dealing
  stays inside, and rates per member-day of talk, gifts, trades, teaching and customs.
- **Lives.** Each person is tagged from what they did (trader, teacher, maker, builder, explorer, scholar, artist,
  leader, kin, loner, died young...). With `--model`, a local model also writes a one-line portrait of each life
  from those facts.
- **Written works.** Books, notices and customs are scored for novelty against everything written before them
  (word trigrams), and each is linked to the earlier work it most resembles (its likely parent) when they are
  close enough. Depth of those lineages beside novelty: TerraLingua's warning was that novelty alone is noise.
- **Wealth and skill (B9).** Goods held at the end against skill hours: a Gini coefficient and a rank correlation.

    python -m civsim.sim.anthropologist runs/x.jsonl.gz
    python -m civsim.sim.anthropologist runs/x.jsonl.gz --json runs/x_anthro.json
    python -m civsim.sim.anthropologist runs/x.jsonl.gz --model qwen2.5:7b-instruct      # with portraits
"""
from __future__ import annotations

import argparse
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

TIES = {"talked": 1.0, "gave": 2.0, "trade_completed": 2.0, "lesson": 1.5, "took_apprentice": 2.0,
        "order_filled": 1.5, "family_formed": 3.0, "ritual_joined": 1.0, "performed": 0.5, "told_places": 0.5,
        "trade_declined": -0.5, "custom_supported": 1.0}
KIN = 3.0
TAGS = {  # tag: (event kinds that count, how many make the tag)
    "trader": ({"trade_completed", "offer_made"}, 4), "teacher": ({"lesson", "took_apprentice"}, 2),
    "maker": ({"crafted", "made", "designed"}, 5), "builder": ({"built", "contributed", "project_stage"}, 3),
    "explorer": ({"landmark_seen", "landmark_visited", "named_place", "discovered", "summit"}, 6),
    "scholar": ({"wrote", "read", "studied", "learned_recipe"}, 4), "artist": ({"art_made", "performed", "painted"}, 2),
    "inventor": ({"invented", "improved"}, 1), "hunter": ({"hunted"}, 4), "farmer": ({"sowed", "field_grew"}, 3),
    "talker": ({"talked"}, 8), "leader": ({"leader_changed", "custom_proposed", "site_founded", "quest"}, 1),
    "guardian": ({"drove_off", "watched"}, 2), "mage": ({"spell_cast", "ritual_done", "attuned"}, 2),
}
TRIGRAM_PARENT = 0.18          # trigram overlap with an earlier work that makes it that work's likely parent


# ------------------------------------------------------------------ reading

def read(path: str | Path) -> dict:
    from civsim.sim.log import read_lines
    run = {"names": {}, "band": {}, "parents": {}, "events": [], "turns": 0, "day_length": 10, "last": None,
           "born": {}, "died": {}, "works": []}
    for d in read_lines(path):
        if d.get("type") == "header":
            spec = d["world"]
            run["day_length"] = int(spec.get("day_length") or (spec.get("clock") or {}).get("turns_per_day") or 10)
            for p in spec.get("people", []):
                run["names"][p["id"]] = p["name"]
                run["band"][p["id"]] = p.get("band", 0)
                run["born"][p["id"]] = 0
            continue
        if d.get("type") != "turn":
            continue
        run["turns"] = d["turn"]
        for e in d.get("events", []):
            k, data = e.get("kind"), e.get("data") or {}
            if k == "born":
                c = data.get("child")
                run["names"][c] = data.get("name", c)
                ps = [x for x in (data.get("parents") or [e.get("actor"), data.get("other")]) if x]
                run["parents"][c] = ps
                run["band"][c] = data.get("band", run["band"].get(ps[0]) if ps else None)
                run["born"][c] = d["turn"]
            elif k == "died":
                run["died"][e.get("actor")] = d["turn"]
            if k in ("wrote", "notice_posted", "custom_proposed") and (data.get("text") or data.get("title")):
                run["works"].append({"turn": d["turn"], "kind": k, "by": e.get("actor"),
                                     "title": data.get("title") or "", "text": data.get("text") or "",
                                     "id": data.get("id") or data.get("custom"), "replies_to": data.get("replies_to")})
            run["events"].append(e)
        if d.get("state"):
            run["last"] = d["state"]
            for p in d["state"].get("people", []):        # a log that starts mid-run (a resumed segment)
                if p["id"] not in run["names"]:
                    run["names"][p["id"]] = p.get("name", p["id"])
                    ps = [x for x in (p.get("parents") or []) if x]
                    if ps:
                        run["parents"].setdefault(p["id"], ps)
                    run["born"].setdefault(p["id"], p.get("born") or 0)
            for b in (d["state"].get("books") or {}).values() if isinstance(d["state"].get("books"), dict) else []:
                for w in run["works"]:                    # full texts: the event kept only the first 120 characters
                    if w["kind"] == "wrote" and w["id"] == b.get("id") and len(b.get("text", "")) > len(w["text"]):
                        w["text"] = b["text"]
    return run


# ------------------------------------------------------------------ communities

def graph(run: dict) -> dict[tuple[str, str], float]:
    g: dict[tuple[str, str], float] = defaultdict(float)
    for e in run["events"]:
        w = TIES.get(e.get("kind"))
        a = e.get("actor")
        if w is None or not a:
            continue
        for b in set(e.get("involves") or []) | ({(e.get("data") or {}).get("to")} - {None}):
            if b and b != a:
                g[tuple(sorted((a, b)))] += w
    for c, ps in run["parents"].items():
        for p in ps:
            if p and p != c:
                g[tuple(sorted((c, p)))] += KIN
    return dict(g)


def communities(people: list[str], g: dict, rounds: int = 20) -> dict[str, int]:
    """Label propagation on the positive ties, in a fixed order with ties to the smallest label: deterministic."""
    nb: dict[str, dict[str, float]] = defaultdict(dict)
    for (a, b), w in g.items():
        if w > 0:
            nb[a][b] = nb[b][a] = w
    label = {p: i for i, p in enumerate(sorted(people))}
    for _ in range(rounds):
        changed = False
        for p in sorted(people):
            if not nb[p]:
                continue
            score: dict[int, float] = defaultdict(float)
            for q, w in nb[p].items():
                score[label[q]] += w
            best = min(score, key=lambda lab: (-score[lab], lab))
            if score[best] > score.get(label[p], 0.0) and best != label[p]:
                label[p], changed = best, True
        if not changed:
            break
    order = {lab: i for i, lab in enumerate(sorted(set(label.values()), key=lambda lab: (-list(label.values()).count(lab), lab)))}
    return {p: order[lab] for p, lab in label.items()}


def community_report(run: dict, g: dict, comm: dict) -> list[dict]:
    days = max(1.0, run["turns"] / max(1, run["day_length"]))
    groups: dict[int, list[str]] = defaultdict(list)
    for p, c in comm.items():
        groups[c].append(p)
    kinds = Counter()
    per: dict[int, Counter] = defaultdict(Counter)
    for e in run["events"]:
        a = e.get("actor")
        if a in comm:
            per[comm[a]][e.get("kind")] += 1
            kinds[e.get("kind")] += 1
    out = []
    for c, members in sorted(groups.items()):
        if len(members) < 2:
            continue
        inside = sum(w for (a, b), w in g.items() if w > 0 and comm.get(a) == c and comm.get(b) == c)
        touching = sum(w for (a, b), w in g.items() if w > 0 and c in (comm.get(a), comm.get(b)))
        k = per[c]
        md = len(members) * days
        out.append({"id": c, "size": len(members), "members": sorted(run["names"].get(m, m) for m in members),
                    "bands": dict(Counter("?" if run["band"].get(m) is None else run["band"][m] for m in members)),
                    "inside": round(inside / touching, 2) if touching else 0.0,
                    "per_member_day": {name: round(sum(k[x] for x in ks) / md, 3) for name, ks in (
                        ("talk", ("talked",)), ("gifts", ("gave",)), ("trades", ("trade_completed",)),
                        ("teaching", ("lesson", "took_apprentice")), ("customs", ("custom_proposed", "custom_supported")),
                        ("writing", ("wrote", "notice_posted")), ("declined", ("trade_declined",)))}})
    return out


# ------------------------------------------------------------------ lives

def lives(run: dict) -> dict[str, dict]:
    did: dict[str, Counter] = defaultdict(Counter)
    ties: dict[str, set] = defaultdict(set)
    for e in run["events"]:
        a = e.get("actor")
        if not a:
            continue
        did[a][e.get("kind")] += 1
        if e.get("kind") in TIES:
            ties[a] |= set(e.get("involves") or [])
    out = {}
    life_turns = 30 * run["day_length"]
    for pid, name in run["names"].items():
        k = did[pid]
        tags = [t for t, (ks, n) in TAGS.items() if sum(k[x] for x in ks) >= n]
        if pid in run["died"] and run["died"][pid] - run["born"].get(pid, 0) < life_turns and run["born"].get(pid):
            tags.append("died young")
        if not ties[pid] and run["turns"] > run["day_length"]:
            tags.append("loner")
        if sum(1 for c, ps in run["parents"].items() if pid in ps) >= 2:
            tags.append("parent")
        out[pid] = {"name": name, "tags": tags, "band": run["band"].get(pid),
                    "facts": {x: n for x, n in k.most_common() if x not in ("moved", "rested", "activity_started",
                                                                          "activity_ended", "climbed", "soaked")}}
    return out


def portraits(people: dict, client, limit: int = 40) -> None:
    """--model: one line about each life from its facts (no world access; the report is read, not acted on)."""
    for pid, p in list(people.items())[:limit]:
        facts = ", ".join(f"{k} {n}" for k, n in list(p["facts"].items())[:18]) or "little"
        try:
            r = client.complete_json(
                "You are an anthropologist summing up one person's life in a simulated society from a tally of what "
                "they did. Be specific and plain. Reply with JSON.",
                f"{p['name']} (tags: {', '.join(p['tags']) or 'none'}). What they did: {facts}.\n"
                'Reply {"portrait": one sentence about this life, "role": two or three words for their place in the '
                'society}.', {"type": "object", "properties": {"portrait": {"type": "string"}, "role": {"type": "string"}},
                              "required": ["portrait", "role"]}, max_tokens=120)
            p["portrait"], p["role"] = str(r.get("portrait", ""))[:240], str(r.get("role", ""))[:40]
        except Exception as e:                         # noqa: BLE001 - a portrait is a nicety
            p["portrait_error"] = str(e)[:80]


# ------------------------------------------------------------------ written works

def _tri(text: str) -> set:
    w = re.findall(r"[a-z']+", text.lower())
    return {tuple(w[i:i + 3]) for i in range(len(w) - 2)}


def works(run: dict) -> dict:
    items = sorted(run["works"], key=lambda w: w["turn"])
    seen: list[tuple[int, set]] = []
    depth: list[int] = []
    for i, w in enumerate(items):
        t = _tri(w["title"] + " " + w["text"])
        best, parent = 0.0, None
        for j, u in seen:
            sim = len(t & u) / len(t | u) if t and u else 0.0
            if sim > best:
                best, parent = sim, j
        if w.get("replies_to"):                             # a notice that answers another names its parent
            parent = next((j for j in range(i) if items[j].get("id") == w["replies_to"]), parent)
            best = max(best, TRIGRAM_PARENT)
        w["novelty"] = round(1.0 - best, 2)
        w["parent"] = parent if best >= TRIGRAM_PARENT else None
        depth.append(depth[w["parent"]] + 1 if w["parent"] is not None else 0)
        seen.append((i, t))
    by_kind = Counter(w["kind"] for w in items)
    return {"count": len(items), "by_kind": dict(by_kind),
            "novelty_mean": round(sum(w["novelty"] for w in items) / len(items), 2) if items else 0.0,
            "with_parent": sum(1 for w in items if w["parent"] is not None),
            "max_depth": max(depth) if depth else 0,
            "hubs": [{"title": items[j]["title"] or items[j]["text"][:50], "children": n}
                     for j, n in Counter(w["parent"] for w in items if w["parent"] is not None).most_common(3)]}


# ------------------------------------------------------------------ wealth and skill (B9)

def gini(xs: list[float]) -> float:
    xs = sorted(x for x in xs if x >= 0)
    n, s = len(xs), sum(xs)
    if n < 2 or s == 0:
        return 0.0
    return round(sum((2 * i - n - 1) * x for i, x in enumerate(xs, 1)) / (n * s), 3)


def _ranks(xs: list[float]) -> list[float]:
    order = sorted(range(len(xs)), key=lambda i: xs[i])
    r = [0.0] * len(xs)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and xs[order[j + 1]] == xs[order[i]]:
            j += 1
        for k in range(i, j + 1):
            r[order[k]] = (i + j) / 2
        i = j + 1
    return r


def spearman(a: list[float], b: list[float]) -> float | None:
    if len(a) < 3:
        return None
    ra, rb = _ranks(a), _ranks(b)
    ma, mb = sum(ra) / len(ra), sum(rb) / len(rb)
    cov = sum((x - ma) * (y - mb) for x, y in zip(ra, rb))
    va, vb = sum((x - ma) ** 2 for x in ra), sum((y - mb) ** 2 for y in rb)
    return round(cov / (va * vb) ** 0.5, 3) if va and vb else None


def wealth(run: dict) -> dict:
    people = [p for p in (run["last"] or {}).get("people", []) if p.get("alive", True)]
    goods = [float(sum((p.get("inventory") or {}).values())) for p in people]
    skill = [float(sum((p.get("skills") or {}).values())) for p in people]
    return {"people": len(people), "gini_goods": gini(goods), "skill_goods_rho": spearman(skill, goods),
            "has_skills": any(skill)}


# ------------------------------------------------------------------ the report

def analyse(path: str | Path, client=None) -> dict:
    run = read(path)
    g = graph(run)
    people = sorted(set(run["names"]) | {x for pair in g for x in pair})
    comm = communities(people, g)
    rep = {"turns": run["turns"], "days": round(run["turns"] / max(1, run["day_length"]), 1), "people": len(people),
           "ties": len(g), "communities": community_report(run, g, comm), "lives": lives(run),
           "works": works(run), "wealth": wealth(run)}
    rep["tags"] = dict(Counter(t for p in rep["lives"].values() for t in p["tags"]).most_common())
    if client is not None:
        portraits(rep["lives"], client)
    return rep


def text(rep: dict) -> str:
    out = [f"{rep['people']} people over {rep['days']} days; {rep['ties']} ties between pairs.", ""]
    out.append(f"Communities ({len(rep['communities'])} of 2+):")
    for c in rep["communities"]:
        pm = ", ".join(f"{k} {v:g}" for k, v in c["per_member_day"].items() if v)
        bands = ", ".join(f"band {b}: {n}" for b, n in sorted(c["bands"].items(), key=lambda x: str(x[0])))
        out.append(f"  #{c['id']}: {c['size']} ({bands}); {c['inside']:.0%} of their dealing stays inside; "
                   f"per member-day: {pm or 'nothing'}")
        out.append(f"      {', '.join(c['members'][:12])}{' ...' if len(c['members']) > 12 else ''}")
    out += ["", "Lives: " + ", ".join(f"{t} {n}" for t, n in rep["tags"].items())]
    for p in list(rep["lives"].values())[:30]:
        if p.get("portrait"):
            out.append(f"  {p['name']} ({p.get('role', '')}): {p['portrait']}")
    w = rep["works"]
    out += ["", f"Written works: {w['count']} ({', '.join(f'{k} {n}' for k, n in w['by_kind'].items()) or 'none'}); "
                f"mean novelty {w['novelty_mean']}; {w['with_parent']} follow an earlier work; deepest lineage "
                f"{w['max_depth']}"]
    for h in w["hubs"]:
        out.append(f"  hub: \"{h['title']}\" ({h['children']} followers)")
    wl = rep["wealth"]
    rho = "n/a" if wl["skill_goods_rho"] is None else wl["skill_goods_rho"]
    out += ["", f"Wealth: goods Gini {wl['gini_goods']} over {wl['people']} living; skill hours vs goods, "
                f"rank correlation {rho}" + ("" if wl["has_skills"] else " (no skills in this world)")]
    return "\n".join(out)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("log")
    ap.add_argument("--json")
    ap.add_argument("--model", help="a local model for one-line portraits of each life")
    ap.add_argument("--url")
    a = ap.parse_args(argv)
    client = None
    if a.model:
        from civsim.mind.llm.local import LocalChoiceClient
        client = LocalChoiceClient(a.model, a.url, think=False)
    rep = analyse(a.log, client)
    print(text(rep))
    if a.json:
        Path(a.json).write_text(json.dumps(rep, indent=1, default=list))


if __name__ == "__main__":
    main()
