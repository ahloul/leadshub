"""The weighted draw (FR-7.8, FR-7.9).

The chance that candidate *i* wins is its share of the daily budget:
P_i = B_i / Σ B_j. Each lead gets a fresh 256-bit seed from ``secrets``. The
winner follows from the seed and the weights alone, in whole cents, so
``replay(seed, weights)`` gives the same winner from a ``RoutingDrawLog`` row:

    point = int(sha256(seed)) mod Σ cents
    winner = the first candidate whose running total of cents exceeds point

Score and tier never enter the weights (FR-11.11).
"""

import hashlib
import secrets
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal


@dataclass(frozen=True)
class Candidate:
    """One campaign in the draw. ``office_id`` is kept as text in the log (offices have UUID keys)."""

    office_id: object  # a UUID
    request_id: int
    daily_budget_usd: Decimal | None


@dataclass(frozen=True)
class Draw:
    seed: str
    weights: list
    winner: dict
    drawn_weight: Decimal


def _cents(amount):
    if not amount or amount <= 0:
        return 0
    return int((Decimal(amount) * 100).to_integral_value(rounding=ROUND_HALF_UP))


def weights_for(candidates):
    """The candidates as draw rows, in order. Without any budget, every candidate counts the same."""
    rows = [
        {"office": str(c.office_id), "request": c.request_id, "cents": _cents(c.daily_budget_usd)}
        for c in candidates
    ]
    if rows and not any(row["cents"] for row in rows):
        for row in rows:
            row["cents"] = 1
    total = sum(row["cents"] for row in rows)
    for row in rows:
        row["weight"] = str((Decimal(row["cents"]) / total).quantize(Decimal("0.0001"))) if total else "0"
    return rows


def replay(seed, weights):
    """The winning row for ``seed`` and ``weights`` (a draw log's), or None if nothing can win."""
    total = sum(int(row["cents"]) for row in weights)
    if total <= 0:
        return None
    point = int(hashlib.sha256(seed.encode()).hexdigest(), 16) % total
    running = 0
    for row in weights:
        running += int(row["cents"])
        if point < running:
            return row
    return None  # unreachable: point < total


def draw(candidates, *, seed=None):
    """Draw one of ``candidates`` (``Candidate``), weighted by daily budget."""
    if not candidates:
        raise ValueError("Nothing to draw from.")
    seed = seed or secrets.token_hex(32)
    weights = weights_for(candidates)
    winner = replay(seed, weights)
    return Draw(seed=seed, weights=weights, winner=winner, drawn_weight=Decimal(winner["weight"]))
