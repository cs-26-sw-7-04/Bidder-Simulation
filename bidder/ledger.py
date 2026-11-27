"""Tracks won jobs and what they actually earned and cost, measured against the real surplus."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from uuid import UUID

from .config import CostModel, Hardware
from .pricing import PricedBid, grid_import
from .timeseries import HOUR


@dataclass
class Job:
    task_ids: tuple[UUID, ...]
    start: datetime
    finish: datetime
    payment: int  # Auction price units
    expected_cost: float  # Auction price units
    energy_kwh: float = 0.0
    grid_kwh: float = 0.0
    cost_factor: float = 1.0  # The combination's synergy, as priced (see `CostModel.synergy`)


@dataclass
class Ledger:
    """What the bidder has committed to, and what that has earned and cost so far (in auction price units)."""

    hw: Hardware
    costs: CostModel
    busy_until: datetime
    jobs: list[Job] = field(default_factory=list)
    revenue: float = 0.0
    cost: float = 0.0
    finished: int = 0

    def award(self, bid: PricedBid, payment: int) -> None:
        est = bid.estimate
        self.jobs.append(Job(bid.task_ids, est.start, est.finish, payment, bid.true_cost_units(self.costs),
                             cost_factor=est.cost_factor))
        self.busy_until = max(self.busy_until, est.finish)

    def account(self, start: datetime, end: datetime, row: dict | None) -> None:
        """Charge the energy the jobs used in [start, end) against the measured surplus."""
        surplus_kw = -(row.get("grid_kw") or 0.0) if row else 0.0
        for job in self.jobs:
            a, b = max(start, job.start), min(end, job.finish)
            if b <= a:
                continue
            dt_h = (b - a) / HOUR
            energy = self.hw.marginal_kw * dt_h
            job.energy_kwh += energy
            job.grid_kwh += grid_import(energy, surplus_kw * dt_h)

    def realised_cost(self, job: Job) -> float:
        """What the job actually cost, in auction price units: the measured grid import plus the operational cost,
        with the same synergy it was priced with."""
        return self.costs.cost(job.grid_kwh, job.finish - job.start) * job.cost_factor

    def finish_jobs(self, now: datetime) -> list[Job]:
        """Settle the jobs that are done by `now` and return them, so their results can be reported."""
        done = [j for j in self.jobs if j.finish <= now]
        for job in done:
            self.jobs.remove(job)
            self.finished += 1
            cost = self.realised_cost(job)
            self.revenue += job.payment  # Paid on completion
            self.cost += cost
            print(
                f"[{now}] Finished tasks {[str(t) for t in job.task_ids]}: paid {job.payment} units, "
                f"energy {job.energy_kwh:.6f} kWh ({job.grid_kwh:.6f} from grid), cost {cost:.1f} units "
                f"(expected {job.expected_cost:.1f}). Total profit {self.revenue - self.cost:.1f} units over {self.finished} jobs"
            )
        return done
