"""S2 of docs/llm-scale-plan.md: shorter plan prompts, with a fixed part a local server can keep read."""
from pathlib import Path

from civsim.mind.llm.plan_prompt import build_plan_prompt, plan_system
from civsim.mind.llm.prompt import render
from civsim.sim.llmbench import capture
from civsim.sim.runner import build_minds, step
from civsim.world.world import World

ROOT = Path(__file__).resolve().parents[1]


def realm_minds(turns=60):
    w = World.from_file(ROOT / "worlds" / "realm.json", seed=1)
    minds = build_minds(w, "rule")
    for _ in range(turns):
        step(w, minds)
    return w, minds


def test_the_persons_part_of_a_plan_prompt_is_short_on_the_big_realm():
    ps = [p for p in capture(str(ROOT / "worlds" / "realm.json"), 6, 60, 1) if p["kind"] == "plan"]
    sizes = [len(p["user"]) // 4 for p in ps]                     # about 4 characters a token
    assert max(sizes) <= 1400 and sum(sizes) / len(sizes) <= 1000, sizes
    assert all("Steps you can use" not in p["user"] and "Steps you can use" in p["system"] for p in ps)


def test_the_fixed_part_is_the_same_for_everyone_in_a_world():
    w, minds = realm_minds(20)
    a, b = sorted(w.living_ids())[:2]
    assert plan_system(w.observe(a)) == plan_system(w.observe(b))     # so a server can reuse what it has read
    text = plan_system(w.observe(a))
    assert text.startswith("You are the mind of one person") and '"project"' in text
    assert '"do": "cast"' not in text                                  # no spells known in this world
    assert ('"do": "shape"' in text) == bool(w.observe(a)["catalog"].get("shapes"))


def test_the_compact_world_view_lists_the_nearest_of_each_resource():
    w, minds = realm_minds(20)
    pid = sorted(w.living_ids())[0]
    obs, m = w.observe(pid), minds[pid]
    full, compact = render(obs, m), render(obs, m, compact=True)
    assert len(compact) < len(full)
    near = next(line for line in compact.split("\n") if line.startswith("Nearby:"))
    names = [part.split(" ")[0] for part in near[len("Nearby: "):].rstrip(".").split("; ")]
    assert len(names) == len(set(names))                               # one entry per resource
    know = next(line for line in compact.split("\n") if line.startswith("Knows how to make:"))
    assert "needs" not in know                                         # names only; goals carry the details


def test_the_plan_prompt_still_says_what_matters():
    w, minds = realm_minds(20)
    pid = sorted(w.living_ids())[0]
    text = build_plan_prompt(w.observe(pid), minds[pid])
    for must in ("personality", "Body:", "Carrying:", "Nearby:", "Plan what"):
        assert must in text, must
