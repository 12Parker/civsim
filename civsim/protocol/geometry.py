"""Grid geometry shared by the world and minds: square or hex.

Positions are always (col, row) offset coordinates, so world files stay readable text maps.
- square: 4 directions (n, e, s, w). Ranges use Chebyshev distance (a 5x5 window at radius 2);
  walking uses Manhattan distance.
- hex: pointy-top hexes in "odd-r" layout (odd rows are shifted half a tile right). 6 directions
  (e, ne, nw, w, sw, se). Ranges and walking both use true hex distance, via cube coordinates.

Minds get the grid name in every observation (`obs["world"]["grid"]`) and use the same module,
the way they would know the physics of their world.
"""
from __future__ import annotations

import math
from functools import lru_cache

Pos = tuple[int, int]


class SquareGrid:
    name = "square"
    dirs = ("n", "e", "s", "w")
    dir_names = {"n": "north", "e": "east", "s": "south", "w": "west"}
    opposite = {"n": "s", "s": "n", "e": "w", "w": "e"}
    _delta = {"n": (0, -1), "e": (1, 0), "s": (0, 1), "w": (-1, 0)}

    def step(self, pos: Pos, d: str) -> Pos:
        dx, dy = self._delta[d]
        return (pos[0] + dx, pos[1] + dy)

    def neighbors(self, pos: Pos) -> list[Pos]:
        return [self.step(pos, d) for d in self.dirs]

    def distance(self, a: Pos, b: Pos) -> int:
        """Range distance (vision, talk, trade, building effects)."""
        return max(abs(a[0] - b[0]), abs(a[1] - b[1]))

    def path_distance(self, a: Pos, b: Pos) -> int:
        """Steps needed to walk from a to b, ignoring obstacles."""
        return abs(a[0] - b[0]) + abs(a[1] - b[1])

    def within(self, pos: Pos, radius: int, width: int, height: int) -> list[Pos]:
        x0, y0 = pos
        return [(x, y) for y in range(max(0, y0 - radius), min(height, y0 + radius + 1))
                for x in range(max(0, x0 - radius), min(width, x0 + radius + 1))]

    def center(self, pos: Pos) -> tuple[float, float]:
        return (pos[0] + 0.5, pos[1] + 0.5)

    def describe(self, frm: Pos, to: Pos) -> str:
        dx, dy = to[0] - frm[0], to[1] - frm[1]
        if dx == dy == 0:
            return "here"
        parts = []
        if dy:
            parts.append(f"{abs(dy)} {'south' if dy > 0 else 'north'}")
        if dx:
            parts.append(f"{abs(dx)} {'east' if dx > 0 else 'west'}")
        return ", ".join(parts)


class HexGrid:
    name = "hex"
    dirs = ("e", "ne", "nw", "w", "sw", "se")
    dir_names = {"e": "east", "ne": "north-east", "nw": "north-west",
                 "w": "west", "sw": "south-west", "se": "south-east"}
    opposite = {"e": "w", "w": "e", "ne": "sw", "sw": "ne", "nw": "se", "se": "nw"}
    # odd-r offsets: (dcol, drow) for even rows and for odd rows
    _even = {"e": (1, 0), "ne": (0, -1), "nw": (-1, -1), "w": (-1, 0), "sw": (-1, 1), "se": (0, 1)}
    _odd = {"e": (1, 0), "ne": (1, -1), "nw": (0, -1), "w": (-1, 0), "sw": (0, 1), "se": (1, 1)}

    def step(self, pos: Pos, d: str) -> Pos:
        dx, dy = (self._odd if pos[1] & 1 else self._even)[d]
        return (pos[0] + dx, pos[1] + dy)

    def neighbors(self, pos: Pos) -> list[Pos]:
        return [self.step(pos, d) for d in self.dirs]

    @staticmethod
    def to_cube(pos: Pos) -> tuple[int, int, int]:
        col, row = pos
        q = col - (row - (row & 1)) // 2
        return q, row, -q - row

    def distance(self, a: Pos, b: Pos) -> int:
        return _hex_distance(a, b)

    path_distance = distance

    def within(self, pos: Pos, radius: int, width: int, height: int) -> list[Pos]:
        return list(_hex_within(pos, radius, width, height))

    def _within(self, pos: Pos, radius: int, width: int, height: int) -> list[Pos]:
        out = []
        for y in range(max(0, pos[1] - radius), min(height, pos[1] + radius + 1)):
            for x in range(max(0, pos[0] - radius - 1), min(width, pos[0] + radius + 2)):
                if self.distance(pos, (x, y)) <= radius:
                    out.append((x, y))
        return out

    def center(self, pos: Pos) -> tuple[float, float]:
        """Pixel-ish centre with hex size 1 (pointy top): x in units of sqrt(3), y in units of 1.5."""
        col, row = pos
        return (math.sqrt(3) * (col + 0.5 * (row & 1)), 1.5 * row)

    def describe(self, frm: Pos, to: Pos) -> str:
        if frm == to:
            return "here"
        n = self.distance(frm, to)
        (x0, y0), (x1, y1) = self.center(frm), self.center(to)
        angle = math.degrees(math.atan2(-(y1 - y0), x1 - x0)) % 360   # 0 = east, counter-clockwise
        compass = ["east", "north-east", "north", "north-west", "west", "south-west", "south", "south-east"]
        word = compass[int(((angle + 22.5) % 360) // 45)]
        return f"{n} step{'s' if n != 1 else ''} {word}"


@lru_cache(maxsize=200_000)
def _hex_distance(a: Pos, b: Pos) -> int:
    aq, ar, as_ = HexGrid.to_cube(a)
    bq, br, bs = HexGrid.to_cube(b)
    return max(abs(aq - bq), abs(ar - br), abs(as_ - bs))


@lru_cache(maxsize=50_000)
def _hex_within(pos: Pos, radius: int, width: int, height: int) -> tuple:
    return tuple(GRIDS["hex"]._within(pos, radius, width, height))


GRIDS = {"square": SquareGrid(), "hex": HexGrid()}


def get_grid(name: str | None) -> SquareGrid | HexGrid:
    try:
        return GRIDS[name or "square"]
    except KeyError:
        raise ValueError(f"unknown grid '{name}' (choose from {', '.join(GRIDS)})") from None


def grid_of(obs: dict):
    return get_grid(obs.get("world", {}).get("grid"))
