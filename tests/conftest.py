from pathlib import Path

import pytest

from civsim.protocol.actions import Action
from civsim.world.world import World

PROTO = Path(__file__).resolve().parent / "worlds" / "prototype.json"
HEX = Path(__file__).resolve().parents[1] / "civsim" / "world" / "base.json"     # the small hex world (once worlds/hex.json)
EVO = Path(__file__).resolve().parent / "worlds" / "evo.json"


_GENERATED: dict = {}


def generated(name: str, **kw) -> Path:
    """A world made by civsim.world.gen (seed 7, as the old worlds/ files were), written once per test session."""
    if name not in _GENERATED:
        import json
        import tempfile
        from civsim.world.gen import generate
        out = Path(tempfile.mkdtemp(prefix="civsim-worlds-")) / f"{name}.json"
        out.write_text(json.dumps(generate(seed=7, name=name, **kw), indent=1) + "\n")
        _GENERATED[name] = out
    return _GENERATED[name]


@pytest.fixture
def world() -> World:
    return World.from_file(PROTO)


def act(type_: str, **params) -> Action:
    return Action(type_, params)


def turn(world: World, actions: dict) -> tuple[dict, list[dict]]:
    """Submit a dict of {person_id: Action}, resolve, return (submit errors, events)."""
    errors = {pid: world.submit(pid, a) for pid, a in actions.items()}
    return errors, world.resolve_turn()


def kinds(events, actor=None):
    return [e["kind"] for e in events if actor is None or e["actor"] == actor]


# Long rule-bot runs (4 s or more each on an M4 Pro): `pytest -m "not slow"` leaves them out (CI's quick job).
SLOW = {
    "test_rule_bots_use_magic", "test_rule_minds_use_caves_and_are_never_trapped",
    "test_rule_bots_name_places_over_a_long_run", "test_societies_span_generations_within_food_limits",
    "test_lazy_tiles_play_exactly_like_built_ones", "test_sleeping_chunks_stay_built_within_the_budget_and_play_the_same",
    "test_catching_up_matches_running_every_turn_within_tolerance", "test_rule_bots_choose_leaders_and_keep_customs",
    "test_lazy_runs_reproduce", "test_checkpoints_hold_only_the_awake_area", "test_a_society_lives_alongside_animals",
    "test_a_chunked_world_plays_exactly_like_its_twin_with_the_map_written_out",
    "test_rule_minds_raise_monuments_in_a_creative_world", "test_big_logs_rotate_at_checkpoints_and_resume_still_lines_up",
    "test_rule_bots_still_live_on_geo_worlds", "test_dormant_runs_reproduce_and_checkpoint",
    "test_rule_bots_study_their_way_out_of_the_stone_age_reproducibly",
}


def pytest_configure(config):
    config.addinivalue_line("markers", "slow: a long rule-bot run (left out by -m 'not slow')")


def pytest_collection_modifyitems(config, items):
    import pytest
    for item in items:
        if item.originalname in SLOW or item.name in SLOW:
            item.add_marker(pytest.mark.slow)
