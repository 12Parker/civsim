"""K3 of docs/creation-plan.md: art that changes how people feel and what they believe (--create worlds).

A work of art has a kind, a title, what it's about, a motif, and maybe a belief it carries:
- **placed** works (carving, figure, painting) stay on their tile; painting needs a pigment;
- **carried** works (jewellery) are items, "a:<id>", that can be given (a gift of art warms more than berries);
- **performed** works (song, story) need nothing; their maker `perform`s them for everyone within 2 tiles.

Whoever sees a placed work or hears a performance for the first time is moved (`art_seen`): they take in its
motif (styles spread and drift), and its belief waits for their nightly reflection, which may take it up. Each band
starts with motifs of its own; which motifs a band uses over time shows whose art reached whom.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from civsim.world.world import World

PLACED = {"carving": ("hard", "sturdy"), "figure": ("moldable", "hard", "sturdy"), "painting": ("pigment",)}
CARRIED = {"jewellery": ("glassy", "metal", "hard")}
PERFORMED = ("song", "story")
KINDS = tuple(PLACED) + tuple(CARRIED) + PERFORMED
MOTIFS = ("spiral", "sun", "moon", "deer", "wave", "hand", "eye", "star", "tree", "wolf", "fish", "mountain")
SEE_RANGE = 2
MAX_TEXT = 120


def enabled(world: "World") -> bool:
    return bool(world.spec.get("designs"))


def fade(world: "World", days: int, famous: int = 6) -> int:
    """L1/L6: in long runs, placed works older than `days` that fewer than `famous` people have seen weather
    away (the well-known ones last). Returns how many faded."""
    old = world.turn - days * world.day_length
    gone = [aid for aid, w in works(world).items() if w.get("pos") is not None and w["turn"] < old
            and len(w.get("seen_by", ())) < famous]
    # songs and stories (night of 16 Nov, found by the soak): ones nobody has performed for as long, that few heard,
    # are forgotten too (jewellery is carried, so it stays)
    gone += [aid for aid, w in works(world).items() if w.get("pos") is None and w.get("kind") in PERFORMED
             and max(w.get("turn", 0), w.get("performed", -1)) < old and len(w.get("seen_by", ())) < famous]
    for aid in gone:
        w = works(world).pop(aid)
        world.emit("art_faded", w["by"], {"work": aid, "title": w["title"], "pos": w["pos"]})
        for pid in w.get("seen_by", ()):                      # (and those who knew it no longer can perform it)
            p = getattr(world, "people", {}).get(pid)
            if p is not None:
                p.__dict__.get("art_known", set()).discard(aid)
    return len(gone)


def works(world: "World") -> dict:
    return world.__dict__.setdefault("artworks", {})


def band_motifs(band: int) -> list[str]:
    from civsim.mind.naming import _h
    h = _h("motif", band)
    picks, k = [], 0
    while len(picks) < 3:                                  # three different motifs per band
        m = MOTIFS[(h + 7 * k + (h >> (3 * (k % 8)))) % len(MOTIFS)]
        if m not in picks:
            picks.append(m)
        k += 1
    return picks


def motifs(world: "World", person) -> list[str]:
    from civsim.world import landmarks
    known = person.__dict__.setdefault("motifs", [])
    for m in band_motifs(landmarks.band(world, person.id)):
        if m not in known:
            known.append(m)
    return known


def validate_art(world: "World", person, params) -> str | None:
    if not enabled(world):
        return "this world has no art"
    kind = params.get("kind")
    if kind not in KINDS:
        return f"kind must be one of {', '.join(KINDS)}"
    for key in ("title", "about"):
        v = params.get(key)
        if not isinstance(v, str) or not v.strip() or len(v) > MAX_TEXT:
            return f"{key} must be 1-{MAX_TEXT} characters"
    if params.get("belief") is not None and (not isinstance(params["belief"], str) or len(params["belief"]) > 80):
        return "belief must be up to 80 characters"
    if params.get("motif") is not None and params["motif"] not in motifs(world, person):
        return "you can only use a motif you know"
    mats = params.get("materials") or {}
    if kind in PERFORMED:
        return None
    need = (PLACED.get(kind) or CARRIED.get(kind))
    if not isinstance(mats, dict) or not mats or not person.has_all(mats):
        return f"a {kind} needs materials you carry"
    if not any(q in world.properties_of(m) for m in mats for q in need):
        return f"a {kind} needs something {'/'.join(need)}"
    if kind in PLACED and any(a.get("pos") == list(person.pos) for a in works(world).values()):
        return "there is already a work of art here"
    return None


def apply_art(world: "World", person, params) -> None:
    from civsim.world import landmarks
    kind = params["kind"]
    n = max(len(works(world)) + 1, world.__dict__.get("_art_next", 0))    # (ids never reused once works fade)
    world.__dict__["_art_next"] = n + 1
    aid = f"a:{n}"
    mats = dict(params.get("materials") or {})
    person.remove_all(mats)
    motif = params.get("motif") or motifs(world, person)[0]
    w = {"id": aid, "kind": kind, "title": params["title"].strip(), "about": params["about"].strip(),
         "belief": (params.get("belief") or "").strip() or None, "motif": motif, "by": person.id,
         "band": landmarks.band(world, person.id), "turn": world.turn, "materials": mats,
         "pos": list(person.pos) if kind in PLACED else None, "seen_by": [person.id]}
    works(world)[aid] = w
    if kind in CARRIED:
        person.add(aid, 1)
    person.__dict__.setdefault("art_known", set()).add(aid)
    world.emit("art_made", person.id, {k: w[k] for k in ("id", "kind", "title", "about", "belief", "motif", "pos")})


def validate_perform(world, person, params) -> str | None:
    w = works(world).get(params.get("work"))
    if w is None or w["kind"] not in PERFORMED or w["id"] not in person.__dict__.get("art_known", set()):
        return "perform a song or story you know"
    return None


def apply_perform(world, person, params) -> None:
    w = works(world)[params["work"]]
    w["performed"] = world.turn                               # (a song still sung isn't forgotten)
    reach = SEE_RANGE
    if world.spec.get("works"):                               # G2: a tavern carries a performance further
        from civsim.world import works as building_works
        reach = max(reach, building_works.hall(world, person.pos))
    hearers = [q for q in world.living_ids() if q != person.id
               and world.distance(world.people[q].pos, person.pos) <= reach
               and world.people[q].__dict__.get("depth", 0) == person.__dict__.get("depth", 0)]
    world.emit("performed", person.id, {"work": w["id"], "kind": w["kind"], "title": w["title"]}, hearers)
    for q in hearers:
        _moved(world, world.people[q], w, performed_by=person.id)


def _moved(world, viewer, w, performed_by=None) -> None:
    """First sight (or hearing) of a work: its motif is learned, its belief heard, and the moment remembered."""
    if viewer.id in w["seen_by"]:
        return
    w["seen_by"].append(viewer.id)
    viewer.__dict__.setdefault("art_known", set()).add(w["id"])
    known = viewer.__dict__.setdefault("motifs", [])
    new_motif = w["motif"] not in known
    if new_motif:
        known.append(w["motif"])
    world.emit("art_seen", viewer.id, {"work": w["id"], "kind": w["kind"], "title": w["title"], "about": w["about"],
                                       "belief": w["belief"], "motif": w["motif"], "new_motif": new_motif,
                                       "by": w["by"], "performed_by": performed_by}, [w["by"]])


def tick(world: "World") -> None:
    """Who came upon a placed work this turn."""
    placed = [w for w in works(world).values() if w["pos"] is not None]
    if not placed:
        return
    for pid in world.living_ids():
        p = world.people[pid]
        if p.__dict__.get("depth", 0):
            continue
        for w in placed:
            if pid not in w["seen_by"] and world.distance(p.pos, tuple(w["pos"])) <= SEE_RANGE:
                _moved(world, p, w)


def view(world, person) -> dict:
    """What the person knows of art: their band's motifs and the works they've made, seen or heard."""
    known = person.__dict__.get("art_known", set())
    return {"motifs": list(motifs(world, person)),
            "works": {aid: {k: w[k] for k in ("kind", "title", "about", "motif", "by")}
                      for aid, w in sorted(works(world).items()) if aid in known}}
