"""M11: animals with populations, predators and prey; hunting; danger."""
import collections

from civsim.mind.backends.rule_bot import RuleBackend
from civsim.mind.mind import Mind
from civsim.protocol.actions import Action
from civsim.sim.runner import build_minds, run
from civsim.world import animals as A
from civsim.world import gen
from civsim.world.world import World


def world(seed=7, **kw):
    return World(gen.generate(seed=seed, **kw))


def solo(w, pid, action):
    errs = {p: w.submit(p, action if p == pid else Action("wait")) for p in w.living_ids()}
    return errs[pid], w.resolve_turn()


def test_animals_start_in_their_habitats_and_show_up_in_observations():
    w = world()
    counts = collections.Counter(a.species for a in A.living(w))
    assert counts["deer"] == 30 and counts["wolf"] == 8
    assert all(w.tiles[a.pos].terrain in A.rules(w, a.species)["habitat"] for a in A.living(w))
    pid = sorted(w.people)[0]
    deer = next(a for a in A.living(w) if a.species == "deer")
    w.people[pid].pos = next(q for q in w.neighbors(deer.pos) if w.walkable(q))
    seen = w.observe(pid)["animals_nearby"]
    assert any(x["id"] == deer.id and not x["danger"] for x in seen)
    assert "animals" in w.snapshot()


def test_worlds_without_animals_are_unchanged():
    w = World(gen.generate(seed=7, animals=False))
    assert not w.animals and "animals" not in w.snapshot() and "animals_nearby" not in w.observe(sorted(w.people)[0])


def test_hunting_a_deer_gives_meat_and_hide():
    w = world()
    pid = sorted(w.people)[0]
    p = w.people[pid]
    p.inventory = {"spear": 1}
    deer = A.spawn(w, "deer", next(q for q in w.neighbors(p.pos) if w.walkable(q)))
    deer.health = 1
    w.rng.seed(1)
    for _ in range(10):
        if not deer.alive:
            break
        if w.distance(p.pos, deer.pos) > 1:
            deer.pos = next(q for q in w.neighbors(p.pos) if w.walkable(q))
        solo(w, pid, Action("hunt", {"animal": deer.id}))
    assert not deer.alive and p.count("meat") == 4 and p.count("hide") == 1


def test_wolves_fight_back_and_can_attack():
    w = world()
    pid = sorted(w.people)[0]
    p = w.people[pid]
    wolf = A.spawn(w, "wolf", next(q for q in w.neighbors(p.pos) if w.walkable(q)))
    wolf.health = 99
    health = p.health
    solo(w, pid, Action("hunt", {"animal": wolf.id}))
    assert p.health < health                        # it bit back
    wolf.satiety = 1                                # hungry and bold enough, next to a person
    r = dict(w.spec["animals"]["wolf"], bold=1.0)
    w.spec["animals"]["wolf"] = r
    wolf.pos = next(q for q in w.neighbors(p.pos) if w.walkable(q))
    _, events = solo(w, pid, Action("wait"))
    assert any(e["kind"] == "attacked" for e in events)


def test_predators_hunt_prey():
    w = world()
    wolf = A.spawn(w, "wolf", next(a.pos for a in A.living(w) if a.species == "deer"))
    wolf.satiety = 1
    w.spec["animals"]["wolf"] = dict(w.spec["animals"]["wolf"], catch=1.0)
    before = sum(1 for a in A.living(w) if a.species in ("deer", "rabbit"))
    for _ in range(5):
        A.tick(w)
    assert sum(1 for a in A.living(w) if a.species in ("deer", "rabbit")) < before + 5   # some eaten


def test_a_predator_nearby_is_frightening_and_rule_minds_flee():
    w = world()
    pid = sorted(w.people)[0]
    p = w.people[pid]
    A.spawn(w, "wolf", next(q for q in w.neighbors(p.pos) if w.walkable(q)))
    m = Mind(person_id=pid, backend=RuleBackend(1))
    a = m.decide(w.observe(pid))
    assert m.drives.values["safety"] >= 0.85 and a.type == "move" and "away" in a.reason


def test_rare_species_are_replenished_from_the_wild():
    w = world()
    for a in A.living(w):
        if a.species == "wolf":
            a.alive = False
    w.spec["animals"]["wolf"] = dict(w.spec["animals"]["wolf"], migrate=1.0)
    A.tick(w)
    assert any(a.species == "wolf" for a in A.living(w))


def test_a_society_lives_alongside_animals():
    w = world(seed=2)
    run(w, build_minds(w, "rule"), 1200)
    assert len(w.living_ids()) >= 15
    species = {a.species for a in A.living(w)}
    assert len(species) >= 2
