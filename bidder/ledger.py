"""Tracks won jobs and what they actually earned and cost, measured against the real surplus."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from uuid import UUID

from .config import Hardware, Tariff
from .pricing import PricedBid
from .timeseries import HOUR


@dataclass
class Job:
    task_ids: tuple[UUID, ...]
    start: datetime
    finish: datetime
    payment: int  # Auction price units
    expected_cost: float
    energy_kwh: float = 0.0
    grid_kwh: float = 0.0
    cost: float = 0.0


@dataclass
class Ledger:
    """What the bidder has committed to, and what that has earned and cost so far."""

    hw: Hardware
    tariff: Tariff
    busy_until: datetime
    jobs: list[Job] = field(default_factory=list)
    revenue: float = 0.0
    energy_cost: float = 0.0
    finished: int = 0

    def award(self, bid: PricedBid, payment: int) -> None:
        est = bid.estimate
        self.jobs.append(Job(bid.task_ids, est.start, est.finish, payment, est.cost))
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
            cost, imported = self.tariff.charge(energy, surplus_kw * dt_h)
            job.energy_kwh += energy
            job.grid_kwh += imported
            job.cost += cost

    def finish_jobs(self, now: datetime) -> list[Job]:
        """Settle the jobs that are done by `now` and return them, so their results can be reported."""
        done = [j for j in self.jobs if j.finish <= now]
        for job in done:
            self.jobs.remove(job)
            self.finished += 1
            paid = self.tariff.to_currency(job.payment)
            self.revenue += paid  # Paid on completion
            self.energy_cost += job.cost
            print(
                f"[{now}] Finished tasks {[str(t) for t in job.task_ids]}: paid {paid:.4f} ({job.payment} units), energy {job.energy_kwh:.4f} kWh "
                f"({job.grid_kwh:.4f} from grid), cost {job.cost:.4f} (expected {job.expected_cost:.4f}). "
                f"Total profit {self.revenue - self.energy_cost:.4f} over {self.finished} jobs"
            )
        return done
