"""Prices tasks against the forecast surplus and turns them into bids.

The auction house runs a VCG reverse auction: the bidder is paid for completing tasks, and asking
for its true cost is the dominant strategy. So the bid price is the expected grid energy needed to
run the tasks, given the site's forecast power surplus (energy from the surplus is free, only the
energy imported from the grid counts), plus an operational cost per minute of runtime.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime
from math import comb
from uuid import UUID

from .api import BundleBid, TaskOffer
from .config import CostModel, Hardware, Strategy
from .forecasting import Slot
from .timeseries import HOUR


def grid_import(energy_kwh: float, surplus_kwh: float) -> float:
    """The part of `energy_kwh` that has to come from the grid, when the surplus is used first."""
    return energy_kwh - min(energy_kwh, max(surplus_kwh, 0))


@dataclass(frozen=True)
class Estimate:
    """The expected cost of running a task combination, and when it would run."""

    energy_kwh: float
    grid_kwh: float  # Expected share of the energy that has to be imported. This is the cost
    start: datetime
    finish: datetime
    cost_factor: float = 1.0  # The combination's synergy (see `CostModel.synergy`); 1 when not priced together


@dataclass(frozen=True)
class PricedBid:
    """A bid on a task combination, with the estimate behind its price (in auction price units)."""

    task_ids: tuple[UUID, ...]
    price: int
    estimate: Estimate

    def to_request(self) -> BundleBid:
        """Convert this priced bid into an auction bundle."""
        return BundleBid(list(self.task_ids), self.price)

    def true_cost_units(self, costs: CostModel) -> float:
        """The expected cost without markup, in auction price units: what the bundle is really worth to ask."""
        e = self.estimate
        return costs.cost(e.grid_kwh, e.finish - e.start) * e.cost_factor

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
    uncertainty: float,
    check_deadlines: bool = True,
) -> Estimate | None:
    """Price running `tasks` back to back from `start`. None if a deadline is missed or the forecast runs out.

    With `check_deadlines=False` a missed deadline is priced anyway (see `missed_deadline`)."""

    finish = start
    for task in tasks:
        finish += hw.runtime(task.resources.flops)
        if check_deadlines and finish > task.deadline:
            return None
    if not timeline or finish > timeline[-1].end:
        return None

    # Grid import is convex in the surplus (a shortfall costs more than an equal excess saves),
    # so average a low, mid and high generation scenario instead of pricing the mid one only
    grid_kwh = 0.0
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
            grid_kwh += weight * grid_import(energy, surplus * dt_h)
    energy_kwh = hw.marginal_kw * (finish - start) / HOUR
    return Estimate(energy_kwh, grid_kwh, start, finish)


def make_bids(
    tasks: list[TaskOffer],
    now: datetime,
    busy_until: datetime,
    timeline: list[Slot],
    hw: Hardware,
    costs: CostModel,
    strategy: Strategy,
    exact_limit: int = 50_000,
    beam_width: int = 128,
) -> list[PricedBid]:
    """One bid per task combination that fits its deadlines.

    Offers don't show the buyer's budget, so whether a bid is worth it to the buyer is left to the auction.

    VCG is combinatorial, and costs don't add up: a second task can push the first one's runtime out of a
    surplus window. So every combination up to `max_bundle_size` is priced on its own.

    Combinations are built one task at a time, and only feasible ones are extended: run earliest deadline
    first, adding a task never makes the others finish sooner, so a combination that misses a deadline (or
    runs past the forecast) can't be fixed by adding more. When there are at most `exact_limit` combinations
    every feasible one is priced. Above that (32 tasks with bundles of 8 is 15 million), each size only
    extends the `beam_width` cheapest per task, which is what `select_bundles` keeps in the end anyway.
    """
    start = max(now, busy_until)
    tasks = sorted(tasks, key=lambda task: task.deadline)  # Earliest deadline first, so index order is run order
    max_size = min(strategy.max_bundle_size, len(tasks))
    exhaustive = sum(comb(len(tasks), k) for k in range(1, max_size + 1)) <= exact_limit

    def price(combo: tuple[int, ...]) -> PricedBid | None:
        ordered = [tasks[i] for i in combo]
        est = expected_cost(ordered, start, timeline, hw, strategy.forecast_uncertainty)
        if est is None:
            return None
        est = replace(est, cost_factor=costs.synergy(task.task_id for task in ordered))
        bid = PricedBid(tuple(task.task_id for task in ordered), 0, est)
        units = costs.to_units(bid.true_cost_units(costs) * (1 + strategy.bid_markup))
        return replace(bid, price=units)

    bids: list[PricedBid] = []
    level = {(i,): bid for i in range(len(tasks)) if (bid := price((i,))) is not None}
    for size in range(1, max_size + 1):
        bids.extend(level.values())
        if size == max_size or not level:
            break
        if exhaustive:
            # Each combination is reached once, from its prefix, which has to be feasible itself
            parents, extend = level, lambda combo: range(combo[-1] + 1, len(tasks))
        else:
            parents = dict(sorted(level.items(), key=lambda kv: kv[1].price / size)[:beam_width])
            extend = lambda combo: (j for j in range(len(tasks)) if j not in combo)
        tried: set[tuple[int, ...]] = set()
        nxt: dict[tuple[int, ...], PricedBid] = {}
        for combo in parents:
            for j in extend(combo):
                key = tuple(sorted((*combo, j)))
                if key in tried:
                    continue
                tried.add(key)
                if (bid := price(key)) is not None:
                    nxt[key] = bid
        level = nxt
    return bids


def select_bundles(bids: list[PricedBid], limit: int) -> list[PricedBid]:
    """Keep at most `limit` bundles (the house's cap) without losing the combinatorial structure.

    Every task keeps its single bundle first, so any task can still be won. The rest of the room goes to
    combinations, cheapest per task first, since those are the ones that can beat the singles.
    """
    # If the number of bundles is already under the limit, return them all.
    if len(bids) <= limit:
        return bids
    # Keeps single-task bids first, sorted by lowest price.
    singles = sorted((b for b in bids if len(b.task_ids) == 1), key=lambda b: b.price)[:limit]
    # Sorts multi-task bundles by price per task.
    combos = sorted((b for b in bids if len(b.task_ids) > 1), key=lambda b: b.price / len(b.task_ids))
    # Adds combinations until the limit is reached.
    return singles + combos[:limit - len(singles)]


def missed_deadline(tasks: list[TaskOffer], start: datetime, hw: Hardware) -> bool:
    """Whether running `tasks` back to back from `start`, in this order, finishes any of them after its deadline."""
    finish = start
    for task in tasks:
        finish += hw.runtime(task.resources.flops)
        if finish > task.deadline:
            return True
    return False


def reschedule(
    bid: PricedBid,
    start: datetime,
    offers: dict[UUID, TaskOffer] | None,
    timeline: list[Slot] | None,
    hw: Hardware,
    uncertainty: float = 0.0,
) -> tuple[PricedBid, bool]:
    """Move a won bid to run from `start`, when it was priced to start earlier, and say whether it now misses a
    deadline. The machine runs one job at a time, but a bidder prices every open auction against the same free
    time, so winning several at once queues all but the first behind the others.

    The tasks keep their order, the price stays what was asked (the house pays it), and the estimate is priced again
    on the timeline the bid was priced against, keeping the combination's synergy. Past the end of that forecast, or
    without the offers, the estimate is only moved in time."""
    if start <= bid.estimate.start:
        return bid, False
    ordered = [offers[t] for t in bid.task_ids] if offers and all(t in offers for t in bid.task_ids) else None
    late = missed_deadline(ordered, start, hw) if ordered else False
    estimate = expected_cost(ordered, start, timeline, hw, uncertainty, check_deadlines=False) \
        if ordered and timeline else None
    if estimate is None:
        estimate = replace(bid.estimate, start=start, finish=bid.estimate.finish + (start - bid.estimate.start))
    else:
        estimate = replace(estimate, cost_factor=bid.estimate.cost_factor)
    return replace(bid, estimate=estimate), late


def combine_singles(
    bids: list[PricedBid],
    task_ids: set[UUID],
    offers: dict[UUID, TaskOffer] | None = None,
    start: datetime | None = None,
    timeline: list[Slot] | None = None,
    hw: Hardware | None = None,
    uncertainty: float = 0.0,
) -> tuple[PricedBid | None, bool]:
    """A bid for several tasks won together that were never priced together (a per-task house assumes the costs of
    single tasks just add up). Returns the bid and whether running the tasks back to back misses a deadline.

    The price is the sum of the single asks, since that is what the house was told. Given the offers, the start and
    the timeline the bids were priced against, the estimate is priced again for the whole set, run back to back
    earliest deadline first: later tasks then start later, possibly outside a surplus window, so the cost does not
    simply add up. Without them, or past the end of the forecast, the single estimates are added up instead.
    """
    singles = {b.task_ids[0]: b for b in bids if len(b.task_ids) == 1}
    if not task_ids or not task_ids <= singles.keys():
        return None, False
    price = sum(singles[t].price for t in task_ids)

    if offers is not None and start is not None and timeline and hw is not None and task_ids <= offers.keys():
        ordered = sorted((offers[t] for t in task_ids), key=lambda task: task.deadline)
        late = missed_deadline(ordered, start, hw)
        estimate = expected_cost(ordered, start, timeline, hw, uncertainty, check_deadlines=False)
        if estimate is not None:
            return PricedBid(tuple(task.task_id for task in ordered), price, estimate), late
    else:
        late = False

    # Fallback: the single estimates added up, run back to back from the earliest start
    parts = [singles[t] for t in sorted(task_ids, key=lambda t: singles[t].estimate.finish)]
    first = min(p.estimate.start for p in parts)
    run_time = sum((p.estimate.finish - p.estimate.start for p in parts), first - first)
    estimate = Estimate(
        energy_kwh=sum(p.estimate.energy_kwh for p in parts),
        grid_kwh=sum(p.estimate.grid_kwh for p in parts), start=first, finish=first + run_time,
    )
    return PricedBid(tuple(p.task_ids[0] for p in parts), price, estimate), late
