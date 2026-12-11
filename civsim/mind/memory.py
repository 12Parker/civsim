"""Episodic memory: two capped stores (recent, kept) with competition, resurfacing and sleep.

Follows the Pino recipe:
- A memory's value = how strong it was going in x how often it has resurfaced x how recent it is.
- When a store is full, a new memory only gets in if it beats the weakest one there.
- Sleep condenses `recent` into `kept`: repeats merge, the strongest are promoted, the rest fade.
- Capacity of `kept` grows as life fills out; `recent` shrinks when the person is worn out.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field


@dataclass
class Memory:
    id: int
    text: str
    turn: int
    kind: str
    strength: float                    # 0..1 at encoding (salience)
    valence: float = 0.0               # -1 bad .. +1 good
    tags: tuple[str, ...] = ()         # people, resources, places, recipes it concerns
    resurfaced: int = 0
    last_seen: int = 0                 # turn it was formed or last came to mind
    count: int = 1                     # how many similar moments it stands for

    def score(self, now: int, half_life: float) -> float:
        recency = 0.5 ** (max(0, now - self.last_seen) / half_life)
        return self.strength * (1 + RESURFACE_WEIGHT * math.log1p(self.resurfaced)) * (0.35 + 0.65 * recency)

    def signature(self) -> tuple:
        return (self.kind, self.tags)

    def render(self) -> str:
        if self.count <= 1:
            return self.text
        return f"{self.text} (and {self.count - 1} more time{'s' if self.count > 2 else ''} like it)"

    def to_dict(self) -> dict:
        return {"id": self.id, "text": self.render(), "turn": self.turn, "kind": self.kind,
                "strength": round(self.strength, 3), "valence": round(self.valence, 2),
                "tags": list(self.tags), "resurfaced": self.resurfaced, "count": self.count}


RESURFACE_WEIGHT = 0.3   # value gained per (log) time a memory comes back to mind
REPEAT_BONUS = 0.03   # strength added per doubling of how many times something happened


@dataclass
class MemoryConfig:
    recent_base: int = 12
    recent_min: int = 4
    kept_base: int = 8
    kept_max: int = 24
    kept_growth_days: int = 3          # +1 kept slot every N days lived
    recent_half_life: float = 15.0
    kept_half_life: float = 150.0
    carry_over: int = 2                # strongest recent memories that survive a night unconsolidated
    forget_rate: float = 0.97          # kept strength multiplier per night if not resurfaced
    promote_min: float = 0.12          # minimum score to be promoted into kept


@dataclass
class MemoryStore:
    config: MemoryConfig = field(default_factory=MemoryConfig)
    recent: list[Memory] = field(default_factory=list)
    kept: list[Memory] = field(default_factory=list)
    days: int = 0
    _next_id: int = 0
    _resurfaced_today: set = field(default_factory=set)

    # ------------------------------------------------------------ capacity

    def recent_cap(self, energy_frac: float = 1.0) -> int:
        c = self.config
        return max(c.recent_min, round(c.recent_base * (0.5 + 0.5 * max(0.0, min(1.0, energy_frac)))))

    def kept_cap(self) -> int:
        c = self.config
        return min(c.kept_max, c.kept_base + self.days // c.kept_growth_days)

    # ------------------------------------------------------------ encoding

    def new(self, text: str, turn: int, kind: str, strength: float, valence: float = 0.0,
            tags: tuple[str, ...] = ()) -> Memory:
        self._next_id += 1
        return Memory(self._next_id, text, turn, kind, max(0.0, min(1.0, strength)), valence,
                      tuple(sorted(set(tags))), last_seen=turn)

    def similar_recent(self, kind: str, tags: tuple[str, ...]) -> int:
        sig = (kind, tuple(sorted(set(tags))))
        return sum(m.count for m in self.recent if m.signature() == sig)

    def add_recent(self, mem: Memory, now: int, energy_frac: float = 1.0) -> bool:
        """Insert into the recent store. If full, it must beat the weakest memory there."""
        cap = self.recent_cap(energy_frac)
        while len(self.recent) > cap:                      # store shrank because we're tired
            self.recent.remove(self._weakest(self.recent, now, self.config.recent_half_life))
        if len(self.recent) < cap:
            self.recent.append(mem)
            return True
        weakest = self._weakest(self.recent, now, self.config.recent_half_life)
        if mem.score(now, self.config.recent_half_life) > weakest.score(now, self.config.recent_half_life):
            self.recent[self.recent.index(weakest)] = mem
            return True
        return False

    # ------------------------------------------------------------ recall

    def recall(self, now: int, context: set[str], k: int = 3) -> list[Memory]:
        """Memories the current situation brings to mind. Those that match the context resurface."""
        scored = []
        for m, hl in [(m, self.config.recent_half_life) for m in self.recent] + \
                     [(m, self.config.kept_half_life) for m in self.kept]:
            overlap = len(context & set(m.tags))
            scored.append((m.score(now, hl) * (1 + overlap), overlap, -m.id, m))
        scored.sort(key=lambda s: (-s[0], -s[1], s[2]))
        out = []
        for score, overlap, _, m in scored[:k]:
            if overlap and m.id not in self._resurfaced_today:
                m.resurfaced += 1
                m.last_seen = now
                self._resurfaced_today.add(m.id)
            out.append(m)
        return out

    def strongest(self, k: int = 5) -> list[Memory]:
        now = max([m.last_seen for m in self.kept + self.recent], default=0)
        return sorted(self.kept, key=lambda m: -m.score(now, self.config.kept_half_life))[:k]

    # ------------------------------------------------------------ sleep

    def sleep(self, now: int) -> dict:
        """Condense recent into kept. Returns a small report."""
        c = self.config
        groups: dict[tuple, list[Memory]] = {}
        for m in self.recent:
            groups.setdefault(m.signature(), []).append(m)

        merged = []
        for sig, ms in groups.items():
            best = max(ms, key=lambda m: (m.strength, m.turn))
            n = sum(m.count for m in ms)
            credited = max(m.count for m in ms)        # repetitions a carried-over memory already got a bonus for
            m = Memory(best.id, best.text, best.turn, best.kind,
                       min(1.0, best.strength + REPEAT_BONUS * (math.log2(n) - math.log2(credited))),
                       sum(x.valence * x.count for x in ms) / n, best.tags,
                       resurfaced=sum(x.resurfaced for x in ms), last_seen=max(x.last_seen for x in ms), count=n)
            merged.append(m)
        merged.sort(key=lambda m: -m.score(now, c.recent_half_life))

        promoted = reinforced = 0
        consolidated = set()
        for m in merged:
            if m.score(now, c.recent_half_life) < c.promote_min:
                continue
            consolidated.add(m.id)
            existing = next((k for k in self.kept if k.signature() == m.signature()), None)
            if existing:
                # Rehearsal: a strong new instance refreshes the memory; routine repeats only add to its count.
                if m.strength > existing.strength:
                    existing.strength, existing.text, existing.turn = m.strength, m.text, m.turn
                existing.count += m.count
                existing.last_seen = max(existing.last_seen, m.last_seen)
                reinforced += 1
                continue
            if self._insert_kept(m, now):
                promoted += 1
            else:
                consolidated.discard(m.id)

        for k in self.kept:
            if k.id not in self._resurfaced_today:
                k.strength *= c.forget_rate

        # Unconsolidated but still-strong memories carry over to tomorrow; consolidated ones live in kept now.
        carried = [m for m in merged if m.id not in consolidated][:c.carry_over]
        forgotten = len(self.recent) - len(carried)
        self.recent = carried
        self.days += 1
        self._resurfaced_today = set()
        return {"day": self.days, "promoted": promoted, "reinforced": reinforced,
                "forgotten": forgotten, "kept": len(self.kept), "kept_cap": self.kept_cap()}

    def _insert_kept(self, m: Memory, now: int) -> bool:
        hl = self.config.kept_half_life
        if len(self.kept) < self.kept_cap():
            self.kept.append(m)
            return True
        weakest = self._weakest(self.kept, now, hl)
        if m.score(now, hl) > weakest.score(now, hl):
            self.kept[self.kept.index(weakest)] = m
            return True
        return False

    @staticmethod
    def _weakest(store: list[Memory], now: int, hl: float) -> Memory:
        return min(store, key=lambda m: (m.score(now, hl), -m.id))

    def to_dict(self, k: int = 5) -> dict:
        return {"days": self.days, "recent": len(self.recent), "kept": len(self.kept),
                "kept_cap": self.kept_cap(), "top": [m.render() for m in self.strongest(k)]}
