"""Record a run's model replies and play them back (VCR-style cassettes) for local models.

    python -m civsim.sim.runner --backend planner --local-model qwen2.5:7b-instruct --turns 60 --record-llm runs/a.cassette.jsonl
    python -m civsim.sim.runner --backend planner --local-model qwen2.5:7b-instruct --turns 60 --replay-llm runs/a.cassette.jsonl

Replaying needs no model server: the same prompts get the same replies, so a planner run repeats exactly (rule bots
are seeded, and the world is deterministic given its minds' actions). A prompt the cassette doesn't hold (the code
or prompt changed) is a model failure, so that mind falls back to the rule bot for the turn, as with any failure;
`misses` counts them. With --record-llm and --replay-llm on the same file, held replies are played and new prompts
go to the model and are added (fill in what changed).

    python -m civsim.mind.llm.cassette show runs/a.cassette.jsonl          # calls, prompts, replies by model
    python -m civsim.mind.llm.cassette diff runs/a.cassette.jsonl runs/b.cassette.jsonl
        # the same prompts answered differently (another model, temperature or Ollama version)

One JSON line per reply: {"key", "model", "system", "user", "max_tokens", "schema", "reply"}. The key is a hash of
everything sent but the temperature. A prompt asked more than once keeps each reply, played back in order.
"""
from __future__ import annotations

import hashlib
import json
import sys
import threading
from collections import defaultdict
from pathlib import Path


def key_of(model: str, system: str, user: str, schema, max_tokens: int) -> str:
    blob = json.dumps([model, system, user, schema, max_tokens], sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode()).hexdigest()[:24]


def read(path) -> list[dict]:
    p = Path(path)
    if not p.exists():
        return []
    return [json.loads(x) for x in p.read_text().splitlines() if x.strip()]


class Cassette:
    """Replies by prompt key. `record`: append new replies to the file; `replay`: answer from the file."""

    def __init__(self, path, record: bool = False, replay: bool = False):
        self.path, self.record, self.replay = Path(path), record, replay
        self.held: dict[str, list[str]] = defaultdict(list)
        for r in read(self.path) if replay else []:
            self.held[r["key"]].append(r["reply"])
        self.played: dict[str, int] = defaultdict(int)
        self.hits = self.misses = self.recorded = 0
        self._lock = threading.Lock()
        if record:
            self.path.parent.mkdir(parents=True, exist_ok=True)

    def __getstate__(self):                       # pickles as its settings; reloads what's on disk
        return {"path": str(self.path), "record": self.record, "replay": self.replay}

    def __setstate__(self, st):
        self.__init__(st["path"], st["record"], st["replay"])

    def lookup(self, key: str) -> str | None:
        with self._lock:
            replies = self.held.get(key)
            if not replies:
                self.misses += 1
                return None
            i = self.played[key]
            self.played[key] = i + 1
            self.hits += 1
            return replies[min(i, len(replies) - 1)]         # asked more often than recorded: the last again

    def add(self, key: str, model: str, system: str, user: str, schema, max_tokens: int, reply: str) -> None:
        line = json.dumps({"key": key, "model": model, "system": system, "user": user, "max_tokens": max_tokens,
                           "schema": schema, "reply": reply})
        with self._lock:
            with self.path.open("a") as f:
                f.write(line + "\n")
            self.recorded += 1
            if self.replay:                             # filling in: count it as played
                self.held[key].append(reply)
                self.played[key] += 1

    def stats(self) -> dict:
        return {"hits": self.hits, "misses": self.misses, "recorded": self.recorded}


def summary(path) -> str:
    rs = read(path)
    by_model: dict = defaultdict(lambda: {"calls": 0, "prompts": set(), "in": 0, "out": 0})
    for r in rs:
        m = by_model[r["model"]]
        m["calls"] += 1
        m["prompts"].add(r["key"])
        m["in"] += len(r["system"]) + len(r["user"])
        m["out"] += len(r["reply"])
    lines = [f"{path}: {len(rs)} replies"]
    for name, m in sorted(by_model.items()):
        lines.append(f"  {name}: {m['calls']} calls, {len(m['prompts'])} distinct prompts, "
                     f"~{m['in'] // max(1, m['calls'])} chars in, ~{m['out'] // max(1, m['calls'])} chars out a call")
    kinds = defaultdict(int)
    for r in rs:
        kinds[r["system"][:60]] += 1
    lines.append("  by system prompt:")
    lines += [f"    {n:5}  {s!r}" for s, n in sorted(kinds.items(), key=lambda kv: -kv[1])[:10]]
    return "\n".join(lines)


def diff(path_a, path_b, show: int = 5) -> str:
    a, b = defaultdict(list), defaultdict(list)
    for r in read(path_a):
        a[r["key"]].append(r)
    for r in read(path_b):
        b[r["key"]].append(r)
    both = sorted(set(a) & set(b))
    changed = [k for k in both if a[k][0]["reply"] != b[k][0]["reply"]]
    lines = [f"prompts: {len(a)} in a, {len(b)} in b, {len(both)} in both; {len(changed)} of those answered differently"]
    for k in changed[:show]:
        ra, rb = a[k][0], b[k][0]
        lines += [f"--- {k} ({ra['model']}) ...{ra['user'][-160:]!r}", f"  a: {ra['reply'][:240]!r}",
                  f"  b: {rb['reply'][:240]!r}"]
    return "\n".join(lines)


def main(argv=None) -> None:
    argv = list(sys.argv[1:] if argv is None else argv)
    if len(argv) == 2 and argv[0] == "show":
        print(summary(argv[1]))
    elif len(argv) == 3 and argv[0] == "diff":
        print(diff(argv[1], argv[2]))
    else:
        raise SystemExit("usage: python -m civsim.mind.llm.cassette show FILE | diff A B")


if __name__ == "__main__":
    main()
