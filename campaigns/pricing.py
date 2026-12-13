"""What a broker's budget means in money (ROADMAP Q2, decided 2026-11-21; SRS §4.4, FR-8.7).

The broker's budget caps the media cost they see. The ad network gets less,
because the displayed media cost carries the 16% media margin:

    Displayed Media Cost = Actual Ad Spend × 1.16
    Service Fee          = Actual Ad Spend × 0.10

So a $30 daily budget means, for that day, at most:

- $25.86 actual ad spend, the platform cap the media buyer sets on Meta or
  Google (internal: brokers and developers never see it, FR-9.14);
- $30.00 media cost and $2.59 service fee, $32.59 charged, which the broker
  sees.

Spend Tiers (ROADMAP M8) will lower the service fee for some offices.
"""

from dataclasses import dataclass
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal

MEDIA_MARKUP = Decimal("1.16")  # FR-8.7: displayed media cost ÷ actual ad spend
SERVICE_FEE_RATE = Decimal("0.10")  # FR-8.7: of actual ad spend
CENT = Decimal("0.01")


def platform_cap(budget):
    """The most the ad network may spend for ``budget``: budget ÷ 1.16, rounded down to the cent.

    Rounded down, so the media cost shown to the broker never goes over their budget.
    """
    if budget is None:
        return None
    return (Decimal(budget) / MEDIA_MARKUP).quantize(CENT, rounding=ROUND_DOWN)


@dataclass(frozen=True)
class BudgetBreakdown:
    """What the broker sees for a budget: the media cost it caps, the fee on top, the total."""

    media_cost: Decimal
    service_fee: Decimal
    total: Decimal

    @property
    def media_cost_text(self):
        return _usd(self.media_cost)

    @property
    def service_fee_text(self):
        return _usd(self.service_fee)

    @property
    def total_text(self):
        return _usd(self.total)


def breakdown(budget):
    """The broker's view of ``budget`` (None until a budget is set)."""
    if not budget:
        return None
    budget = Decimal(budget)
    fee = (budget * SERVICE_FEE_RATE / MEDIA_MARKUP).quantize(CENT, rounding=ROUND_HALF_UP)
    return BudgetBreakdown(media_cost=budget, service_fee=fee, total=budget + fee)


def _usd(amount):
    return f"${amount:,.2f}"


def daily_budget(budget_kind, budget, starts_on, ends_on):
    """A budget as an amount a day, for the weighted draw (FR-7.8).

    A daily budget is itself. A total budget is spread over its scheduled days
    (ROADMAP Q21b, CONFIRM), the first and last included. None without an
    amount, or for a total budget without both dates.
    """
    if not budget:
        return None
    budget = Decimal(budget)
    if budget_kind != "lifetime":
        return budget
    if not (starts_on and ends_on) or ends_on < starts_on:
        return None
    days = (ends_on - starts_on).days + 1
    return (budget / days).quantize(CENT, rounding=ROUND_HALF_UP)
