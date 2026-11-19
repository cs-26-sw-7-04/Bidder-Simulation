"""Prices tasks against the forecast surplus and turns them into bids.

The auction house runs a VCG reverse auction: the bidder is paid for completing tasks, and asking
for its true cost is the dominant strategy. So the bid price is the expected marginal energy cost
of running the tasks, priced against the site's forecast power surplus (energy that would otherwise
be exported is cheap, grid energy is not).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from itertools import combinations
from uuid import UUID

from .api import BidRequest, TaskOffer
from .config import Hardware, Strategy, Tariff
from .forecasting import Slot
from .timeseries import HOUR


@dataclass(frozen=True)
class Estimate:
    """The expected cost of running a task combination, and when it would run."""

    cost: float
    energy_kwh: float
    grid_kwh: float  # Expected share of the energy that has to be imported
    start: datetime
    finish: datetime


@dataclass(frozen=True)
class PricedBid:
    """A bid on a task combination, with the estimate behind its price (in auction price units)."""

    task_ids: tuple[UUID, ...]
    price: int
    estimate: Estimate

    def to_request(self) -> BidRequest:
        """Convert to a BidRequest, which is what the auction house sees."""
        return BidRequest(list(self.task_ids), self.price)

    def to_dict(self) -> dict:
        """Convert to a dict for JSON serialization, with the estimate broken out."""
        e = self.estimate
        return {
            "tasks": [str(t) for t in self.task_ids],
            "price": self.price,
            "est_start": e.start.isoformat(),
            "est_finish": e.finish.isoformat(),
            "energy_kwh": round(e.energy_kwh, 6),
            "grid_kwh": round(e.grid_kwh, 6),
        }


def expected_cost(
    tasks: list[TaskOffer],
    start: datetime,
    timeline: list[Slot],
    hw: Hardware,
    tariff: Tariff,
    uncertainty: float,
) -> Estimate | None:
    """Price running `tasks` back to back from `start`. None if a deadline is missed or the forecast runs out."""

    finish = start
    for task in tasks:
        finish += hw.runtime(task.resources.flops)
        if finish > task.deadline:
            return None
    if not timeline or finish > timeline[-1].end:
        return None

    # Grid cost is convex in the surplus (a shortfall costs more than an equal excess saves),
    # so average a low, mid and high generation scenario instead of pricing the mid one only
    cost = grid_kwh = 0.0
    for z, weight in ((-1, 0.25), (0, 0.5), (1, 0.25)):
        for slot in timeline:
            # Tasks run back to back, so their combined overlap with the slot is one interval
            a, b = max(start, slot.start), min(finish, slot.end)
            if b <= a:
                continue
            dt_h = (b - a) / HOUR
            energy = hw.marginal_kw * dt_h
            scale = max(-1.0, min(1.0, z * uncertainty * slot.lead_h))
            surplus = slot.surplus_kw + scale * slot.fc_gen_kw
            slot_cost, imported = tariff.charge(energy, surplus * dt_h)
            cost += weight * slot_cost
            grid_kwh += weight * imported
    energy_kwh = hw.marginal_kw * (finish - start) / HOUR
    return Estimate(cost, energy_kwh, grid_kwh, start, finish)


def make_bids(
    tasks: list[TaskOffer],
    now: datetime,
    busy_until: datetime,
    timeline: list[Slot],
    hw: Hardware,
    tariff: Tariff,
    strategy: Strategy,
) -> list[PricedBid]:
    """One bid per task combination that fits its deadlines.

    Offers don't show the buyer's budget, so whether a bid is worth it to the buyer is left to the auction.

    VCG is combinatorial, and costs don't add up: a second task can push the first one's runtime out of a
    surplus window. So every combination up to `max_bundle_size` is priced on its own.
    """
    start = max(now, busy_until)
    bids = []
    for size in range(1, min(strategy.max_bundle_size, len(tasks)) + 1):
        for combo in combinations(tasks, size):
            ordered = sorted(
                combo, key=lambda task: task.deadline
            )  # Earliest deadline first
            est = expected_cost(
                ordered, start, timeline, hw, tariff, strategy.forecast_uncertainty
            )
            if est is None:
                continue
            price = tariff.to_units(est.cost * (1 + strategy.bid_markup))
            bids.append(PricedBid(tuple(task.task_id for task in ordered), price, est))
    return bids
