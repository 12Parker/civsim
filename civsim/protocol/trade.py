"""Trade offers between two people."""
from __future__ import annotations

from dataclasses import dataclass

OFFER_LIFETIME = 3          # turns the recipient has to respond
MAX_OPEN_OFFERS = 3         # per person
OFFER_RANGE = 2             # Chebyshev distance


@dataclass
class TradeOffer:
    id: str
    from_id: str
    to_id: str
    give: dict[str, int]
    want: dict[str, int]
    created_turn: int
    expires_turn: int
    status: str = "pending"   # pending | accepted | declined | expired | failed

    def to_dict(self) -> dict:
        return {"id": self.id, "from": self.from_id, "to": self.to_id,
                "give": dict(self.give), "want": dict(self.want),
                "created_turn": self.created_turn, "expires_turn": self.expires_turn,
                "status": self.status}
