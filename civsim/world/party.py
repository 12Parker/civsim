"""H1-H2 of docs/next-plan.md: a band of heroes.

A party of 3-5 adventurers arrives in a running world by god mode (`{"do": "party"}`), each with a role and their
own mind (whatever backend the run uses: on a model run each is a model mind, and the attention model always gives
them a voice). They are a people of their own (a band and an entry in `peoples`), they keep a shared quest log
(`quest` action: set the party's quest, or close it with what came of it), and they travel together: the leader
leads, the others keep near unless their own plan takes them off. They have free rein: every verb the world has.

State: world.__dict__["party"] = {name, band, members, roles, leader, quest, log}.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from civsim.body.person import Person
from civsim.evo import genome as G
from civsim.evo import looks as L

if TYPE_CHECKING:
    from civsim.world.world import World

ROLES = {   # role -> traits (genes through trait words), things to carry if the world has them, what they know
    "warrior": {"traits": ["bold", "industrious", "tireless"], "words": "sword-arm of the party, first into danger",
                "carry": ("iron_sword", "bronze_sword", "spear", "bow", "shield"), "knows": ("spear", "stone_axe")},
    "scout": {"traits": ["curious", "bold", "tireless"], "words": "pathfinder: goes ahead, finds the way and the far places",
              "carry": ("bow", "rope", "torch", "climbing_gear"), "knows": ("rope", "torch", "raft")},
    "scholar": {"traits": ["curious", "social", "cautious"], "words": "keeper of lore: reads, writes, asks and remembers",
                "carry": ("torch", "basket"), "knows": ("basket", "torch")},
    "mage": {"traits": ["curious", "solitary", "industrious"], "words": "student of the hidden powers and the old places",
             "carry": ("torch",), "knows": ("torch",)},
    "bard": {"traits": ["social", "easygoing", "curious"], "words": "voice of the party: talks, trades, sings what happened",
             "carry": ("rope", "basket"), "knows": ("basket", "rope")},
}
ORDER = ("warrior", "scout", "scholar", "mage", "bard")
NAMES = ("Aric", "Sela", "Toren", "Ysolde", "Bram", "Wyn", "Corin", "Ilse", "Dace", "Mira")
PARTY_NAMES = ("the Wayfarers", "the Lantern Company", "the Far Walkers", "the Grey Cloaks", "the Seekers")
KEEP_NEAR = 4            # rule minds who follow keep within this many tiles of the leader
LOG = 60                 # entries the quest log keeps
FOOD = ("berries", "meat", "fish", "roots")


def state(world: "World") -> dict | None:
    return world.__dict__.get("party")


def members(world: "World") -> list[str]:
    st = state(world)
    return [p for p in (st or {}).get("members", []) if p in world.people and world.people[p].alive]


def of(world: "World", pid: str) -> bool:
    return pid in members(world)


def leader(world: "World") -> str | None:
    st = state(world)
    if not st:
        return None
    alive = members(world)
    if st.get("leader") not in alive:
        st["leader"] = next((p for r in ORDER for p in alive if st["roles"].get(p) == r), None)
    return st["leader"]


def validate_spawn(world: "World", cmd: dict) -> str | None:
    if members(world):
        return f"{state(world)['name']} are already out there"
    size = cmd.get("size", 5)
    if not isinstance(size, int) or isinstance(size, bool) or not 3 <= size <= 5:
        return "size must be 3 to 5"
    pos = cmd.get("pos")
    if pos is not None:
        if not isinstance(pos, (list, tuple)) or len(pos) != 2 or not world.in_bounds(tuple(pos)) \
                or not world.walkable(tuple(pos)):
            return "pos must be a walkable tile"
    return None


def _start(world: "World") -> tuple:
    """A walkable tile near a settlement if there is one, else near the middle of the world."""
    s = sorted((world.__dict__.get("settlements") or {}).values(), key=lambda v: (-v.get("size", 0), v["name"]))
    if s:
        return tuple(s[0]["pos"])
    w = max(x for x, _ in world.tiles) if world.tiles else 0
    h = max(y for _, y in world.tiles) if world.tiles else 0
    centre = (w // 2, h // 2)
    for r in range(0, max(w, h)):
        ring = sorted(t for t in world.tiles if world.distance(t, centre) == r and world.walkable(t))
        if ring:
            return ring[0]
    return next(iter(sorted(world.tiles)))


def spawn(world: "World", cmd: dict) -> dict:
    """Bring a party into the world now (god mode: validated first). Returns the event."""
    from civsim.world import landmarks
    rng = world.rng
    size = cmd.get("size", 5)
    at = tuple(cmd["pos"]) if cmd.get("pos") else _start(world)
    spots = [at] + [p for p in world.neighbors(at) if world.walkable(p)]
    bands = {p.get("band", 0) for p in world.spec.get("people", [])} | {int(b) for b in (world.spec.get("peoples") or {})}
    band = max(bands | {0}) + 1
    name = str(cmd.get("name") or PARTY_NAMES[rng.randrange(len(PARTY_NAMES))])[:40]
    world.spec.setdefault("peoples", {})[str(band)] = {
        "name": name, "kind": "heroes", "character": "a small company of adventurers who go where others don't, "
        "keep a quest, and leave stories behind them", "land": [], "knows": []}
    adult = int(((world.life.adult_age if world.life else 100) + 20) * 1.2)
    used = {p.name for p in world.people.values()}
    ids, roles = [], {}
    for i, role in enumerate(ORDER[:size]):
        R = ROLES[role]
        pid = world.next_id("h")
        nm = next((n for n in NAMES[i::len(ORDER)] + NAMES if n not in used), f"Hero{i}")
        used.add(nm)
        genome = G.from_traits(R["traits"], hue=(0.11 + 0.19 * i) % 1.0)
        p = Person(id=pid, name=nm, pos=spots[i % len(spots)], traits=list(R["traits"]), genome=genome,
                   satiety=world.body.max_satiety, health=world.body.max_health, born_turn=world.turn - adult,
                   known_recipes={k for k in R["knows"] if k in world.recipes})
        if world.spec.get("tech"):                   # T1: heroes know at least the Stone Age
            from civsim.world import tech
            p.known_recipes |= tech.common_knowledge(world)
        for item in R["carry"]:
            if item in world.items and not (role == "warrior" and any(p.count(w) for w in ("iron_sword", "bronze_sword", "spear"))
                                             and item in ("bronze_sword", "spear")):
                p.add(item, 1)
        for f in [f for f in FOOD if f in world.resource_types][:2]:   # provisions for the road
            p.add(f, 4)
        p.looks = L.child(None, None, world.seed, pid)
        world.add_person(p)
        landmarks.band(world, pid)                      # (makes the cache) then this hero's people is the party
        world.__dict__["_bands"][pid] = band
        if role == "warrior" and world.spec.get("equip"):
            from civsim.world import equip
            w = equip.best_weapon(world, p)
            if w:
                equip.apply_equip(world, p, {"item": w, "hand": "main"})
        ids.append(pid)
        roles[pid] = role
    for a in ids:                                       # companions: they trust each other from the start
        world.people[a].acquaintances = {b: 0.8 for b in ids if b != a}
    world.__dict__["party"] = {"name": name, "band": band, "members": ids, "roles": roles, "leader": ids[0],
                               "quest": None, "log": [{"turn": world.turn, "kind": "arrived",
                                                       "text": f"{name} came into the world."}]}
    return world.emit("party_arrived", ids[0], {"name": name, "band": band, "members": ids, "pos": list(at),
                                                "roles": roles}, list(world.living_ids()))


# ------------------------------------------------------------ the quest log (an action, for members)

def validate_quest(world: "World", person, params) -> str | None:
    if not of(world, person.id):
        return "only the heroes of a party keep a quest"
    if params.get("done"):
        if not state(world).get("quest"):
            return "the party has no quest to close"
        return None
    text = params.get("text")
    if not isinstance(text, str) or not 3 <= len(text.strip()) <= 160:
        return "a quest needs text (3 to 160 characters)"
    return None


def apply_quest(world: "World", person, params) -> None:
    st = state(world)
    if params.get("done"):
        q = st["quest"]
        outcome = str(params.get("outcome") or params.get("text") or "done")[:200]
        st["log"].append({"turn": world.turn, "kind": "done", "by": person.id, "quest": q["text"],
                          "text": f'Quest done ("{q["text"]}"): {outcome}'})
        st["quest"] = None
        world.emit("quest_done", person.id, {"quest": q["text"], "outcome": outcome, "party": st["name"],
                                             "pos": list(person.pos)}, members(world))
    else:
        text = params["text"].strip()[:160]
        st["quest"] = {"text": text, "by": person.id, "turn": world.turn}
        st["log"].append({"turn": world.turn, "kind": "set", "by": person.id, "text": f'{person.name} set the quest: "{text}".'})
        world.emit("quest_set", person.id, {"quest": text, "party": st["name"], "pos": list(person.pos)}, members(world))
    del st["log"][:-LOG]


def note(world: "World", events) -> None:
    """What happens to the heroes goes in their log too: deaths, finds, summits, landfalls, claims."""
    st = state(world)
    if not st:
        return
    mine = set(st["members"])
    words = {"died": "died", "summit": "stood on a summit", "landfall": "made landfall on a far shore",
             "hoard_found": "found a hoard", "dungeon_cleared": "reached the deepest room of a dungeon",
             "stronghold_claimed": "claimed a stronghold", "named_place": "named a place", "designed": "invented something",
             "landmark_visited": "reached a remarkable place"}
    for e in events:
        if e.actor in mine and e.kind in words:
            who = world.people[e.actor].name
            extra = e.data.get("name") or e.data.get("about") or ""
            st["log"].append({"turn": world.turn, "kind": e.kind, "by": e.actor,
                              "text": f"{who} {words[e.kind]}{': ' + str(extra) if extra else ''}."})
    del st["log"][:-LOG]


def view(world: "World", person) -> dict | None:
    """For the observation of a hero: the party, the quest, the last few entries of the log."""
    st = state(world)
    if not st or person.id not in st["members"]:
        return None
    lead = leader(world)
    return {"name": st["name"], "role": st["roles"][person.id], "role_is": ROLES[st["roles"][person.id]]["words"],
            "leader": lead, "you_lead": lead == person.id,
            "companions": [{"id": q, "name": world.people[q].name, "role": st["roles"][q], "pos": list(world.people[q].pos),
                            "distance": world.distance(person.pos, world.people[q].pos)}
                           for q in members(world) if q != person.id],
            "quest": (st["quest"] or {}).get("text"), "log": [e["text"] for e in st["log"][-5:]]}


def snapshot(world: "World") -> dict | None:
    st = state(world)
    if not st:
        return None
    return {"name": st["name"], "band": st["band"], "members": list(st["members"]), "roles": dict(st["roles"]),
            "names": {m: world.people[m].name for m in st["members"] if m in world.people},
            "leader": leader(world), "quest": st["quest"], "log": st["log"][-12:]}
