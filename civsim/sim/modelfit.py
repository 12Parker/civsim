"""Do the configured local models fit? (an idea from the brains bench, docs/day-ideas.md)

A 23 GB model on a 48 GB machine failed silently when another model already held the memory: every reply came
back empty. At start and then every CHECK_SECONDS, the live server asks the Ollama server which models it has and
how big they are, adds up the ones this run uses, and warns on /health when they don't all fit in RAM (with room
for the rest of the machine) or when one isn't there at all.
"""
from __future__ import annotations

import json
import os
import urllib.request

CHECK_SECONDS = 600
HEADROOM = 0.8              # models may use this share of the machine's memory


def ram_bytes() -> int | None:
    try:
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    except (ValueError, OSError, AttributeError):
        return None


def sizes(url: str, timeout: float = 3.0) -> dict[str, int]:
    with urllib.request.urlopen(url.rstrip("/") + "/api/tags", timeout=timeout) as r:
        return {m["name"]: int(m.get("size", 0)) for m in json.loads(r.read()).get("models", [])}


def loaded(url: str, timeout: float = 3.0) -> dict[str, int]:
    """A3: the models the Ollama server holds in memory now, and their size there."""
    with urllib.request.urlopen(url.rstrip("/") + "/api/ps", timeout=timeout) as r:
        return {m["name"]: int(m.get("size", 0)) for m in json.loads(r.read()).get("models", [])}


def unloaded(models: list[str], held: dict[str, int]) -> list[str]:
    """A3: configured models that aren't in memory (after a run has started: something pushed them out)."""
    names = {k if ":" in k else k + ":latest" for k in held}
    return [m for m in dict.fromkeys(models) if m and (m if ":" in m else m + ":latest") not in names]


def warnings(models: list[str], have: dict[str, int], ram: int | None) -> list[str]:
    out = []
    want = [m for m in dict.fromkeys(models) if m]
    norm = {k if ":" in k else k + ":latest": v for k, v in have.items()}
    found = {}
    for m in want:
        key = m if ":" in m else m + ":latest"
        if key not in norm:
            out.append(f"the model {m} isn't on the model server (ollama pull {m})")
        else:
            found[m] = norm[key]
    total = sum(found.values())
    if ram and total > HEADROOM * ram:
        out.append(f"the models ({', '.join(found)}) take {total / 1e9:.0f} GB, more than fits beside the rest in "
                   f"{ram / 1e9:.0f} GB of memory: calls may come back empty")
    return out


def check(llm) -> list[str]:
    """Warnings for a run's model options (local Ollama only); [] when it can't tell."""
    if getattr(llm, "fake", False) or getattr(llm, "local_api", "ollama") != "ollama":
        return []
    url = llm.local_url or os.environ.get("OLLAMA_HOST") or "http://127.0.0.1:11434"
    if not url.startswith("http"):
        url = "http://" + url
    try:
        have = sizes(url)
    except Exception:                                  # noqa: BLE001 - no server, or not Ollama: nothing to say
        return []
    out = warnings([llm.local_model, llm.small_model, *(getattr(llm, "band_models", None) or {}).values()],
                   have, ram_bytes())
    if not out and llm.small_model and llm.small_model != llm.local_model:
        try:
            gone = unloaded([llm.local_model, llm.small_model], loaded(url))
        except Exception:                              # noqa: BLE001 - an older server without /api/ps
            gone = []
        if len(gone) == 1:                             # one of two in memory: they are taking turns
            out.append(f"{gone[0]} isn't loaded while the other model is: the two may be pushing each other out "
                       f"(start Ollama with OLLAMA_MAX_LOADED_MODELS=2)")
    return out
