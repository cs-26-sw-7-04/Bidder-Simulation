"""The bidder's hardware, cost model and bidding strategy."""
from __future__ import annotations

import math
import random
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import timedelta

MINUTE = timedelta(minutes=1)


@dataclass(frozen=True)
class Hardware:
    """The bidder's hardware, which determines how fast it can run tasks and how much energy it uses."""
    peak_gflops: float
    efficiency: float     # Share of peak FLOPS a real workload achieves
    max_power_w: float    # Power draw at full load
    idle_power_w: float   # Power draw when idle, spent whether or not a task runs

    @property
    def flops_per_s(self) -> float:
        """The actual FLOPS the hardware can sustain on a real workload, which is what matters for runtime."""
        return self.peak_gflops * 1e9 * self.efficiency

    @property
    def marginal_kw(self) -> float:
        """The extra power draw of running a task, which is what matters for energy cost."""
        return max(self.max_power_w - self.idle_power_w, 0) / 1000

    def runtime(self, flops: float) -> timedelta:
        """How long it would take to run a task with the given number of FLOPS on this hardware."""
        return timedelta(seconds=flops / self.flops_per_s)


@dataclass(frozen=True)
class CostModel:
    """What running tasks costs the bidder, in the auction's integer price units.

    The cost is the grid energy the tasks import, plus a fixed operational cost (wear, maintenance and other costs
    that aren't electricity) for every minute they run.
    """
    kwh_per_unit: float = 1 / 300_000    # kWh of grid energy per unit of the auction's integer prices
    operational_cost_per_min: float = 0  # Auction price units per minute of runtime, for costs that aren't electricity
    bundle_synergy: float = 0.0          # Largest share of a combination's cost saved by running it as one job
    synergy_share: float = 1.0           # Share of combinations that have a synergy at all
    synergy_seed: str = ""               # Which combinations, and by how much; give each bidder its own

    def cost(self, grid_kwh: float, runtime: timedelta) -> float:
        """The cost of importing `grid_kwh` and running for `runtime`, in auction price units (not rounded)."""
        return grid_kwh / self.kwh_per_unit + self.operational_cost_per_min * runtime / MINUTE

    def synergy(self, task_ids: Iterable[object]) -> float:
        """The factor on the cost of running `task_ids` as one job: 1 for a single task, else 1 - d, with d drawn
        uniformly from [0, bundle_synergy] for a `synergy_share` of the combinations (shared setup, a warm cache,
        one image pull, inputs that overlap). Seeded by the bidder and the combination, so the same combination
        always gets the same factor, at bid time and when the job is settled. The bid prices it in, so it stays
        truthful: an award of tasks never priced together (see `combine_singles`) gets no synergy."""
        ids = sorted(map(str, task_ids))
        if len(ids) < 2 or self.bundle_synergy <= 0:
            return 1.0
        rng = random.Random(f"{self.synergy_seed}:{','.join(ids)}")
        if rng.random() >= self.synergy_share:
            return 1.0
        return 1.0 - rng.uniform(0.0, self.bundle_synergy)

    @staticmethod
    def to_units(cost: float) -> int:
        """A cost to an integer auction price, rounded up so an ask never falls below the cost."""
        return math.ceil(round(cost, 9))


@dataclass(frozen=True)
class Strategy:
    """How the bidder behaves in the auction."""
    forecast_uncertainty: float = 0.1  # Relative error of forecast generation per hour of lead
    bid_markup: float = 0.0            # 0 = truthful. Anything else tests how the auction handles strategic bidders
    max_bundle_size: int = 3           # Largest task combination to bid on (the number of bids grows as 2^n)
