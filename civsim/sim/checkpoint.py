"""Checkpoints: save a running world and its minds to disk, and pick the run up again later.

A checkpoint is a gzipped pickle of the world, every mind (memories, plans, relationships, random
generator states) and the run settings. Model clients are not saved: they hold API keys and network
settings. Each one is stored as a reference to its kind ("local", "decisions", ...) and reconnected
on load from the run settings, so a resumed run talks to whatever model server is configured now.

Pickles are tied to the code that wrote them, so loading is made forgiving (L2 of docs/longrun-plan.md):
- every dataclass in the loaded state gets defaults for fields it lacks (fields added since it was saved), and
  classes may list defaults for other late attributes in `PERSIST_DEFAULTS`;
- `RENAMES` maps a moved or renamed class's old (module, name) to its new place;
- `MIGRATIONS[n]` upgrades a loaded state from format n to n+1 (for changes defaults can't express); bump
  `FORMAT` when adding one. Older formats load through them; newer ones are refused.
`tests/checkpoints/` keeps checkpoints written by older code; the tests load them every run.
Only load checkpoints you made yourself; unpickling runs code.
"""
from __future__ import annotations

import gzip
import io
import os
import pickle
from dataclasses import asdict
from pathlib import Path

FORMAT = 1
PREFIX = "turn-"
RENAMES: dict[tuple[str, str], tuple[str, str]] = {}    # (old module, old name) -> (new module, new name)
MIGRATIONS: dict = {}                                   # format n -> fn(state) -> state at format n + 1


class _Saver(pickle.Pickler):
    def __init__(self, f, clients):
        super().__init__(f, protocol=pickle.HIGHEST_PROTOCOL)
        self.clients = clients

    def persistent_id(self, obj):
        kind = self.clients.kind_of(obj) if self.clients is not None else None
        return ("client", kind) if kind else None


class _Loader(pickle.Unpickler):
    def __init__(self, f, clients):
        super().__init__(f)
        self.clients = clients

    def find_class(self, module, name):
        module, name = RENAMES.get((module, name), (module, name))
        return super().find_class(module, name)

    def persistent_load(self, pid):
        tag, kind = pid
        if tag != "client":
            raise pickle.UnpicklingError(f"unknown reference {pid!r}")
        return self.clients.get(kind)


def save(path: str | Path, world, minds, backend, llm, extra: dict | None = None) -> Path:
    """Write a checkpoint atomically (a crash mid-write never leaves a half-written file)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    clients = getattr(getattr(minds, "_factory", None), "clients", None)
    for m in minds.values():
        settle = getattr(m.backend, "settle", None)
        if settle:
            settle()                                    # finish or drop in-flight model calls
    state = {
        "format": FORMAT, "turn": world.turn, "world": world,
        "minds": dict(minds), "count": getattr(minds, "_count", len(minds)),
        "retired": list(getattr(minds, "retired", [])),
        "attention": getattr(minds, "attention", None),
        "backend": backend, "llm": asdict(llm), "extra": extra or {},
    }
    buf = io.BytesIO()
    pickle.dump({"format": FORMAT, "turn": world.turn, "llm": state["llm"]}, buf)   # small header first
    _Saver(buf, clients).dump(state)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with gzip.open(tmp, "wb", compresslevel=5) as f:
        f.write(buf.getvalue())
    os.replace(tmp, path)
    return path


def load(path: str | Path, llm=None):
    """Returns (world, minds, backend, llm, extra). Pass `llm` to override saved model settings
    (for example a different --local-model); otherwise the saved ones are used."""
    from civsim.sim.runner import LLMOptions, Clients, Minds, mind_factory
    with gzip.open(path, "rb") as f:
        head = pickle.load(f)
        fmt = head.get("format")
        if not isinstance(fmt, int) or fmt > FORMAT or any(n not in MIGRATIONS for n in range(fmt, FORMAT)):
            raise ValueError(f"{path} is checkpoint format {fmt}; this code reads formats up to {FORMAT}")
        llm = llm or LLMOptions(**{k: v for k, v in head["llm"].items() if k in LLMOptions.__dataclass_fields__})
        clients = Clients(llm)
        state = _Loader(f, clients).load()
    for n in range(fmt, FORMAT):
        state = MIGRATIONS[n](state)
    fill_defaults(state)
    minds = Minds(mind_factory(state["backend"], llm, clients))
    minds.update(state["minds"])
    minds._count = state["count"]
    minds.retired = state["retired"]
    minds.attention = state.get("attention")
    return state["world"], minds, state["backend"], llm, state["extra"]


def fill_defaults(root) -> int:
    """Give every object reachable from root the attributes its class has since gained: dataclass fields with
    defaults, and `PERSIST_DEFAULTS` ({name: factory}) on any class. Returns how many attributes were filled."""
    import dataclasses
    filled, seen, stack = 0, set(), [root]
    atoms = (str, bytes, int, float, bool, type(None))
    while stack:
        obj = stack.pop()
        if isinstance(obj, atoms) or id(obj) in seen:
            continue
        seen.add(id(obj))
        if isinstance(obj, dict):
            stack.extend(obj.values())
            continue
        if isinstance(obj, (list, tuple, set, frozenset)):
            stack.extend(obj)
            continue
        d = getattr(obj, "__dict__", None)
        if d is None:
            continue
        cls = type(obj)
        if dataclasses.is_dataclass(cls):
            for fl in dataclasses.fields(cls):
                if fl.name not in d:
                    if fl.default_factory is not dataclasses.MISSING:
                        d[fl.name] = fl.default_factory(); filled += 1
                    elif fl.default is not dataclasses.MISSING:
                        d[fl.name] = fl.default; filled += 1
        for name, make in getattr(cls, "PERSIST_DEFAULTS", {}).items():
            if name not in d:
                d[name] = make() if callable(make) else make; filled += 1
        stack.extend(d.values())
    return filled


def checkpoint_path(directory: str | Path, turn: int) -> Path:
    return Path(directory) / f"{PREFIX}{turn:09d}.ckpt"


def latest(directory: str | Path) -> Path | None:
    found = sorted(Path(directory).glob(f"{PREFIX}*.ckpt"))
    return found[-1] if found else None


def prune(directory: str | Path, keep: int) -> None:
    """Keep the newest `keep` checkpoints, plus one per 10,000 turns as a long-term trail."""
    found = sorted(Path(directory).glob(f"{PREFIX}*.ckpt"))
    trail = {}
    for p in found:
        turn = int(p.stem[len(PREFIX):])
        trail.setdefault(turn // 10_000, p)
    for p in found[:-keep] if keep > 0 else []:
        if p not in trail.values():
            p.unlink(missing_ok=True)
