"""Inherited looks (M22): cosmetic genes that drift neutrally, drawn on their own random streams.

Looks are kept apart from the behavioural genome on purpose:
- they never affect survival or behaviour, so they drift neutrally and how far apart two people look
  says how closely related they are (the way the neutral `hue` gene already works);
- they're drawn from random streams keyed by (world seed, person id), never `world.rng`, so adding
  them changes no run: every existing state hash is the same;
- they're not in `Person.to_dict()`, so they aren't part of the state hash either.

| gene        | range      | shown as                                                       |
| skin        | 0-1        | position on a skin-tone ramp (the skin swatch of the texture)  |
| hair_hue    | 0-1        | hair and beard hue                                             |
| hair_light  | 0-1        | hair and beard lightness (dark to fair)                        |
| height      | 0.88-1.12  | height of the body                                             |
| build       | 0.85-1.2   | width of the body (shown leaner for fast-living people)        |
| head        | 0-1        | which head (face, hair style, beard) from the character kit    |
"""
from __future__ import annotations

import hashlib
import random

LOOK_GENES: dict[str, tuple[float, float]] = {
    "skin": (0.0, 1.0), "hair_hue": (0.0, 1.0), "hair_light": (0.0, 1.0),
    "height": (0.88, 1.12), "build": (0.85, 1.2), "head": (0.0, 1.0),
}
CIRCULAR = {"hair_hue"}
FOUNDER_SPREAD = 0.08      # founders vary around their band's look by this fraction of each range
FOUNDER_NEW_HEAD = 0.4     # chance a founder has a different head from the band's usual one
MUTATION_RATE = 0.25
MUTATION_SIGMA = 0.06
HEAD_MUTATION = 0.03       # chance a child's head isn't either parent's


def stream(*key) -> random.Random:
    """A random generator for one purpose, fixed by its key and independent of world.rng."""
    digest = hashlib.sha256(":".join(str(k) for k in key).encode()).digest()
    return random.Random(int.from_bytes(digest[:8], "big"))


def clamp(looks: dict) -> dict:
    out = {}
    for g, (lo, hi) in LOOK_GENES.items():
        v = float(looks.get(g, (lo + hi) / 2))
        out[g] = round(v % 1.0 if g in CIRCULAR else max(lo, min(hi, v)), 4)
    return out


def band_look(seed, band: str = "band") -> dict:
    r = stream(seed, "looks", band)
    return clamp({g: r.uniform(lo, hi) for g, (lo, hi) in LOOK_GENES.items()})


def founder(seed, pid: str, band: dict) -> dict:
    r = stream(seed, "looks", pid)
    out = {}
    for g, (lo, hi) in LOOK_GENES.items():
        if g == "head":
            out[g] = r.random() if r.random() < FOUNDER_NEW_HEAD else band[g]
        else:
            out[g] = band[g] + r.gauss(0, FOUNDER_SPREAD * (hi - lo))
    return clamp(out)


def founders(spec: dict, seed) -> dict[str, dict]:
    """Looks for everyone in a world file: given ones are kept, the rest vary around their band's look
    (people without a "band" share one, so single-band worlds are unchanged)."""
    bands: dict = {}

    def look_of(b):
        if b not in bands:
            bands[b] = band_look(seed) if b is None else band_look(seed, f"band{b}")
        return bands[b]
    return {p["id"]: clamp(p["looks"]) if p.get("looks") else founder(seed, p["id"], look_of(p.get("band")))
            for p in spec.get("people", [])}


def child(a: dict | None, b: dict | None, seed, cid: str) -> dict:
    """Each gene from one parent, sometimes nudged; a head is a parent's, rarely a new one."""
    r = stream(seed, "looks", cid)
    a, b = clamp(a or {}), clamp(b or {})
    out = {}
    for g, (lo, hi) in LOOK_GENES.items():
        v = (a if r.random() < 0.5 else b)[g]
        if g == "head":
            if r.random() < HEAD_MUTATION:
                v = r.random()
        elif r.random() < MUTATION_RATE:
            v += r.gauss(0, MUTATION_SIGMA * (hi - lo))
        out[g] = v
    return clamp(out)


def shown(looks: dict, genome: dict | None = None) -> dict:
    """What the viewer draws: the looks, with build a little leaner for fast-living people
    (metabolism 0.6-1.6 gives x1.04 to x0.94), so selection on metabolism becomes visible."""
    out = clamp(looks)
    m = (genome or {}).get("metabolism", 1.0)
    out["build"] = round(out["build"] * (1.1 - 0.1 * m), 4)
    return out


def distance(a: dict, b: dict) -> float:
    """0 for identical looks, about 1 for very different ones."""
    a, b = clamp(a), clamp(b)
    total = 0.0
    for g, (lo, hi) in LOOK_GENES.items():
        if g == "head":
            continue
        d = abs(a[g] - b[g])
        if g in CIRCULAR:
            d = min(d, 1 - d)
        total += (d / (hi - lo)) ** 2
    total += 0.25 * (int(a["head"] * 7) != int(b["head"] * 7))
    return round((total / (len(LOOK_GENES) - 1 + 0.25)) ** 0.5, 4)


def kinship_report(people: dict, pairs: int = 400, seed=0) -> dict:
    """Mean look distance between parents and their children, between siblings, and between
    random unrelated living people. If looks track ancestry: parent-child < siblings-ish < unrelated."""
    living = {pid: p for pid, p in people.items() if p.alive and p.looks}
    pc, sib = [], []
    by_parents: dict = {}
    for p in living.values():
        for par in p.parents:
            q = people.get(par)
            if q is not None and q.looks:
                pc.append(distance(p.looks, q.looks))
        if p.parents:
            by_parents.setdefault(tuple(sorted(p.parents)), []).append(p)
    for kids in by_parents.values():
        for i in range(len(kids)):
            for j in range(i + 1, len(kids)):
                sib.append(distance(kids[i].looks, kids[j].looks))
    r = stream(seed, "kinship")
    ids = sorted(living)
    unrel = []
    for _ in range(pairs if len(ids) > 1 else 0):
        x, y = r.sample(ids, 2)
        px, py = living[x], living[y]
        if set(px.parents) & set(py.parents) or x in py.parents or y in px.parents:
            continue
        unrel.append(distance(px.looks, py.looks))
    mean = lambda v: round(sum(v) / len(v), 4) if v else None     # noqa: E731
    return {"parent_child": mean(pc), "siblings": mean(sib), "unrelated": mean(unrel),
            "pairs": {"parent_child": len(pc), "siblings": len(sib), "unrelated": len(unrel)}}
