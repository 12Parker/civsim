"""Local LLM minds: any model served on your own machine picks from the world's legal options.

Works with Ollama's native API (default, http://localhost:11434) and with any OpenAI-compatible
server (LM Studio, llama.cpp server, vLLM, or Ollama's /v1) via api="openai".

It speaks the same interface as the Gemini Decisions client (`create(input, questions)`), so the
same backend handles sampling, repeat penalties, mood, memory ratings and the rule-bot fallback.
A generative model can't return probabilities, so it is asked for its top three options in order,
which become weights of 0.6 / 0.25 / 0.15.
"""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.request

from civsim.mind.llm.client import DecisionsError, Usage

OLLAMA_URL = "http://localhost:11434"
DEFAULT_MODEL = "gemma4"
RANK_WEIGHTS = (0.6, 0.25, 0.15)
KEEP_ALIVE = "30m"          # A3 of docs/research-ideas.md: keep the model loaded between bursts (Ollama's default is
                            # 5 minutes, and a second model loading in between could push the first one out)
SYSTEM = ("You decide what one person in a small simulated world does next. Stay true to their personality, "
          "feelings and needs. Reply with JSON only.")
SCHEMA = {
    "type": "object",
    "properties": {
        "choices": {"type": "array", "items": {"type": "integer"}, "minItems": 1, "maxItems": 3},
        "feeling": {"type": "integer", "minimum": 0, "maximum": 4},
        "memories": {"type": "array", "items": {"type": "integer", "minimum": 0, "maximum": 4}},
    },
    "required": ["choices", "feeling"],
}


def build_prompt(input_text: str, questions: dict) -> tuple[str, list[str], list[str]]:
    """The user prompt, the option keys in numbered order, and the memory question keys."""
    action = questions["action"]
    keys = list(action["criteria"])
    lines = [input_text, "", action["instructions"], "", "Options:"]
    lines += [f"{i}. {action['criteria'][k]}" for i, k in enumerate(keys, 1)]
    mem_keys = [k for k in questions if k.startswith("mem_")]
    ask = ['"choices": the numbers of up to three options this person would most plausibly pick, best first',
           '"feeling": how they feel overall, from 0 (miserable) to 4 (happy)']
    if mem_keys:
        lines += ["", "Things that just happened to them:"]
        for i, k in enumerate(mem_keys, 1):
            quoted = re.search(r'"(.*)"', questions[k]["instructions"])
            lines.append(f"{i}. {quoted.group(1) if quoted else questions[k]['instructions']}")
        ask.append('"memories": for each thing that just happened, in order, how memorable it is for them, '
                   'from 0 (forgettable) to 4 (unforgettable)')
    lines += ["", "Answer with a JSON object with " + "; ".join(ask) + "."]
    return "\n".join(lines), keys, mem_keys


def parse_reply(text: str) -> dict:
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise DecisionsError(f"no JSON in the model's reply: {text[:120]!r}")
    try:
        return json.loads(text[start:end + 1])
    except json.JSONDecodeError as e:
        raise DecisionsError(f"bad JSON in the model's reply: {text[:120]!r}") from e


class LocalChoiceClient:
    def __init__(self, model: str = DEFAULT_MODEL, base_url: str | None = None, api: str = "ollama",
                 temperature: float = 0.8, timeout: float = 120.0, think: bool | None = None):
        if api not in ("ollama", "openai"):
            raise DecisionsError(f"unknown local api '{api}' (use 'ollama' or 'openai')")
        self.model, self.api = model, api
        self.base_url = (base_url or OLLAMA_URL).rstrip("/")
        self.temperature, self.timeout = temperature, timeout
        self.usage = Usage(price_per_m=0.0)
        self._schema_ok = True
        self.think = think          # B2: thinking on or off for models that have it (None: the model's default)

    # ------------------------------------------------------------ transport

    def _http(self, path: str, body: dict | None = None) -> dict:
        req = urllib.request.Request(self.base_url + path, method="POST" if body is not None else "GET",
                                     data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return json.loads(resp.read())
        except urllib.error.HTTPError as e:
            raise DecisionsError(f"HTTP {e.code} from {self.base_url}{path}: {e.read().decode(errors='replace')[:300]}") from e
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            raise DecisionsError(f"can't reach the local model server at {self.base_url} ({e})") from e

    def _chat(self, system: str, user: str, schema: dict | None, max_tokens: int) -> str:
        cas = self.__dict__.get("cassette")             # dev: recorded replies (civsim.mind.llm.cassette)
        if cas is None:
            return self._chat_live(system, user, schema, max_tokens)
        from civsim.mind.llm.cassette import key_of
        key = key_of(self.model, system, user, schema, max_tokens)
        if cas.replay:
            held = cas.lookup(key)
            if held is not None:
                self.usage.requests += 1
                return held
            if not cas.record:
                self.usage.errors += 1
                raise DecisionsError("this prompt isn't on the cassette (the prompt or the world changed)")
        text = self._chat_live(system, user, schema, max_tokens)
        if cas.record:
            cas.add(key, self.model, system, user, schema, max_tokens, text)
        return text

    def _chat_live(self, system: str, user: str, schema: dict | None, max_tokens: int) -> str:
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        try:
            if self.api == "ollama":
                body = {"model": self.model, "messages": messages, "stream": False,
                        "options": {"temperature": self.temperature, "num_predict": max_tokens}}
                if schema and self._schema_ok:
                    body["format"] = schema
                if self.think is not None:
                    body["think"] = self.think
                keep = self.__dict__.get("keep_alive", KEEP_ALIVE)   # (clients saved before A3 have none)
                if keep is not None:
                    body["keep_alive"] = keep
                for _ in range(2):
                    try:
                        r = self._http("/api/chat", body)
                        break
                    except DecisionsError as e:
                        msg = str(e).lower()
                        if "think" in body and "think" in msg:
                            self.think = None        # B2: this model has no thinking to turn on or off
                            body.pop("think")
                        elif "format" in body and "structured output" in msg:
                            self._schema_ok = False  # B3: e.g. Ollama's MLX runner: rely on the prompt and parsing
                            body.pop("format")
                        else:
                            raise
                else:
                    r = self._http("/api/chat", body)
                self.usage.input_tokens += r.get("prompt_eval_count", 0)
                self.usage.output_tokens += r.get("eval_count", 0)
                text = r["message"]["content"]
            else:
                body = {"model": self.model, "messages": messages, "temperature": self.temperature,
                        "max_tokens": max_tokens}
                if schema and self._schema_ok:
                    body["response_format"] = {"type": "json_schema",
                                               "json_schema": {"name": "decision", "schema": schema}}
                try:
                    r = self._http("/chat/completions", body)
                except DecisionsError as e:
                    if "HTTP 400" not in str(e) or "response_format" not in body:
                        raise
                    self._schema_ok = False          # this server doesn't take schemas: rely on the prompt
                    body.pop("response_format")
                    r = self._http("/chat/completions", body)
                u = r.get("usage") or {}
                self.usage.input_tokens += u.get("prompt_tokens", 0)
                self.usage.output_tokens += u.get("completion_tokens", 0)
                text = r["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as e:
            self.usage.errors += 1
            raise DecisionsError(f"unexpected reply shape from the local server: {e}") from e
        except DecisionsError:
            self.usage.errors += 1
            raise
        self.usage.requests += 1
        return text or ""

    def check(self) -> None:
        """Fail early, with a useful message, if the server or the model isn't there."""
        cas = self.__dict__.get("cassette")
        if cas is not None and cas.replay and not cas.record:
            return                                     # replaying a cassette needs no server
        if self.api == "ollama":
            names = [m.get("name", "") for m in self._http("/api/tags").get("models", [])]
            if not any(n == self.model or n.split(":")[0] == self.model for n in names):
                have = ", ".join(names) or "none"
                raise DecisionsError(f"model '{self.model}' isn't pulled in Ollama (installed: {have}). "
                                     f"Run: ollama pull {self.model}")
        else:
            self._http("/models")

    # ------------------------------------------------------------ the two things minds need

    def create(self, input, questions: dict) -> dict:
        text_in = input if isinstance(input, str) else json.dumps(input)
        prompt, keys, mem_keys = build_prompt(text_in, questions)
        reply = parse_reply(self._chat(SYSTEM, prompt, SCHEMA, max_tokens=120))
        picks = []
        for c in reply.get("choices") or []:
            if isinstance(c, (int, float)) and not isinstance(c, bool) and 1 <= int(c) <= len(keys) \
                    and keys[int(c) - 1] not in picks:
                picks.append(keys[int(c) - 1])
        if not picks:
            self.usage.errors += 1
            raise DecisionsError(f"the model chose no valid option: {reply}")
        weights = RANK_WEIGHTS[:len(picks)]
        probs = {k: 0.0 for k in keys}
        for k, w in zip(picks, weights):
            probs[k] = w / sum(weights)
        answers = {"action": {"type": "choice", "choice": picks[0], "probabilities": probs,
                              "confidence": probs[picks[0]]}}
        feeling = reply.get("feeling")
        if "feeling" in questions and isinstance(feeling, (int, float)) and not isinstance(feeling, bool):
            answers["feeling"] = {"type": "score", "score": float(max(0, min(4, feeling)))}
        ratings = reply.get("memories") if isinstance(reply.get("memories"), list) else []
        for k, r in zip(mem_keys, ratings):
            if isinstance(r, (int, float)) and not isinstance(r, bool):
                answers[k] = {"type": "score", "score": float(max(0, min(4, r)))}
        return {"answers": answers}

    def complete_json(self, system: str, user: str, schema: dict | None = None, max_tokens: int = 400) -> dict:
        """One free-form JSON reply (used by planning minds)."""
        return parse_reply(self._chat(system, user, schema, max_tokens))

    def generate(self, prompt: str, max_tokens: int = 60) -> str:
        text = self._chat("You write one short line of dialogue. Output only the line.", prompt, None, max_tokens)
        return re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip().splitlines()[0] if text.strip() else ""
