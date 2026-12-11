"""B7 of docs/research-ideas.md: each people thinks with its own model."""
import pytest

from civsim.sim import checkpoint
from civsim.sim.runner import LLMOptions, build_minds, parse_band_models
from civsim.world.world import World
from tests.conftest import generated
from tests.test_two_models import FakeLocal


def test_band_models_are_read_from_the_command_line():
    assert parse_band_models("0=a:1b, 1=b") == {"0": "a:1b", "1": "b"}
    assert parse_band_models(None) is None
    with pytest.raises(ValueError):
        parse_band_models("x=y")


def test_each_people_gets_its_own_model_and_keeps_it_through_a_checkpoint(tmp_path, monkeypatch):
    import civsim.mind.llm.local as local
    monkeypatch.setattr(local, "LocalChoiceClient", FakeLocal)
    w = World.from_file(generated("two-bands", width=48, height=36, founders=2, bands=2, build=True, society=True), seed=1)
    from civsim.world import landmarks
    bands = {pid: landmarks.band(w, pid) for pid in w.people}
    assert set(bands.values()) == {0, 1}
    llm = LLMOptions(local_model="main", band_models={"1": "other"})
    minds = build_minds(w, "planner", llm)
    for pid, b in bands.items():
        assert minds[pid].backend.client.model == ("other" if b == 1 else "main")
    path = checkpoint.save(tmp_path / "t.ckpt", w, minds, "planner", llm)
    _, back, _, _, _ = checkpoint.load(path)
    for pid, b in bands.items():
        assert back[pid].backend.client.model == ("other" if b == 1 else "main")
