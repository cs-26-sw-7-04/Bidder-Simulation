"""Tracks won jobs and what they actually earned and cost, measured against the real surplus."""
from __future__ import annotations
from dataclasses import dataclass, field
from datetime import datetime

from .config import Hardware, Tariff
from .pricing import Bid
from .timeseries import HOUR


@dataclass
class Job:
    task_ids: tuple[int, ...]
    start: datetime
    finish: datetime
    payment: float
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

    def award(self, bid: Bid, payment: float) -> None:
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

    def finish_jobs(self, now: datetime) -> None:
        for job in [j for j in self.jobs if j.finish <= now]:
            self.jobs.remove(job)
            self.finished += 1
            self.revenue += job.payment  # Paid on completion
            self.energy_cost += job.cost
            print(f"[{now}] Finished tasks {list(job.task_ids)}: paid {job.payment:.4f}, energy {job.energy_kwh:.4f} kWh "
                  f"({job.grid_kwh:.4f} from grid), cost {job.cost:.4f} (expected {job.expected_cost:.4f}). "
                  f"Total profit {self.revenue - self.energy_cost:.4f} over {self.finished} jobs")
