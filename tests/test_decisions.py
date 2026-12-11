"""Milestone 3: legal options, Decisions backend, client, fallback, prompt."""
import io
import json
import urllib.error

import pytest

from civsim.mind.backends.decisions_bot import DecisionsBackend
from civsim.mind.llm import client as client_mod
from civsim.mind.llm.client import DecisionsClient, DecisionsError
from civsim.mind.llm.fake import FakeDecisionsClient, FakeDecisionsError, validate_request
from civsim.mind.llm.prompt import render
from civsim.mind.mind import Mind
import re

from civsim.protocol.legal import legal_actions
from civsim.sim.runner import LLMOptions, build_minds, parse_backend, step
from civsim.world.world import World
from tests.conftest import PROTO

KEY = re.compile(r"^[A-Za-z0-9_-]{1,128}$")


def _decider(world, pid, client=None, **kw):
    be = DecisionsBackend(seed=0, client=client or FakeDecisionsClient(), **kw)
    return Mind(person_id=pid, backend=be, traits=world.people[pid].traits)


# ---------------------------------------------------------------- legal actions

def test_every_legal_option_is_valid_across_many_states():
    for seed in range(4):
        world = World.from_file(PROTO, seed=seed)
        minds = build_minds(world, "rule")
        for _ in range(120):
            for pid in world.living_ids():
                opts = legal_actions(world, pid)
                keys = [o.key for o in opts]
                assert len(keys) == len(set(keys)), "duplicate option keys"
                assert 2 <= len(opts) <= 255
                assert {"rest", "wait"} <= set(keys)
                for o in opts:
                    assert KEY.match(o.key)
                    assert world.validate(world.people[pid], o.action) is None, o
            step(world, minds)


def test_options_are_in_the_observation(world):
    obs = world.observe("ada")
    assert [o["key"] for o in obs["options"]] == [o.key for o in legal_actions(world, "ada")]
    json.dumps(obs)


def test_trade_options_are_capped_and_targeted(world):
    world.people["bram"].pos = (2, 2)
    world.people["ada"].inventory = {"berries": 5, "wood": 4}
    assert not [o for o in legal_actions(world, "ada") if o.key.startswith("offer_")]   # Bram has nothing
    world.people["bram"].inventory = {"stone": 3, "berries": 1}
    keys = [o.key for o in legal_actions(world, "ada") if o.key.startswith("offer_")]
    assert 0 < len(keys) <= 8
    assert any("for_stone1" in k for k in keys)     # Ada needs stone for her axe, and Bram has some


# ---------------------------------------------------------------- backend

def test_request_matches_documented_limits(world):
    fake = FakeDecisionsClient()
    m = _decider(world, "ada", fake)
    m.decide(world.observe("ada"))
    req = fake.requests[0]
    validate_request(req["input"], req["questions"])
    q = req["questions"]
    assert q["action"]["type"] == "choice" and q["feeling"]["type"] == "score"
    assert set(q["action"]["criteria"]) >= {o["key"] for o in world.observe("ada")["options"]}


def test_fake_rejects_bad_requests():
    with pytest.raises(FakeDecisionsError):
        validate_request("x", {"bad key!": {"type": "choice", "instructions": "?", "criteria": {"a": "", "b": ""}}})
    with pytest.raises(FakeDecisionsError):
        validate_request("x", {"q": {"type": "choice", "instructions": "?", "criteria": {"only": ""}}})


def test_decisions_never_submit_invalid_actions():
    world = World.from_file(PROTO, seed=3)
    minds = build_minds(world, "decisions", LLMOptions(fake=True))
    for _ in range(150):
        events = step(world, minds)
        assert not [e for e in events if e["kind"] == "action_rejected" and e["data"]["stage"] == "submit"]


class Fixed:
    """Client that always returns the given probabilities."""
    def __init__(self, probs, confidence=None):
        self.probs, self.confidence = probs, confidence
        self.usage = FakeDecisionsClient().usage

    def create(self, input, questions):
        crit = questions["action"]["criteria"]
        probs = {k: self.probs.get(k, 0.0) for k in crit}
        best = max(probs, key=probs.get)
        return {"answers": {"action": {"type": "choice", "choice": best, "probabilities": probs,
                                       "confidence": self.confidence or probs[best]},
                            "feeling": {"type": "score", "score": 4.0, "probabilities": {"4": 1.0}}}}


def test_temperature_zero_takes_top_choice(world):
    m = _decider(world, "ada", Fixed({"rest": 0.9, "wait": 0.1}), temperature=0)
    for _ in range(5):
        assert m.decide(world.observe("ada")).type == "rest"


def test_repeat_penalty_breaks_loops(world):
    m = _decider(world, "ada", Fixed({"move_e": 0.5, "wait": 0.5}), temperature=0, repeat_penalty=0.5)
    picks = []
    for _ in range(12):
        m.decide(world.observe("ada"))
        picks.append(m.backend.recent[-1])
    assert set(picks) == {"move_e", "wait"}
    assert not any(picks[i] == picks[i + 1] == picks[i + 2] for i in range(len(picks) - 2))   # no runs of 3


def test_feeling_score_lifts_mood(world):
    m = _decider(world, "ada", Fixed({"rest": 1.0}), temperature=0)
    m.mood = 0.2
    m.decide(world.observe("ada"))
    assert m.mood > 0.3


def test_low_confidence_uses_rule_bot(world):
    m = _decider(world, "ada", Fixed({"rest": 0.5, "wait": 0.5}, confidence=0.3), min_confidence=0.6)
    m.decide(world.observe("ada"))
    assert m.backend.stats["low_confidence"] == 1


class Broken:
    usage = FakeDecisionsClient().usage

    def create(self, input, questions):
        raise DecisionsError("HTTP 503: down")


def test_api_failure_falls_back_to_rule_bot(world):
    m = _decider(world, "ada", Broken())
    world.people["ada"].satiety = 2
    a = m.decide(world.observe("ada"))
    assert a.type == "gather" and a.reason.startswith("fallback")
    assert m.backend.stats["fallbacks"] == 1


def test_malformed_response_falls_back(world):
    class Weird(Broken):
        def create(self, input, questions):
            return {"answers": {"action": {"probabilities": {"not_an_option": 1.0}}}}
    m = _decider(world, "ada", Weird())
    m.decide(world.observe("ada"))
    assert m.backend.stats["fallbacks"] == 1


def test_world_survives_intermittent_outages():
    world = World.from_file(PROTO, seed=1)
    minds = build_minds(world, "decisions", LLMOptions(fake=True))
    flaky = FakeDecisionsClient(fail_every=3)
    for m in minds.values():
        m.backend._client = flaky
    for _ in range(60):
        step(world, minds)
    assert sum(m.backend.stats["fallbacks"] for m in minds.values()) >= 15
    assert world.turn == 60


def test_talk_gets_a_line(world):
    world.people["bram"].pos = (2, 2)
    m = _decider(world, "ada", Fixed({"teach_bram_stone_axe": 1.0}), temperature=0)
    a = m.decide(world.observe("ada"))
    assert a.type == "talk" and a.params["topic"] == "stone_axe" and a.params["message"]


def test_intent_options_resolve_to_legal_steps(world):
    m = _decider(world, "ada")
    m.perceive(world.observe("ada"))
    m.people_seen["cleo"] = ((6, 5), 0)
    m.seen[(4, 3)] = {"pos": [4, 3], "terrain": "grass", "resources": {"berries": 2}, "walkable": True}
    obs = world.observe("ada")
    world.tiles[(2, 1)].resources["berries"] = 0       # nothing to eat underfoot
    obs = world.observe("ada")
    legal = {o["key"]: o for o in obs["options"]}
    intents = m.backend.intent_options(obs, m, legal)
    assert {"seek_cleo", "explore"} <= set(intents)
    for k, o in intents.items():
        assert any(o["action"] == l["action"] for l in legal.values()), k


# ---------------------------------------------------------------- prompt

def test_prompt_is_compact_and_in_character(world):
    m = _decider(world, "cleo")
    m.perceive(world.observe("cleo"))
    text = render(world.observe("cleo"), m)
    assert "Cleo" in text and "social" in text and text.count("Feelings:") == 1
    assert len(text) < 3000


# ---------------------------------------------------------------- client

def test_client_requires_key(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(DecisionsError):
        DecisionsClient()


def test_client_retries_then_succeeds_and_counts_usage(monkeypatch):
    calls = []

    def fake_post(url, body, key, timeout):
        calls.append((url, body, key))
        if len(calls) == 1:
            raise urllib.error.HTTPError(url, 429, "slow down", {"Retry-After": "0"}, io.BytesIO(b"{}"))
        return {"answers": {}, "usage": {"total_input_tokens": 123, "total_output_tokens": 0}}

    monkeypatch.setattr(client_mod, "_post", fake_post)
    c = DecisionsClient(api_key="k")
    c.create("hello", {"q": {"type": "noul", "instructions": "?"}})
    assert len(calls) == 2
    url, body, key = calls[-1]
    assert url.endswith("/v1beta/decisions") and key == "k" and body["model"] == "gemini-decision-1"
    assert c.usage.input_tokens == 123 and c.usage.requests == 1


def test_client_gives_up_on_bad_request(monkeypatch):
    def bad(url, body, key, timeout):
        raise urllib.error.HTTPError(url, 400, "bad", {}, io.BytesIO(b'{"error": {"code": "safety"}}'))
    monkeypatch.setattr(client_mod, "_post", bad)
    with pytest.raises(DecisionsError, match="400"):
        DecisionsClient(api_key="k").create("x", {"q": {"type": "noul", "instructions": "?"}})


def test_parse_backend():
    assert parse_backend("rule") == "rule"
    assert parse_backend("ada=decisions,bram=random") == {"ada": "decisions", "bram": "random"}
    with pytest.raises(ValueError):
        parse_backend("gpt")


def test_sampling_ignores_long_tail_options(world):
    probs = {"rest": 0.6, "wait": 0.32, "move_s": 0.05, "move_n": 0.03}
    m = _decider(world, "ada", Fixed(probs), temperature=1.0, top_p=0.9)
    picks = {m.backend._sample(probs) for _ in range(300)}
    assert picks <= {"rest", "wait"}


def test_needs_are_not_penalised_as_repeats(world):
    m = _decider(world, "ada", Fixed({}), temperature=0, repeat_penalty=0.1)
    m.backend.recent.extend(["eat_berries"] * 4)
    assert m.backend._sample({"eat_berries": 0.6, "explore": 0.4}) == "eat_berries"
