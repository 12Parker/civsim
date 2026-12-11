"""Warning when the configured local models don't fit in memory, or aren't there."""
from civsim.sim import modelfit
from civsim.sim.runner import LLMOptions

GB = 10 ** 9


def test_models_that_do_not_fit_or_are_missing_are_warned_of():
    have = {"qwen3.6:35b-a3b-q4_K_M": 23 * GB, "qwen2.5:3b-instruct": 2 * GB, "gemma4:latest": 9 * GB}
    assert modelfit.warnings(["qwen3.6:35b-a3b-q4_K_M", "qwen2.5:3b-instruct"], have, 48 * GB) == []
    w = modelfit.warnings(["qwen3.6:35b-a3b-q4_K_M", "qwen2.5:3b-instruct"], have, 24 * GB)
    assert len(w) == 1 and "25 GB" in w[0] and "empty" in w[0]
    assert "ollama pull qwen3.5:9b" in modelfit.warnings(["qwen3.5:9b", None], have, 48 * GB)[0]
    assert modelfit.warnings(["gemma4"], have, 48 * GB) == []                # a bare name means :latest


def test_no_server_means_nothing_to_say():
    assert modelfit.check(LLMOptions(local_url="http://127.0.0.1:9")) == []
    assert modelfit.check(LLMOptions(fake=True)) == []
    assert modelfit.ram_bytes() is None or modelfit.ram_bytes() > GB


def test_a_model_pushed_out_of_memory_is_named():
    held = {"qwen3.6:35b-a3b-q4_K_M": 25 * GB}
    assert modelfit.unloaded(["qwen3.6:35b-a3b-q4_K_M", "qwen2.5:3b-instruct", None], held) == ["qwen2.5:3b-instruct"]
    assert modelfit.unloaded(["gemma4"], {"gemma4:latest": 1}) == []


def test_requests_ask_ollama_to_keep_the_model_loaded(monkeypatch):
    from civsim.mind.llm import local
    sent = []
    c = local.LocalChoiceClient("m")
    monkeypatch.setattr(c, "_http", lambda path, body=None: sent.append(body) or {"message": {"content": "{}"}})
    c._chat_live("s", "u", None, 10)
    assert sent[0]["keep_alive"] == local.KEEP_ALIVE
    c.keep_alive = None
    c._chat_live("s", "u", None, 10)
    assert "keep_alive" not in sent[1]
