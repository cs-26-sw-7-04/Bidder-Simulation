"""Clears a combinatorial reverse auction with VCG.

Bidders ask a price to run a set of tasks, and each task is worth its `max_budget` to the house. Bids are XOR: a
bidder wins at most one of its bids, because each is priced as the only work the bidder takes on (bids on {A}, {B}
and {A, B} are alternatives, and {A, B} is priced for running both back to back).

Clearing picks the allocation with the most welfare (task values less the winning asks), then pays each winner its
ask plus what it adds to that welfare: price + W* - W*_without_it. Asking the true cost is then the dominant
strategy. That payment is at most the value of the tasks won, so no submitter pays more than its budget.

Winner determination is brute force. It is a reference that is easy to check, not a fast solver: the time grows
exponentially with the number of bids.
"""
from __future__ import annotations
from dataclasses import dataclass
from uuid import UUID

from .api import Award, Bid, Outcome


@dataclass(frozen=True)
class _Candidate:
    bid: Bid
    tasks: frozenset[UUID]
    welfare: int  # Value of the tasks less the price asked


def vcg_clear(values: dict[UUID, int], bids: list[Bid]) -> Outcome:
    """Clear an auction of the tasks in `values` (task id -> value, its max budget).

    Bids naming no tasks, a task twice or a task outside the auction are left out, as are bids asking more than
    their tasks are worth, since those can never win. The outcome does not depend on the order of `bids`.
    """



    # Filter bids (:34-41): bids are dropped if they name no tasks, repeat a task, name a task outside the auction, or ask more than their tasks are worth. 
    # Each remaining bid gets welfare = sum(task values) - price. Bids are sorted first, so their arrival order can't change the result.
    candidates = []
    for bid in sorted(bids, key=lambda b: (b.placed_at, b.bidder_id, [str(t) for t in b.task_ids], b.price)):
        tasks = frozenset(bid.task_ids)
        if not tasks or len(tasks) != len(bid.task_ids) or not tasks.issubset(values):
            continue
        welfare = sum(values[t] for t in tasks) - bid.price
        if welfare >= 0:
            candidates.append(_Candidate(bid, tasks, welfare))

    welfare, winners = _best_allocation(candidates)
    awards = []
    for winner in winners:

        # For each winner, it reruns the search without any of that bidder's bids to get W*_without, then pays:
        # payment = price + (W* - W*_without)

        bidder = winner.bid.bidder_id
        without, _ = _best_allocation([c for c in candidates if c.bid.bidder_id != bidder])
        payment = winner.bid.price + welfare - without
        # The payment is per bundle, awards are per task: split it by task value, so no task pays over its budget
        shares = _split(payment, [values[t] for t in winner.bid.task_ids])
        awards += [Award(t, bidder, share) for t, share in zip(winner.bid.task_ids, shares)]
    won = {a.task_id for a in awards}
    return Outcome(awards, [t for t in values if t not in won], welfare)


# A recursive search tries every set of bids where no task or bidder appears twice, and keeps the set with the highest total welfare W*. 
# If welfare ties, it prefers the set running more tasks, then the first one found.
# This means a zero-welfare bid still beats leaving its tasks unrun.

def _best_allocation(candidates: list[_Candidate]) -> tuple[int, list[_Candidate]]:
    """The bids with the most total welfare such that no task is in two of them and no bidder wins two.

    Tries every such set of bids. Of sets with equal welfare, the one running more tasks is kept, then the first
    one tried.
    """
    best: list[_Candidate] = []
    best_key = (0, 0)  # (welfare, tasks run) of `best`, which starts as no bids at all
    chosen: list[_Candidate] = []

    def extend(start: int, tasks: frozenset[UUID], bidders: frozenset[str], welfare: int) -> None:
        """Try adding each of the candidates from `start` on to the bids chosen so far."""
        nonlocal best, best_key
        for k in range(start, len(candidates)):
            c = candidates[k]
            if c.bid.bidder_id in bidders or not c.tasks.isdisjoint(tasks):
                continue
            chosen.append(c)
            key = (welfare + c.welfare, len(tasks) + len(c.tasks))
            if key > best_key:
                best, best_key = list(chosen), key
            extend(k + 1, tasks | c.tasks, bidders | {c.bid.bidder_id}, welfare + c.welfare)
            chosen.pop()

    extend(0, frozenset(), frozenset(), 0)
    return best_key[0], best



# Payments are per bundle but awards are per task, so each payment is divided in proportion to task value. It uses whole units and gives any leftovers to the largest remainders, so no task pays over its budget.

def _split(total: int, weights: list[int]) -> list[int]:
    """Split `total` in proportion to `weights`, in whole units that add up to it (largest remainders get the rest).

    No part exceeds its weight when `total <= sum(weights)`, which VCG guarantees for a winner's payment.
    """
    if total == 0:
        return [0] * len(weights)
    whole = sum(weights)
    parts = [total * w // whole for w in weights]
    by_remainder = sorted(range(len(weights)), key=lambda i: total * weights[i] % whole, reverse=True)
    for i in by_remainder[:total - sum(parts)]:
        parts[i] += 1
    return parts
