"""Events: everything that happened in a turn. Feeds the log and (later) each person's memory."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field


@dataclass
class Event:
    turn: int
    kind: str
    actor: str | None = None
    data: dict = field(default_factory=dict)
    involves: list[str] = field(default_factory=list)  # other people this event concerns

    def concerns(self, person_id: str) -> bool:
        return self.actor == person_id or person_id in self.involves

    def to_dict(self) -> dict:
        return asdict(self)
