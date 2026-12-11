"""Culture you can see (M23): what each person carries, wears and dresses in, derived from the run.

Display only, like looks: it reads the run (inventories, knowledge and events) and never feeds back into
the world, so it changes no state hash. It lives on the replay side so live and replayed views agree.

- **In hand**: the best tool carried. Right: copper or stone axe, spear, flint knife, fishing rod.
  Left: a bow; failing that, a wand for someone who has cast a spell.
- **Worn**, from what they've done:
  - hide cloak (cape) after a first successful hunt; bear hat for proven hunters (3+ kills);
  - quiver with a bow;
  - backpack for foragers (a basket carried, or 200+ gatherings).
- **Band style** (clothing colours, one of the outfit's 4 textures):
  - most founders share the band's style, a third share a second one, and one person has a third;
  - a newborn takes the style of the parent who bore them;
  - talking with someone, or receiving a gift, sometimes brings their style home.
  - Rolls use streams keyed by (seed, turn, people), so a replay always shows the same spread.
"""
from __future__ import annotations

from collections import Counter, defaultdict

from civsim.evo.looks import stream

RIGHT_HAND = [("copper_axe", "axe_copper"), ("stone_axe", "axe"), ("spear", "spear"),
              ("flint_knife", "knife"), ("fishing_rod", "rod")]
STYLES = 4                  # the base texture and 3 alternatives
ADOPT_ON_TALK = 0.06
ADOPT_ON_GIFT = 0.15
HUNTER = 3
FORAGER = 200


class Culture:
    def __init__(self, seed, founders: list[str], bands: dict | None = None):
        """bands: founder id -> band number, for worlds with several founding bands (each dresses its own way)."""
        self.seed = seed
        self.style: dict[str, int] = {}
        groups: dict = {}
        for pid in founders:
            groups.setdefault((bands or {}).get(pid), []).append(pid)
        for band, members in sorted(groups.items(), key=lambda kv: (kv[0] is not None, kv[0] or 0)):
            self._dress(members, "founders" if band is None else f"founders:{band}")
        self.hunts: Counter = Counter()
        self.gathers: Counter = Counter()
        self.casters: set = set()

    def _dress(self, founders: list[str], key: str) -> None:
        seed = self.seed
        r = stream(seed, "style", key)
        band = r.randrange(STYLES)
        others = [x for x in range(STYLES) if x != band]
        r.shuffle(others)
        order = sorted(founders)
        r.shuffle(order)
        second = max(1, len(order) // 3) if len(order) > 1 else 0
        self.style.update({pid: band for pid in order})
        for pid in order[:second]:                  # a second household dresses alike
            self.style[pid] = others[0]
        if len(order) > second + 1:                 # and one person has a style of their own
            self.style[order[second]] = others[1]

    def _adopt(self, who: str, source: str, chance: float, turn: int) -> None:
        if who in self.style and source in self.style and self.style[who] != self.style[source]:
            if stream(self.seed, "adopt", turn, who, source).random() < chance:
                self.style[who] = self.style[source]

    def update(self, turn: int, events: list[dict]) -> None:
        for e in events:
            k, d, actor = e["kind"], e.get("data", {}), e.get("actor")
            if k == "born":
                self.style[d["child"]] = self.style.get(actor, self.style.get((d.get("parents") or [None])[0], 0))
            elif k == "hunted":
                self.hunts[actor] += 1
            elif k == "gathered":
                self.gathers[actor] += 1
            elif k == "spell_cast":
                self.casters.add(actor)
            elif k == "talked" and d.get("to"):
                self._adopt(d["to"], actor, ADOPT_ON_TALK, turn)
                self._adopt(actor, d["to"], ADOPT_ON_TALK, turn)
            elif k == "gave" and d.get("to"):
                self._adopt(d["to"], actor, ADOPT_ON_GIFT, turn)

    def of(self, pid: str, inventory: dict) -> dict:
        """{"r": right-hand prop, "l": left-hand prop, "w": worn accessories, "s": style}"""
        inv = inventory or {}
        right = next((prop for item, prop in RIGHT_HAND if inv.get(item)), None)
        left = "bow" if inv.get("bow") else "wand" if pid in self.casters else None
        wear = []
        if self.hunts[pid] >= 1:
            wear.append("cape")
        if self.hunts[pid] >= HUNTER:
            wear.append("bear_hat")
        if inv.get("bow"):
            wear.append("quiver")
        if inv.get("basket") or self.gathers[pid] >= FORAGER:
            wear.append("backpack")
        out = {"s": self.style.get(pid, 0)}
        if right:
            out["r"] = right
        if left:
            out["l"] = left
        if wear:
            out["w"] = wear
        return out

    def style_counts(self, living: list[str]) -> dict[int, int]:
        c = defaultdict(int)
        for pid in living:
            c[self.style.get(pid, 0)] += 1
        return dict(sorted(c.items()))
