"""Writing and libraries (geo worlds; asked for by the people of the realms run).

- **write {title, text, kind, teaches?}:** set down your thoughts on something you carry: 2 reeds (or 2 fiber) and an
  ink (berries, ochre or charcoal). Kinds: journal, history, poem, manual. A manual can name a recipe you know
  (`teaches`): whoever reads it learns it, so what a people knows can outlive the people who knew it.
  A map (worlds with landmarks) holds up to 12 places its maker has seen, the most wondrous first, with their names:
  whoever reads it knows of them (unseen), as if told, and may go and look.
  The book is an item ("b:<n>") you carry, give, or put in a library.
- **read {book}:** a book you carry, or one shelved in a library within 1 tile. You take in its words (they wait for
  your reflection, like art), and a manual teaches you its recipe.
- **shelve {book}:** at a library (within 1 tile), put a book you carry on its shelves, for everyone.
- **A library** is a building (discovered after writing twice); it holds any number of books.

The world keeps every book (`books`) and what each library holds (`libraries`); both are in snapshots.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from civsim.world.world import World

KINDS = ("journal", "history", "poem", "manual", "map")
MAP_PLACES = 12              # a map shows up to this many of the places its maker has seen
PAPER = ("reeds", "fiber")
INKS = ("berries", "ochre", "charcoal")
MAX_TITLE, MAX_TEXT = 60, 400
LIBRARY_RANGE = 1


def enabled(world: "World") -> bool:
    return bool(world.spec.get("writing"))


def books(world: "World") -> dict:
    return world.__dict__.setdefault("books", {})


def libraries(world: "World") -> dict:
    """{building id: [book ids]}."""
    return world.__dict__.setdefault("libraries", {})


def library_near(world: "World", pos):
    for b in sorted(world.buildings.values(), key=lambda b: b.id):
        lib = b.type == "library" or (world.recipes.get(b.type) is not None and world.recipes[b.type].effects.get("library"))
        if lib and not b.burning and world.distance(b.pos, tuple(pos)) <= LIBRARY_RANGE:   # (a printing press too)
            return b
    return None


def _materials(person) -> dict | None:
    paper = next((p for p in PAPER if person.count(p) >= 2), None)
    ink = next((i for i in INKS if person.count(i) >= 1), None)
    return {paper: 2, ink: 1} if paper and ink else None


# ---------------------------------------------------------------- actions

def validate_write(world, person, params) -> str | None:
    if world.spec.get("tech") and "writing" in world.recipes and "writing" not in person.known_recipes:
        return "you'd need to know writing first"
    if not enabled(world):
        return "there is no writing in this world"
    for key, cap in (("title", MAX_TITLE), ("text", MAX_TEXT)):
        v = params.get(key)
        if not isinstance(v, str) or not v.strip() or len(v) > cap:
            return f"{key} must be 1-{cap} characters"
    kind = params.get("kind", "journal")
    if kind not in KINDS:
        return f"kind must be one of {', '.join(KINDS)}"
    teaches = params.get("teaches")
    if teaches is not None:
        if kind != "manual":
            return "only a manual teaches a recipe"
        if teaches not in person.known_recipes:
            return f"you can only write down what you know how to make ({teaches} isn't one)"
    if kind == "map" and not _seen_places(world, person):
        return "draw a map of places you have seen (you haven't seen any remarkable place yet)"
    if _materials(person) is None:
        return "you need 2 reeds (or fiber) to write on and an ink (berries, ochre or charcoal)"
    return None


def _seen_places(world, person) -> list[str]:
    if not world.spec.get("landmarks"):
        return []
    from civsim.world import landmarks
    lms = landmarks.by_id(world)
    seen = [lid for lid, e in landmarks.places(person).items() if e.get("seen") and lid in lms]
    return sorted(seen, key=lambda lid: (-lms[lid].get("wonder", 0), lid))[:MAP_PLACES]


def apply_write(world, person, params) -> None:
    person.remove_all(_materials(person))
    bid = f"b:{len(books(world)) + 1}"
    b = {"id": bid, "title": params["title"].strip(), "text": params["text"].strip(),
         "kind": params.get("kind", "journal"), "teaches": params.get("teaches"), "by": person.id,
         "turn": world.turn, "readers": [], "where": None}
    if b["kind"] == "map":
        from civsim.world import landmarks
        mine = landmarks.places(person)
        b["places"] = [{"landmark": lid, "name": mine[lid].get("name")} for lid in _seen_places(world, person)]
    books(world)[bid] = b
    person.add(bid, 1)
    world.emit("wrote", person.id, {k: b[k] for k in ("id", "title", "kind", "teaches")} | {"text": b["text"][:120]})


def validate_read(world, person, params) -> str | None:
    if not enabled(world):
        return "there is no writing in this world"
    bid = params.get("book")
    b = books(world).get(bid)
    if b is None:
        return "no such book"
    if person.count(bid) <= 0:
        lib = library_near(world, person.pos)
        if lib is None or bid not in libraries(world).get(lib.id, []):
            return "read a book you carry, or one in a library next to you"
    return None


def apply_read(world, person, params) -> None:
    b = books(world)[params["book"]]
    first = person.id not in b["readers"]
    if first:
        b["readers"].append(person.id)
    learned = None
    if b["teaches"] and b["teaches"] not in person.known_recipes and b["teaches"] in world.recipes:
        from civsim.world import tech
        if tech.teachable(world, person, b["teaches"]):   # T3: an idea only if you know what it builds on
            person.known_recipes.add(b["teaches"])
            learned = b["teaches"]
        elif world.spec.get("clock") and b["teaches"] in tech.ideas(world):   # R2: insight toward it, for later
            ins = tech.insight(person)
            need = tech.cost(world, person.id, tech.ideas(world)[b["teaches"]])
            ins[b["teaches"]] = round(min(need, ins.get(b["teaches"], 0) + 1.5 * tech.study_rate(world, person, b["teaches"])), 2)
    charted = []
    if b.get("places"):                               # a map: its places become known to the reader (unseen)
        from civsim.world import landmarks
        theirs = landmarks.places(person)
        for pl in b["places"]:
            if pl["landmark"] not in theirs:
                theirs[pl["landmark"]] = {"seen": False, "from": b["by"], "name": pl.get("name")}
                charted.append(pl["landmark"])
    world.emit("read", person.id, {"book": b["id"], "title": b["title"], "kind": b["kind"], "by": b["by"],
                                   "text": b["text"], "learned": learned, "first": first,
                                   **({"charted": charted} if charted else {})},
               [b["by"]] if b["by"] in world.people and b["by"] != person.id else [])


def validate_shelve(world, person, params) -> str | None:
    if not enabled(world):
        return "there is no writing in this world"
    bid = params.get("book")
    if bid not in books(world) or person.count(bid) <= 0:
        return "shelve a book you carry"
    if library_near(world, person.pos) is None:
        return "there's no library here"
    return None


def apply_shelve(world, person, params) -> None:
    bid = params["book"]
    lib = library_near(world, person.pos)
    person.remove(bid, 1)
    shelf = libraries(world).setdefault(lib.id, [])
    if bid not in shelf:
        shelf.append(bid)
    books(world)[bid]["where"] = lib.id
    world.emit("shelved", person.id, {"book": bid, "title": books(world)[bid]["title"], "library": lib.id,
                                      "books": len(shelf)})


# ---------------------------------------------------------------- for minds and viewers

def view(world, person) -> dict:
    """What a person can read: the books they carry, and the shelves of a library they stand by."""
    bs = books(world)
    carried = sorted(k for k, n in person.inventory.items() if n and k in bs)
    out = {"carried": {k: _brief(bs[k]) for k in carried}}
    lib = library_near(world, person.pos)
    if lib is not None:
        out["library"] = {k: _brief(bs[k]) for k in libraries(world).get(lib.id, []) if k in bs}
    return out


def _brief(b) -> dict:
    return {"title": b["title"], "kind": b["kind"], "by": b["by"], **({"teaches": b["teaches"]} if b["teaches"] else {})}


def snapshot(world) -> dict:
    return {"books": {k: dict(v, readers=list(v["readers"])) for k, v in sorted(books(world).items())},
            "libraries": {k: list(v) for k, v in sorted(libraries(world).items())}}
