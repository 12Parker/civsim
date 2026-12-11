"""Minimal REST clients for the Gemini Decisions API and (optionally) text generation.

Standard library only. The API key is read from the GEMINI_API_KEY environment variable.
Docs: POST https://generativelanguage.googleapis.com/v1beta/decisions
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from collections import deque
from dataclasses import dataclass, field

BASE_URL = "https://generativelanguage.googleapis.com/v1beta"
DECISION_MODEL = "gemini-decision-1"
PRICE_PER_M_INPUT = 0.10      # USD per 1M input tokens for gemini-decision-1; output is free


class DecisionsError(RuntimeError):
    pass


@dataclass
class Usage:
    requests: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    errors: int = 0
    price_per_m: float = PRICE_PER_M_INPUT        # 0 for local models

    @property
    def cost_usd(self) -> float:
        return self.input_tokens / 1e6 * self.price_per_m

    def to_dict(self) -> dict:
        return {"requests": self.requests, "input_tokens": self.input_tokens,
                "output_tokens": self.output_tokens, "errors": self.errors,
                "cost_usd": round(self.cost_usd, 5)}


@dataclass
class TokenBucket:
    """Keeps requests under a tokens-per-minute budget (free tier: 50,000 TPM, 200 RPM)."""
    tokens_per_minute: int | None = None
    requests_per_minute: int | None = None
    _log: deque = field(default_factory=deque)

    def wait(self, estimated_tokens: int) -> None:
        if not (self.tokens_per_minute or self.requests_per_minute):
            return
        while True:
            now = time.monotonic()
            while self._log and now - self._log[0][0] > 60:
                self._log.popleft()
            used = sum(t for _, t in self._log)
            ok_tokens = not self.tokens_per_minute or used + estimated_tokens <= self.tokens_per_minute
            ok_reqs = not self.requests_per_minute or len(self._log) < self.requests_per_minute
            if (ok_tokens and ok_reqs) or not self._log:
                self._log.append((now, estimated_tokens))
                return
            time.sleep(min(5.0, 60 - (now - self._log[0][0]) + 0.05))


def _post(url: str, body: dict, api_key: str, timeout: float) -> dict:
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json", "x-goog-api-key": api_key})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read())


class DecisionsClient:
    def __init__(self, api_key: str | None = None, model: str = DECISION_MODEL, timeout: float = 15.0,
                 retries: int = 3, tokens_per_minute: int | None = None, requests_per_minute: int | None = None):
        self.api_key = api_key or os.environ.get("GEMINI_API_KEY")
        if not self.api_key:
            raise DecisionsError("GEMINI_API_KEY is not set")
        self.model = model
        self.timeout = timeout
        self.retries = retries
        self.usage = Usage()
        self.bucket = TokenBucket(tokens_per_minute, requests_per_minute)

    def create(self, input: str | list, questions: dict) -> dict:
        body = {"model": self.model, "input": input, "questions": questions}
        estimate = len(json.dumps(body)) // 4
        delay = 1.0
        for attempt in range(self.retries + 1):
            self.bucket.wait(estimate)
            try:
                result = _post(f"{BASE_URL}/decisions", body, self.api_key, self.timeout)
            except urllib.error.HTTPError as e:
                detail = e.read().decode(errors="replace")[:500]
                retryable = e.code == 429 or e.code >= 500
                if retryable and attempt < self.retries:
                    time.sleep(float(e.headers.get("Retry-After") or delay))
                    delay *= 2
                    continue
                self.usage.errors += 1
                raise DecisionsError(f"HTTP {e.code}: {detail}") from e
            except (urllib.error.URLError, TimeoutError) as e:
                if attempt < self.retries:
                    time.sleep(delay)
                    delay *= 2
                    continue
                self.usage.errors += 1
                raise DecisionsError(f"network error: {e}") from e
            usage = result.get("usage", {})
            self.usage.requests += 1
            self.usage.input_tokens += usage.get("total_input_tokens", estimate)
            self.usage.output_tokens += usage.get("total_output_tokens", 0)
            return result
        raise DecisionsError("unreachable")


class GeminiTextClient:
    """Optional: short in-character lines for `talk`. Model id is configurable."""

    def __init__(self, model: str, api_key: str | None = None, timeout: float = 15.0):
        self.api_key = api_key or os.environ.get("GEMINI_API_KEY")
        if not self.api_key:
            raise DecisionsError("GEMINI_API_KEY is not set")
        self.model = model
        self.timeout = timeout
        self.usage = Usage()

    def generate(self, prompt: str, max_tokens: int = 60) -> str:
        body = {"contents": [{"role": "user", "parts": [{"text": prompt}]}],
                "generationConfig": {"maxOutputTokens": max_tokens, "temperature": 0.9}}
        try:
            result = _post(f"{BASE_URL}/models/{self.model}:generateContent", body, self.api_key, self.timeout)
        except (urllib.error.URLError, TimeoutError) as e:
            self.usage.errors += 1
            raise DecisionsError(f"text generation failed: {e}") from e
        meta = result.get("usageMetadata", {})
        self.usage.requests += 1
        self.usage.input_tokens += meta.get("promptTokenCount", 0)
        self.usage.output_tokens += meta.get("candidatesTokenCount", 0)
        parts = result["candidates"][0]["content"]["parts"]
        return "".join(p.get("text", "") for p in parts).strip()
