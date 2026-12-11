"""Local LLM backend, tested against a stand-in HTTP server speaking Ollama's and OpenAI's shapes."""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from civsim.mind.llm.client import DecisionsError
from civsim.mind.llm.local import LocalChoiceClient, build_prompt, parse_reply
from civsim.sim.runner import LLMOptions, build_minds, step
from civsim.world.world import World
from tests.conftest import PROTO


class Server:
    """Replies with `reply(prompt_text)`; records requests."""

    def __init__(self, reply, reject_schema=False):
        self.requests, outer = [], self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, code, obj):
                data = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                self._send(200, {"models": [{"name": "tiny:latest"}]} if self.path == "/api/tags" else {"data": []})

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.requests.append((self.path, body))
                if reject_schema and "response_format" in body:
                    return self._send(400, {"error": "response_format not supported"})
                text = reply(body["messages"][-1]["content"])
                if self.path == "/api/chat":
                    self._send(200, {"message": {"content": text}, "prompt_eval_count": 50, "eval_count": 9})
                else:
                    self._send(200, {"choices": [{"message": {"content": text}}],
                                     "usage": {"prompt_tokens": 50, "completion_tokens": 9}})

        self.httpd = HTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.httpd.server_port}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()


@pytest.fixture
def server():
    servers = []

    def make(reply, **kw):
        servers.append(Server(reply, **kw))
        return servers[-1]
    yield make
    for s in servers:
        s.close()


QUESTIONS = {
    "action": {"type": "choice", "instructions": "Which option does Ada choose?",
               "criteria": {"rest": "Rest.", "gather_berries": "Gather berries.", "wait": "Do nothing."}},
    "feeling": {"type": "score", "instructions": "How does Ada feel?", "criteria": ["a", "b", "c", "d", "e"]},
    "mem_7": {"type": "score", "instructions": 'How memorable is this for Ada? "I met Bram."', "criteria": ["a", "b"]},
}


def test_prompt_numbers_options_and_memories():
    prompt, keys, mems = build_prompt("Ada is hungry.", QUESTIONS)
    assert keys == ["rest", "gather_berries", "wait"] and mems == ["mem_7"]
    assert "2. Gather berries." in prompt and "1. I met Bram." in prompt and '"memories"' in prompt


def test_parse_reply_tolerates_wrapping():
    assert parse_reply('<think>hmm {x}</think> Sure! {"choices": [2], "feeling": 3} ok')["choices"] == [2]
    with pytest.raises(DecisionsError):
        parse_reply("I would rest.")


def test_ollama_ranked_choices_become_probabilities(server):
    s = server(lambda p: '{"choices": [2, 1, 9, 2], "feeling": 4, "memories": [3]}')
    c = LocalChoiceClient("tiny", s.url)
    c.check()
    a = c.create("Ada is hungry.", QUESTIONS)["answers"]
    assert a["action"]["choice"] == "gather_berries"
    assert a["action"]["probabilities"] == pytest.approx({"gather_berries": 0.6 / 0.85, "rest": 0.25 / 0.85, "wait": 0.0})
    assert a["feeling"]["score"] == 4.0 and a["mem_7"]["score"] == 3.0
    path, body = s.requests[0]
    assert path == "/api/chat" and body["stream"] is False and body["format"]["required"] == ["choices", "feeling"]
    assert c.usage.input_tokens == 50 and c.usage.cost_usd == 0


def test_missing_model_and_server_give_clear_errors(server):
    s = server(lambda p: "{}")
    with pytest.raises(DecisionsError, match="ollama pull other"):
        LocalChoiceClient("other", s.url).check()
    with pytest.raises(DecisionsError, match="can't reach"):
        LocalChoiceClient("tiny", "http://127.0.0.1:9", timeout=2).check()


def test_invalid_choice_raises(server):
    s = server(lambda p: '{"choices": [99], "feeling": 2}')
    with pytest.raises(DecisionsError, match="no valid option"):
        LocalChoiceClient("tiny", s.url).create("x", QUESTIONS)


def test_openai_compatible_server_and_schema_fallback(server):
    s = server(lambda p: 'Here you go: {"choices": [1], "feeling": 1}', reject_schema=True)
    c = LocalChoiceClient("tiny", s.url, api="openai")
    assert c.create("x", QUESTIONS)["answers"]["action"]["choice"] == "rest"
    assert [("response_format" in b) for _, b in s.requests] == [True, False]
    c.create("x", QUESTIONS)
    assert len(s.requests) == 3 and "response_format" not in s.requests[2][1]      # remembered
    assert s.requests[0][0] == "/chat/completions"


def test_generate_returns_one_line(server):
    s = server(lambda p: "<think>plan</think>Good morning, Bram!\nExtra line")
    assert LocalChoiceClient("tiny", s.url).generate("Say hello") == "Good morning, Bram!"


def test_world_runs_on_a_local_model(server):
    def reply(prompt):
        if "Options:" not in prompt:
            return "Let me show you something."
        n = prompt.split("Options:")[1].count("\n") - 2
        return json.dumps({"choices": [min(2, n), 1], "feeling": 2})
    s = server(reply)
    world = World.from_file(PROTO, seed=1)
    minds = build_minds(world, "local", LLMOptions(local_model="tiny", local_url=s.url))
    for _ in range(12):
        events = step(world, minds)
        assert not [e for e in events if e["kind"] == "action_rejected" and e["data"]["stage"] == "submit"]
    assert sum(m.backend.stats["calls"] for m in minds.values()) == 36
    assert sum(m.backend.stats["fallbacks"] for m in minds.values()) == 0


def test_garbage_from_the_model_falls_back_to_rules(server):
    s = server(lambda p: "I think they should probably rest?")
    world = World.from_file(PROTO, seed=1)
    minds = build_minds(world, {"ada": "local"}, LLMOptions(local_model="tiny", local_url=s.url, local_talk=False))
    for _ in range(5):
        step(world, minds)
    assert minds["ada"].backend.stats["fallbacks"] == 5 and world.turn == 5


def test_a_recorded_run_replays_without_a_server(server, tmp_path):
    import itertools
    from civsim.mind.llm import cassette
    turn = itertools.count()

    def reply(prompt):                                   # answers vary call by call, not by prompt
        if "Options:" not in prompt:
            return "Hello there."
        n = prompt.split("Options:")[1].count("\n") - 2
        return json.dumps({"choices": [1 + next(turn) % max(1, n)], "feeling": 2})
    s = server(reply)
    tape = tmp_path / "run.cassette.jsonl"
    a = World.from_file(PROTO, seed=1)
    ma = build_minds(a, "local", LLMOptions(local_model="tiny", local_url=s.url, record_llm=str(tape)))
    for _ in range(10):
        step(a, ma)
    calls = len(s.requests)
    assert calls and len(cassette.read(tape)) == calls

    b = World.from_file(PROTO, seed=1)                   # no server at this address
    mb = build_minds(b, "local", LLMOptions(local_model="tiny", local_url="http://127.0.0.1:9", replay_llm=str(tape)))
    for _ in range(10):
        step(b, mb)
    assert b.state_hash() == a.state_hash()
    assert sum(m.backend.stats["fallbacks"] for m in mb.values()) == 0
    tape_b = next(iter(mb.values())).backend.client.cassette
    assert tape_b.misses == 0 and tape_b.hits == calls
    assert "distinct prompts" in cassette.summary(tape) and "0 of those answered differently" in cassette.diff(tape, tape)


def test_a_prompt_missing_from_the_cassette_falls_back_to_rules(tmp_path):
    tape = tmp_path / "empty.jsonl"
    tape.write_text("")
    w = World.from_file(PROTO, seed=1)
    m = build_minds(w, {"ada": "local"}, LLMOptions(local_model="tiny", local_url="http://127.0.0.1:9",
                                                    replay_llm=str(tape), local_talk=False))
    for _ in range(3):
        step(w, m)
    assert m["ada"].backend.stats["fallbacks"] == 3 and m["ada"].backend.client.cassette.misses == 3
