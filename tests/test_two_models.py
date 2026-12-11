"""S4 of docs/llm-scale-plan.md: a small model for routine replans, the main one for the moments that matter."""
from civsim.mind.backends.planner_bot import BIG_MOMENTS, PlannerBackend, _reason_kind
from civsim.mind.mind import Mind
from civsim.sim import checkpoint
from civsim.sim.runner import LLMOptions, build_minds, step
from civsim.world.world import World
from tests.conftest import PROTO
from tests.test_planner import Scripted, plan


class FakeLocal(Scripted):
    """Stands in for LocalChoiceClient: no server, remembers its model name."""

    def __init__(self, model, url=None, api="ollama", **kw):     # (think, as LocalChoiceClient takes)
        super().__init__()
        self.model = model

    def check(self):
        pass


def test_routine_replans_go_to_the_small_model_and_big_moments_to_the_main_one():
    w = World.from_file(PROTO, seed=1)
    big, small = Scripted(plan({"do": "wait"})), Scripted()
    be = PlannerBackend(seed=1, client=big, small_client=small)
    mind = Mind(person_id="ada", backend=be, traits=w.people["ada"].traits)
    be.journaling = False
    for _ in range(6):
        obs = w.observe("ada")
        mind.perceive(obs)
        w.submit("ada", mind.decide(obs))
        w.resolve_turn()
    assert len(big.prompts) == 1                                       # only the first plan
    assert small.prompts, "finishing the first plan should ask the small model"
    assert be.stats["small_calls"] == len(small.prompts)
    for reason, client in (("Bram spoke to you: 'hello'", big), ("Bram gave you 2 berries.", big),
                           ("A wolf attacked you.", big), ("You're hungry.", big),
                           ("Step 2 couldn't be done: no wood here.", big), ("You finished your plan (x).", small),
                           ("A new day. You resolved: rest", small)):
        assert be._plan_client(reason) is client, reason


def test_without_a_small_model_everything_goes_to_the_main_one():
    big = Scripted()
    be = PlannerBackend(seed=1, client=big)
    assert be._plan_client("You finished your plan (x).") is big and not be.stats["small_calls"]
    assert {"start", "spoken_to"} <= BIG_MOMENTS and _reason_kind("You finished your plan (x).") not in BIG_MOMENTS


def test_both_models_survive_a_checkpoint_and_resuming_without_the_small_one_uses_the_main(tmp_path, monkeypatch):
    import civsim.mind.llm.local as local
    monkeypatch.setattr(local, "LocalChoiceClient", FakeLocal)
    w = World.from_file(PROTO, seed=1)
    llm = LLMOptions(local_model="big-model", small_model="small-model")
    minds = build_minds(w, "planner", llm)
    for _ in range(3):
        step(w, minds)
    be = next(iter(minds.values())).backend
    assert (be.client.model, be.small_client.model) == ("big-model", "small-model")
    path = checkpoint.save(tmp_path / "turn-3.ckpt", w, minds, "planner", llm)

    _, back, _, llm2, _ = checkpoint.load(path)
    be2 = next(iter(back.values())).backend
    assert llm2.small_model == "small-model" and (be2.client.model, be2.small_client.model) == ("big-model", "small-model")
    assert all(m.backend.small_client is be2.small_client for m in back.values())      # one shared client

    _, back, _, _, _ = checkpoint.load(path, LLMOptions(local_model="big-model"))
    be3 = next(iter(back.values())).backend
    assert be3.small_client is be3.client
