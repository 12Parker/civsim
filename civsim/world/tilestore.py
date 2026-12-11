"""Chunk-backed tiles (W5 of docs/world-scale-plan.md): only awake chunks hold Tile objects.

In a chunked world with dormancy, `World.tiles` is a TileStore. Reading a tile builds its whole chunk from the
terrain rows (which come from the seed) plus that chunk's saved changes; when the chunk goes to sleep its
tiles are packed back into a small delta (only what differs from a fresh tile: resources, caps, regrowth
timers, a building) and the Tile objects are dropped. Memory and checkpoints then grow with the awake area and
with what people changed, not with the map.

It behaves like a read-only dict of every position: `pos in tiles`, `tiles[pos]`, iteration over positions
(which builds nothing). `values()` and `items()` would build every chunk, so world code avoids them.
"""
from __future__ import annotations

from civsim.world.tile import Tile


class TileStore:
    def __init__(self, rows: list[str], elevation: list[str] | None, terrain_types: dict, size: int,
                 saved: dict | None = None):
        self.rows, self.elevation, self.types, self.size = rows, elevation, terrain_types, size
        self.height, self.width = len(rows), len(rows[0])
        self.loaded: dict = {}               # pos -> Tile, for awake chunks
        self.chunks: set = set()             # chunks whose tiles are built
        self.saved: dict = saved or {}       # chunk -> {pos: changes} for chunks not built

    # ------------------------------------------------------------ dict-like
    def __contains__(self, pos) -> bool:
        return 0 <= pos[0] < self.width and 0 <= pos[1] < self.height

    def __getitem__(self, pos) -> Tile:
        t = self.loaded.get(pos)
        if t is None:
            if pos not in self:
                raise KeyError(pos)
            self.load((pos[0] // self.size, pos[1] // self.size))
            t = self.loaded[pos]
        return t

    def get(self, pos, default=None):
        return self[pos] if pos in self else default

    def __iter__(self):
        return ((x, y) for y in range(self.height) for x in range(self.width))

    def __len__(self) -> int:
        return self.width * self.height

    # ------------------------------------------------------------ chunks
    def _fresh(self, x: int, y: int) -> Tile:
        t = self.types[self.rows[y][x]]
        return Tile((x, y), t.name, dict(t.resources), dict(t.resources),
                    elevation=int(self.elevation[y][x]) if self.elevation else None)

    def positions(self, c):
        for y in range(c[1] * self.size, min(self.height, (c[1] + 1) * self.size)):
            for x in range(c[0] * self.size, min(self.width, (c[0] + 1) * self.size)):
                yield (x, y)

    def load(self, c) -> None:
        if c in self.chunks:
            return
        changes = self.saved.pop(c, {})
        for pos in self.positions(c):
            tile = self._fresh(*pos)
            d = changes.get(pos)
            if d:
                self._apply(tile, d)
            self.loaded[pos] = tile
        self.chunks.add(c)

    @staticmethod
    def _apply(tile: Tile, d: dict) -> None:
        for k in d.get("gone", ()):
            tile.resources.pop(k, None)
        tile.resources.update(d.get("resources", {}))
        tile.max_resources.update(d.get("max", {}))
        tile.regen_every.update(d.get("regen", {}))
        tile.building_id = d.get("building")

    def view(self, pos) -> Tile:
        """The tile at pos without building its chunk (a copy for an unbuilt chunk: don't change it)."""
        t = self.loaded.get(pos)
        if t is None:
            t = self._fresh(*pos)
            d = self.saved.get((pos[0] // self.size, pos[1] // self.size), {}).get(pos)
            if d:
                self._apply(t, d)
        return t

    def unload(self, c) -> None:
        """Pack a chunk's tiles into its delta and drop them."""
        if c not in self.chunks:
            return
        changes = {}
        for pos in self.positions(c):
            tile, fresh = self.loaded.pop(pos), self._fresh(*pos)
            d = {}
            res = {k: v for k, v in tile.resources.items() if k not in fresh.resources or v != fresh.resources[k]}
            if res:
                d["resources"] = res
            gone = [k for k in fresh.resources if k not in tile.resources]
            if gone:
                d["gone"] = gone
            caps = {k: v for k, v in tile.max_resources.items() if k not in fresh.max_resources or v != fresh.max_resources[k]}
            if caps:
                d["max"] = caps
            if tile.regen_every:
                d["regen"] = dict(tile.regen_every)
            if tile.building_id is not None:
                d["building"] = tile.building_id
            if d:
                changes[pos] = d
        if changes:
            self.saved[c] = changes
        self.chunks.discard(c)

    def changed(self) -> list:
        """Positions worth reporting in a snapshot: every built tile, and unbuilt tiles that differ from
        fresh. Any other tile is exactly what its terrain starts with."""
        return sorted({*self.loaded, *(p for ch in self.saved.values() for p in ch)})

    KEEP = 96              # L1: built chunks kept although asleep, before the longest asleep are packed away

    def sleep(self, asleep) -> None:
        """Pack built chunks that are asleep, once more than KEEP chunks are built: the longest asleep first.
        (Packing every sleeping chunk at once made people at the edge of the awake land rebuild the same chunks
        over and over: 8 chunks a turn, ~145 ms, on the realms soak.)"""
        asleep = set(asleep)
        since = self.__dict__.setdefault("_asleep_since", {})
        n = self.__dict__["_ticks"] = self.__dict__.get("_ticks", 0) + 1
        for c in list(since):
            if c not in asleep or c not in self.chunks:
                del since[c]
        for c in sorted(self.chunks & asleep):
            since.setdefault(c, n)
        over = len(self.chunks) - self.__dict__.get("keep", self.KEEP)
        if over <= 0:
            return
        for c in sorted(since, key=lambda c: (since[c], c))[:over]:
            self.unload(c)
            del since[c]


class LazyNeighbours(dict):
    """neighbor_cache that fills itself in as positions are asked about, instead of up front for every tile."""

    def __init__(self, world):
        super().__init__()
        self._world = world

    def __missing__(self, pos):
        v = self._world.neighbors(pos)
        self[pos] = v
        return v
