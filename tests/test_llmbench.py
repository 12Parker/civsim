"""S1 of docs/llm-scale-plan.md: the LLM throughput benchmark, against a stand-in Ollama server."""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from civsim.sim import llmbench

ROOT = Path(__file__).resolve().parents[1]


class FakeOllama(BaseHTTPRequestHandler):
    seen: list = []

    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        FakeOllama.seen.append(body)
        time.sleep(0.02)
        journal = "journal" in body["messages"][0]["content"]
        content = ({"entry": "A day.", "intention": "Rest.", "feeling": 2, "aspiration": "Live.", "projects": [],
                    "belief_changes": []} if journal else
                   {"thought": "Hm.", "plan": "Eat", "steps": [{"do": "eat", "item": "berries"}], "feeling": 2})
        out = json.dumps({"message": {"content": json.dumps(content)}, "prompt_eval_count": 1000, "eval_count": 50,
                          "prompt_eval_duration": 2e9, "eval_duration": 1e9, "load_duration": 0}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)


def test_captures_plan_and_reflection_prompts_from_real_people():
    ps = llmbench.capture(str(ROOT / "worlds" / "realm-pair.json"), 2, 20, 1)
    assert [p["kind"] for p in ps] == ["plan", "journal", "plan", "journal"]
    assert all(len(p["user"]) > 1000 and p["schema"] for p in ps)


def test_bench_sends_minds_requests_and_reports_rates():
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), FakeOllama)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        ps = llmbench.capture(str(ROOT / "worlds" / "realm-pair.json"), 2, 20, 1)
        r = llmbench.bench(f"http://127.0.0.1:{httpd.server_port}", "m", ps, 2)
    finally:
        httpd.shutdown()
    assert r["requests"] == 4 and r["failed"] == 0 and r["usable"] == 4
    assert r["prompt_tokens"]["plan"] == 1000 and r["prompt_tokens_per_second"] == 500.0 and r["output_tokens_per_second"] == 50.0
    sent = FakeOllama.seen[-1]
    assert sent["model"] == "m" and sent["format"] and sent["options"]["num_predict"] in (400, 800)   # as minds send them


def test_an_empty_reply_counts_as_a_failure_with_its_reason(monkeypatch):
    class Resp:
        def __init__(self, body): self.body = body
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self): return json.dumps(self.body).encode()
    p = {"kind": "plan", "schema": {}, "system": "s", "user": "u"}
    monkeypatch.setattr(llmbench.urllib.request, "urlopen",
                        lambda *a, **k: Resp({"message": {"content": ""}, "done_reason": "load"}))
    r = llmbench.ask("http://x", "m", p)
    assert not r["ok"] and "empty reply" in r["error"]
    monkeypatch.setattr(llmbench.urllib.request, "urlopen", lambda *a, **k: Resp({"error": "model failed to load"}))
    assert llmbench.ask("http://x", "m", p)["error"] == "model failed to load"
