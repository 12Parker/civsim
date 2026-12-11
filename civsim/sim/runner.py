"""Turn loop and CLI.

    python -m civsim.sim.runner --turns 200 --seed 1 --log runs/rule.jsonl
    python -m civsim.sim.runner --backend decisions --turns 50 --free-tier     # needs GEMINI_API_KEY
    python -m civsim.sim.runner --backend ada=decisions,bram=rule,cleo=rule    # mix per person
    python -m civsim.sim.runner --backend decisions --fake                     # offline, no key
"""
from __future__ import annotations

import argparse
import os
import time
from dataclasses import dataclass
from pathlib import Path

from civsim.env import load_dotenv
from civsim.mind.backends.decisions_bot import DecisionsBackend
from civsim.mind.backends.random_bot import RandomBackend
from civsim.mind.backends.rule_bot import RuleBackend
from civsim.mind.llm.client import DecisionsError
from civsim.mind.mind import Mind
from civsim.protocol.actions import Action
from civsim.sim.log import TurnLogger
from civsim.world.world import World

DEFAULT_WORLD = Path(__file__).resolve().parents[2] / "worlds" / "realm-pair.json"
BACKENDS = ("random", "rule", "decisions", "local", "planner")
FREE_TIER_TPM, FREE_TIER_RPM = 45_000, 180    # a little under the documented 50K TPM / 200 RPM


@dataclass
class LLMOptions:
    fake: bool = False
    temperature: float = 0.7
    repeat_penalty: float = 0.6
    talk_model: str | None = None
    tokens_per_minute: int | None = None
    requests_per_minute: int | None = None
    min_confidence: float = 0.0
    local_model: str = "gemma4"
    local_url: str | None = None
    local_api: str = "ollama"
    local_talk: bool = True
    small_model: str | None = None     # S4: a smaller local model for routine plan calls (planner backend)
    think: str | None = None           # B2: "off", "on", or "big" (the main model thinks, the small one doesn't)
    protagonists: int | None = None    # S5: planner people voiced by day at once; the rest are townsfolk (None = all)
    band_plans: bool = False           # A4: one model call a day per people gives its townsfolk their tasks
    band_models: dict | None = None    # B7: {"0": model, ...}: a people's planner minds use their own main model
    record_llm: str | None = None      # dev: append local model replies to this cassette (civsim.mind.llm.cassette)
    replay_llm: str | None = None      # dev: answer local model calls from this cassette (no server needed)


def parse_backend(spec: str) -> str | dict[str, str]:
    """'rule' -> 'rule'; 'ada=decisions,bram=rule' -> {'ada': 'decisions', 'bram': 'rule'} (others: rule)."""
    if "=" not in spec:
        if spec not in BACKENDS:
            raise ValueError(f"unknown backend '{spec}' (choose from {', '.join(BACKENDS)})")
        return spec
    out = {}
    for part in spec.split(","):
        pid, _, name = part.partition("=")
        if name not in BACKENDS:
            raise ValueError(f"unknown backend '{name}' for {pid}")
        out[pid.strip()] = name.strip()
    return out


class Clients:
    """Model clients shared by every mind in a run, created on first use."""

    def __init__(self, llm: "LLMOptions"):
        self.llm = llm
        self._made: dict = {}
        self.cassette = None

    def _taped(self, client):
        """Attach the run's cassette (one for every local client) when recording or replaying."""
        llm = self.llm
        path = getattr(llm, "replay_llm", None) or getattr(llm, "record_llm", None)
        if path:
            if self.cassette is None:
                from civsim.mind.llm.cassette import Cassette
                self.cassette = Cassette(path, record=bool(llm.record_llm), replay=bool(llm.replay_llm))
            client.cassette = self.cassette
        return client

    def get(self, kind: str):
        if kind not in self._made:
            llm = self.llm
            if kind == "decisions":
                if llm.fake:
                    from civsim.mind.llm.fake import FakeDecisionsClient
                    self._made[kind] = FakeDecisionsClient()
                else:
                    from civsim.mind.llm.client import DecisionsClient
                    self._made[kind] = DecisionsClient(tokens_per_minute=llm.tokens_per_minute,
                                                       requests_per_minute=llm.requests_per_minute)
            elif kind == "local":
                from civsim.mind.llm.local import LocalChoiceClient
                think = {"on": True, "big": True, "off": False}.get(getattr(llm, "think", None) or "")
                self._made[kind] = self._taped(LocalChoiceClient(llm.local_model, llm.local_url, llm.local_api,
                                                                 think=think))
                self._made[kind].check()
            elif kind == "local_small":
                if not llm.small_model:                # a checkpoint made with --small-model, resumed without it
                    return self.get("local")
                from civsim.mind.llm.local import LocalChoiceClient
                think = {"on": True, "big": False, "off": False}.get(getattr(llm, "think", None) or "")
                self._made[kind] = self._taped(LocalChoiceClient(llm.small_model, llm.local_url, llm.local_api,
                                                                 think=think))
                self._made[kind].check()
            elif kind.startswith("local@"):            # B7: a people's own model ("local@qwen2.5:7b-instruct")
                from civsim.mind.llm.local import LocalChoiceClient
                think = {"on": True, "big": True, "off": False}.get(getattr(llm, "think", None) or "")
                self._made[kind] = self._taped(LocalChoiceClient(kind.split("@", 1)[1], llm.local_url, llm.local_api,
                                                                 think=think))
                self._made[kind].check()
            elif kind == "fake_plan":
                from civsim.mind.llm.fake import FakePlanClient
                self._made[kind] = FakePlanClient()
            elif kind == "talk":
                from civsim.mind.llm.client import GeminiTextClient
                self._made[kind] = GeminiTextClient(llm.talk_model)
            else:
                raise ValueError(f"unknown client kind '{kind}'")
        return self._made[kind]

    def kind_of(self, client) -> str | None:
        """Which kind a live client object is (for checkpoints, which store the kind, not the client)."""
        return next((k for k, c in self._made.items() if c is client), None)


def _band_of(w: World, pid: str) -> int:
    from civsim.world import landmarks
    return landmarks.band(w, pid)


def parse_band_models(text: str | None) -> dict | None:
    """B7: "0=qwen2.5:7b-instruct,1=qwen3.6:35b-a3b-q4_K_M" -> {"0": ..., "1": ...}."""
    if not text:
        return None
    out = {}
    for part in text.split(","):
        b, _, model = part.partition("=")
        if not b.strip().isdigit() or not model.strip():
            raise ValueError(f"--band-models wants band=model pairs, got '{part}'")
        out[b.strip()] = model.strip()
    return out


def mind_factory(backend: str | dict[str, str] = "rule", llm: "LLMOptions | None" = None,
                 clients: Clients | None = None):
    """A function (world, person id, index) -> Mind for the given backend spec."""
    llm = llm or LLMOptions()
    clients = clients or Clients(llm)
    default = backend.get("*", "rule") if isinstance(backend, dict) else backend

    def make(w: World, pid: str, index: int) -> Mind:
        name = backend.get(pid, default) if isinstance(backend, dict) else backend
        seed = w.seed * 1000 + index
        if name == "random":
            be = RandomBackend(seed=seed)
        elif name == "rule":
            be = RuleBackend(seed=seed)
        elif name == "local":
            from civsim.mind.llm.talker import GeminiTalker
            client = clients.get("local")
            talker = GeminiTalker(llm.local_model, seed=seed, client=client) if llm.local_talk else None
            be = DecisionsBackend(seed=seed, client=client, talker=talker, temperature=llm.temperature,
                                  repeat_penalty=llm.repeat_penalty, min_confidence=llm.min_confidence)
        elif name == "planner":
            from civsim.mind.backends.planner_bot import PlannerBackend
            small = None if llm.fake or not llm.small_model else clients.get("local_small")
            kind = "fake_plan" if llm.fake else "local"
            own = (getattr(llm, "band_models", None) or {}).get(str(_band_of(w, pid)))
            if own and not llm.fake:                       # B7: this people thinks with its own model
                kind = f"local@{own}"
            be = PlannerBackend(seed=seed, client=clients.get(kind), small_client=small,
                                voiced=llm.protagonists is None)
        elif name == "decisions":
            talker = None
            if llm.talk_model and not llm.fake:
                from civsim.mind.llm.talker import GeminiTalker
                talker = GeminiTalker(llm.talk_model, seed=seed, client=clients.get("talk"))
            be = DecisionsBackend(seed=seed, client=clients.get("decisions"), talker=talker,
                                  temperature=llm.temperature, repeat_penalty=llm.repeat_penalty,
                                  min_confidence=llm.min_confidence)
        else:
            raise ValueError(f"unknown backend '{name}'")
        return Mind(person_id=pid, backend=be, traits=w.people[pid].traits)

    make.clients = clients
    return make


def build_minds(world: World, backend: str | dict[str, str] = "rule",
                llm: LLMOptions | None = None) -> dict[str, Mind]:
    """backend: one name for everyone, or {person_id: name} (unlisted people use 'rule')."""
    minds = Minds(mind_factory(backend, llm))
    for pid in sorted(world.people):
        minds[pid] = minds.spawn(world, pid)
    if llm is not None and llm.protagonists is not None:
        from civsim.sim.attention import Attention
        minds.attention = Attention(llm.protagonists)
        if llm.band_plans:
            from civsim.sim.council import Council
            minds.council = Council()
    return minds


class Minds(dict):
    """person id -> Mind, able to create minds for people who join the world mid-run."""

    def __init__(self, factory):
        super().__init__()
        self._factory = factory
        self._count = 0
        self.retired: list = []
        self.attention = None                     # S5: who is voiced by day (civsim.sim.attention)
        self.council = None                       # A4: each people's townsfolk get the day's tasks (civsim.sim.council)

    def retire(self, pid: str) -> None:
        """Free a dead person's mind, adding its model usage to a running total so the totals stay complete.
        (L4: it used to keep each dead person's whole backend, which grows without end over a long run.)"""
        mind = self.pop(pid)
        if _is_llm(mind.backend):
            total = next((r for r in self.retired if isinstance(r, RetiredUsage)), None)
            if total is None:
                total = RetiredUsage()
            for be in [b for b in self.retired if not isinstance(b, RetiredUsage)] + [mind.backend]:
                total.add(be)                         # (older checkpoints kept backends: fold them in too)
            self.retired = [total]

    def spawn(self, world: World, pid: str) -> Mind:
        mind = self._factory(world, pid, self._count)
        self._count += 1
        if world.spec.get("society"):                # P6: a child starts with a softened copy of its parents' values
            from civsim.mind import beliefs as B
            parents = [self[q] for q in (getattr(world.people.get(pid), "parents", None) or ()) if q in self and self[q].values]
            if parents:
                own = B.seed_values(mind.traits)
                mind.values = {v: round(0.5 * own[v] + 0.5 * sum(p.values[v] for p in parents) / len(parents), 3)
                               for v in B.VALUES}
        return mind


class RetiredUsage:
    """The model usage of everyone who has died: call counts and the (shared) clients that hold token totals."""

    def __init__(self):
        self.stats = {"calls": 0, "fallbacks": 0, "small_calls": 0}
        self.clients: list = []

    def add(self, be) -> None:
        for k in self.stats:
            self.stats[k] += be.stats.get(k, 0)
        for c in (getattr(be, "client", None), getattr(be, "small_client", None)):
            if c is not None and all(c is not d for d in self.clients):
                self.clients.append(c)


def _is_llm(backend) -> bool:
    return isinstance(backend, DecisionsBackend) or type(backend).__name__ == "PlannerBackend"


def _decide(mind: Mind, obs: dict) -> Action:
    try:
        action = mind.decide(obs)
        return action if isinstance(action, Action) else Action.from_dict(action)
    except Exception as exc:  # a broken mind must never crash the world
        return Action("wait", reason=f"mind error: {exc}"[:200])


def step(world: World, minds: dict[str, Mind], logger: TurnLogger | None = None, pool=None) -> list[dict]:
    """One full turn: observe -> decide -> submit -> resolve.

    With `pool` (an executor; S3), everyone is observed first and decides at the same time, so model minds
    wait for their replies together rather than one after another. Submitting never changes what anyone
    observes this turn, so the turn is the same either way; only which model reply comes back first differs."""
    observations, actions = {}, {}
    attention = getattr(minds, "attention", None)
    if attention is not None:
        for pid in world.living_ids():
            if pid not in minds:
                minds[pid] = minds.spawn(world, pid)
        attention.update(world, minds)
    council = getattr(minds, "council", None)
    if council is not None:
        council.update(world, minds)
    busy = _busy(world)
    if pool is not None:
        for pid in world.living_ids():
            if pid not in minds:
                minds[pid] = minds.spawn(world, pid)
            if pid in busy:
                continue
            observations[pid] = world.observe(pid, with_options=getattr(minds[pid].backend, "needs_options", False))
        futures = {pid: pool.submit(_decide, minds[pid], obs) for pid, obs in observations.items()}
        for pid, f in futures.items():
            action = f.result()
            actions[pid] = action.to_dict()
            world.submit(pid, action)
        return _finish_turn(world, minds, logger, observations, actions)
    for pid in world.living_ids():
        if pid not in minds:                       # someone was born or arrived mid-run
            minds[pid] = minds.spawn(world, pid)
        if pid in busy:                            # C3: busy with something that lasts; their mind isn't asked
            continue
        obs = world.observe(pid, with_options=getattr(minds[pid].backend, "needs_options", False))
        observations[pid] = obs
        try:
            action = minds[pid].decide(obs)
            if not isinstance(action, Action):
                action = Action.from_dict(action)
        except Exception as exc:  # a broken mind must never crash the world
            action = Action("wait", reason=f"mind error: {exc}"[:200])
        actions[pid] = action.to_dict()
        world.submit(pid, action)
    return _finish_turn(world, minds, logger, observations, actions)


def _busy(world: World) -> set:
    """C3: people carrying on an activity this turn (worlds with a clock); counted in world.__dict__["_skipped"]."""
    if not world.spec.get("clock"):
        return set()
    from civsim.world import activities
    out = {pid for pid in world.living_ids() if activities.busy(world, pid)}
    world.__dict__["_skipped"] = world.__dict__.get("_skipped", 0) + len(out)
    world.__dict__["_asked"] = world.__dict__.get("_asked", 0) + len(world.living_ids()) - len(out)
    return out


def _finish_turn(world, minds, logger, observations, actions) -> list[dict]:
    turn = world.turn
    events = world.resolve_turn()
    if getattr(minds, "attention", None) is not None:
        minds.attention.feed(events, turn, world.day_length if world.spec.get("clock") else 0)
    if logger:
        if logger.light_every and turn % logger.light_every:
            logger.turn(turn, {}, {}, events, world.state_hash() if getattr(logger, "hashes", False) else "")
        else:
            mind_states = {pid: minds[pid].state() for pid in observations if hasattr(minds[pid], "state")}
            logger.turn(turn, observations, actions, events, world.state_hash(), mind_states, world.snapshot())
    for pid in [p for p in minds if not world.people[p].alive]:
        if hasattr(minds, "retire"):
            minds.retire(pid)                         # keeps LLM usage for the final report
        else:
            del minds[pid]
    return events


def run(world: World, minds: dict[str, Mind], turns: int, logger: TurnLogger | None = None,
        progress: bool = False, workers: int = 1, check: int = 0, check_save: int = 0) -> World:
    """check=N: assert the world's invariants every N turns (`civsim.world.invariants`); check_save=N: every N
    turns, pickle and reload the world and check it hashes the same (0 A.D.'s serialization test)."""
    from concurrent.futures import ThreadPoolExecutor
    pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="decide") if workers > 1 else None
    try:
        _run(world, minds, turns, logger, progress, pool, check, check_save)
    finally:
        if pool is not None:
            pool.shutdown()
    return world


def _run(world, minds, turns, logger, progress, pool, check=0, check_save=0) -> None:
    twin, saved_at = None, None
    for _ in range(turns):
        step(world, minds, logger, pool)
        if check and world.turn % check == 0:
            from civsim.world.invariants import assert_ok
            assert_ok(world)
        if twin is not None:                       # the reloaded copy must keep playing exactly like the original
            step(*twin)
            if twin[0].state_hash() != world.state_hash():
                from civsim.world.invariants import InvariantError
                raise InvariantError(f"turn {world.turn}: a world saved and reloaded at turn {saved_at} plays "
                                     f"differently from the original (something isn't saved, or isn't restored)")
        if check_save and world.turn % check_save == 0:
            twin, saved_at = check_round_trip(world, minds), world.turn
        if progress and world.turn % 10 == 0:
            alive = len(world.living_ids())
            print(f"  turn {world.turn}: {alive} alive", flush=True)
        if not world.living_ids():
            break


def check_round_trip(world: World, minds) -> tuple:
    """Save the world and its minds as a checkpoint and load them again (what a resumed run does). The copy must
    hash the same now; `run(check_save=N)` then steps it beside the original until the next check and compares
    every turn, so state that isn't saved (body rules, the random stream, a mind's memory...) shows up as a
    difference in play. Returns the reloaded (world, minds). The caller's world and minds are not changed."""
    import tempfile

    from civsim.sim import checkpoint
    from civsim.world.invariants import InvariantError
    with tempfile.TemporaryDirectory(prefix="civsim-roundtrip-") as tmp:
        path = checkpoint.save(Path(tmp) / "rt.ckpt", world, minds, "rule", LLMOptions())
        w2, m2 = checkpoint.load(path)[:2]
    if w2.state_hash() != world.state_hash():
        raise InvariantError(f"turn {world.turn}: the world hashes differently after a save and reload")
    return w2, m2


def llm_usage(minds: dict[str, Mind]) -> dict | None:
    clients, fallbacks, calls, small = {}, 0, 0, 0
    for be in [m.backend for m in minds.values()] + list(getattr(minds, "retired", [])):
        if isinstance(be, RetiredUsage):
            for c in be.clients:
                clients[id(c)] = c
            fallbacks += be.stats["fallbacks"]; calls += be.stats["calls"]; small += be.stats["small_calls"]
            continue
        if _is_llm(be):
            clients[id(be.client)] = be.client
            if getattr(be, "small_client", None) is not None:
                clients[id(be.small_client)] = be.small_client
            fallbacks += be.stats["fallbacks"]
            calls += be.stats["calls"]
            small += be.stats["small_calls"]
    if not clients:
        return None
    usage = {"calls": calls, "fallbacks": fallbacks, "input_tokens": 0, "errors": 0, "cost_usd": 0.0}
    if small:
        usage["small_calls"] = small
    for c in clients.values():
        u = c.usage.to_dict()
        usage["input_tokens"] += u["input_tokens"]
        usage["errors"] += u["errors"]
        usage["cost_usd"] += u["cost_usd"]
    usage["cost_usd"] = round(usage["cost_usd"], 5)
    return usage


def summary(world: World, minds: dict[str, Mind] | None = None) -> str:
    lines = [f"World '{world.name}' after {world.turn} turns (seed {world.seed}, hash {world.state_hash()})"]
    crowd = len(world.people) > 12
    if crowd:
        living = [world.people[p] for p in world.living_ids()]
        causes = {}
        for p in world.people.values():
            if not p.alive:
                causes["dead"] = causes.get("dead", 0) + 1
        lines.append(f"  {len(living)} alive of {len(world.people)} who ever lived; "
                     f"generations up to {max(p.generation for p in world.people.values())}; "
                     f"recipes known per living person "
                     f"{sum(len(p.known_recipes) for p in living) / max(1, len(living)):.1f}")
    for pid in ([] if crowd else sorted(world.people)):
        p = world.people[pid]
        st = world.stats[pid]
        ok = sum(v["ok"] for v in st.values())
        bad = sum(v["rejected"] for v in st.values())
        mix = ", ".join(f"{k}:{v['ok']}" for k, v in sorted(st.items()) if v["ok"])
        status = "alive" if p.alive else "DEAD"
        kind = type(minds[pid].backend).__name__.replace("Backend", "").lower() if minds and pid in minds else "?"
        lines.append(f"  {p.name:<5} [{kind}] {status} pos={p.pos} energy={p.energy} satiety={p.satiety} "
                     f"health={p.health} inv={dict(sorted(p.inventory.items()))}")
        lines.append(f"        knows={sorted(p.known_recipes)}  ok={ok} rejected={bad}  [{mix}]")
        if minds and pid in minds:
            s = minds[pid].state()
            lines.append(f"        mood={s['mood']} task={s['task']} drives={s['drives']}")
            be = minds[pid].backend
            if type(be).__name__ == "PlannerBackend" and be.plan:
                lines.append(f"        plan=\"{be.plan.text}\" replans={dict(be.replan_reasons)} "
                             f"reflexes={be.stats['reflexes']}")
    built = [f"{b.type}@{b.pos}" for b in world.buildings.values()]
    if crowd:
        counts = {}
        for b in world.buildings.values():
            counts[b.type] = counts.get(b.type, 0) + 1
        built = [f"{n} {t}s" for t, n in sorted(counts.items())]
    trades = sum(1 for o in world.offers.values() if o.status == "accepted")
    lines.append(f"  buildings={built or 'none'}  completed trades={trades}")
    usage = llm_usage(minds or {})
    if usage:
        lines.append(f"  decisions: {usage['calls']} calls"
                     + (f" ({usage['small_calls']} on the small model)" if usage.get("small_calls") else "")
                     + f", {usage['fallbacks']} fallbacks to rules, "
                     f"{usage['input_tokens']:,} input tokens, ~${usage['cost_usd']:.4f}")
    return "\n".join(lines)


def add_llm_args(ap: argparse.ArgumentParser) -> None:
    g = ap.add_argument_group("decisions backend")
    g.add_argument("--fake", action="store_true", help="use the offline fake client (no key, no network)")
    g.add_argument("--temperature", type=float, default=0.7, help="sampling temperature; 0 = always top choice")
    g.add_argument("--repeat-penalty", type=float, default=0.6, help="weight multiplier per recent repeat")
    g.add_argument("--min-confidence", type=float, default=0.0, help="below this, use the rule bot instead")
    g.add_argument("--talk-model", default=None, help="Gemini text model id for talk lines (default: templates)")
    g.add_argument("--free-tier", action="store_true", help="pace requests under the free-tier limits")
    g = ap.add_argument_group("local backend (a model on your own machine)")
    g.add_argument("--local-model", default=os.environ.get("CIVSIM_LOCAL_MODEL", "gemma4"),
                   help="model name as your server knows it (default: $CIVSIM_LOCAL_MODEL or gemma4)")
    g.add_argument("--local-url", default=os.environ.get("CIVSIM_LOCAL_URL"),
                   help="server address (default http://localhost:11434 for Ollama)")
    g.add_argument("--local-api", default="ollama", choices=["ollama", "openai"],
                   help="'openai' for LM Studio, llama.cpp server and other OpenAI-compatible servers")
    g.add_argument("--small-model", default=os.environ.get("CIVSIM_SMALL_MODEL"),
                   help="planner: a smaller model for routine replans; the --local-model keeps first plans, talk, "
                        "big events, reflections and chapters (default: $CIVSIM_SMALL_MODEL or none)")
    g.add_argument("--band-models", help="planner (B7): a main model per people, e.g. 0=qwen2.5:7b-instruct,1=qwen3.6:35b-a3b-q4_K_M")
    g.add_argument("--band-plans", action="store_true",
                   help="planner with --protagonists (A4): one model call a day per people sets its townsfolk's tasks")
    g.add_argument("--protagonists", type=int, default=None,
                   help="planner (S5): only this many people plan in their own words by day, chosen by what's "
                        "happening to them; everyone still reflects nightly (default: everyone plans)")
    g.add_argument("--no-local-talk", action="store_true", help="use template talk lines instead of the model")
    g.add_argument("--think", choices=["off", "on", "big"], default=None,
                   help="B2: thinking for models that have it (Qwen3 and later): off for speed; big: the main model "
                        "thinks (first plans, big events, reflections) and the --small-model doesn't")
    g.add_argument("--record-llm", default=None, metavar="CASSETTE",
                   help="dev: append every local model reply to this file (civsim.mind.llm.cassette)")
    g.add_argument("--replay-llm", default=None, metavar="CASSETTE",
                   help="dev: answer local model calls from this file, no server needed; prompts it doesn't hold "
                        "fall back to the rule bot (with --record-llm on the same file: ask the model and add them)")


def llm_options(args) -> LLMOptions:
    return LLMOptions(fake=args.fake, temperature=args.temperature, repeat_penalty=args.repeat_penalty,
                      talk_model=args.talk_model, min_confidence=args.min_confidence,
                      local_model=args.local_model, local_url=args.local_url, local_api=args.local_api,
                      local_talk=not args.no_local_talk, small_model=args.small_model, think=args.think,
                      protagonists=args.protagonists, band_plans=args.band_plans,
                      band_models=parse_band_models(getattr(args, "band_models", None)), record_llm=args.record_llm, replay_llm=args.replay_llm,
                      tokens_per_minute=FREE_TIER_TPM if args.free_tier else None,
                      requests_per_minute=FREE_TIER_RPM if args.free_tier else None)


def main(argv: list[str] | None = None) -> None:
    load_dotenv()            # before the parser, so .env can set CIVSIM_LOCAL_MODEL and CIVSIM_LOCAL_URL
    ap = argparse.ArgumentParser(description="Run the civ sim.")
    ap.add_argument("--world", default=str(DEFAULT_WORLD))
    ap.add_argument("--turns", type=int, default=200)
    ap.add_argument("--workers", type=int, default=1,
                    help="people deciding at once (S3): model minds wait for replies together; match OLLAMA_NUM_PARALLEL")
    ap.add_argument("--seed", type=int, default=None)
    ap.add_argument("--backend", default="rule",
                    help="random | rule | decisions | local | planner, or per person: ada=local,bram=rule")
    ap.add_argument("--log", default=None, help="path for the JSONL turn log (ending .gz: gzipped, about 10x smaller)")
    ap.add_argument("--light-log", type=int, default=0, metavar="N",
                    help="light log for long runs: no observations; minds and state every N turns")
    ap.add_argument("--check", type=int, nargs="?", const=1, default=0, metavar="N",
                    help="dev: assert the world's invariants every N turns (default 1); stops at the first broken one")
    ap.add_argument("--check-save", type=int, default=0, metavar="N",
                    help="dev: every N turns, pickle and reload the world and check it hashes and plays the same")
    ap.add_argument("--hash-log", action="store_true",
                    help="write the state hash on every line of a light log (for `civsim.sim.diverge`)")
    ap.add_argument("--profile", default=None, metavar="OUT",
                    help="dev: profile the run with cProfile; writes OUT (pstats) and prints the top functions")
    add_llm_args(ap)
    args = ap.parse_args(argv)
    load_dotenv()

    backend = parse_backend(args.backend)
    world = World.from_file(args.world, seed=args.seed)
    try:
        minds = build_minds(world, backend, llm_options(args))
    except DecisionsError as e:
        hint = ("Start your local model server (for Ollama: `ollama serve`) and check --local-model, --local-url."
                if "local" in str(backend) or "planner" in str(backend) else
                "Export GEMINI_API_KEY (from Google AI Studio), or add --fake to run offline.")
        raise SystemExit(f"error: {e}. {hint}")
    uses_llm = bool({"decisions", "local", "planner"} & set(backend.values() if isinstance(backend, dict) else [backend]))
    start = time.monotonic()
    kw = dict(progress=uses_llm, workers=args.workers, check=args.check, check_save=args.check_save)

    def go():
        if args.log:
            with TurnLogger(args.log, light_every=args.light_log, hashes=args.hash_log) as logger:
                names = {pid: type(m.backend).__name__ for pid, m in minds.items()}
                logger.header(world, names)
                run(world, minds, args.turns, logger, **kw)
                logger.footer(world)
        else:
            run(world, minds, args.turns, **kw)
    if args.profile:
        from civsim.sim.profiling import profiled
        profiled(go, args.profile)
    else:
        go()
    print(summary(world, minds))
    tapes = {id(c): c for m in minds.values() for c in [getattr(getattr(getattr(m, "backend", None), "client", None),
                                                                     "__dict__", {}).get("cassette")] if c}
    for c in tapes.values():
        print(f"  cassette {c.path}: {c.stats()}")
    print(f"  wall time {time.monotonic() - start:.1f}s")


if __name__ == "__main__":
    main()
