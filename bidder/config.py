"""The bidder's hardware, electricity prices and bidding strategy."""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import timedelta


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
class Tariff:
    """How much the site pays for grid energy and earns for exporting surplus generation."""
    import_price: float  # Paid per kWh taken from the grid
    export_price: float  # Earned per kWh fed into the grid, so the price of using surplus generation yourself

    # This is the unit of price used in the auction. The auction's integer prices are multiplied by this to get a currency amount.
    price_unit: float = 1e-6  # Currency per unit of the auction's integer prices

    def to_units(self, amount: float) -> int:
        """Currency to auction price units, rounded up so an ask never falls below the cost."""
        return math.ceil(round(amount / self.price_unit, 9))

    def to_currency(self, units: int) -> float:
        """Auction price units to currency, rounded to avoid floating point artifacts."""
        return units * self.price_unit

    def charge(self, energy_kwh: float, surplus_kwh: float) -> tuple[float, float]:
        """Price energy that is taken from the surplus first and from the grid after. Returns (cost, imported kWh)."""
        from_surplus = min(energy_kwh, max(surplus_kwh, 0))
        imported = energy_kwh - from_surplus
        return from_surplus * self.export_price + imported * self.import_price, imported


@dataclass(frozen=True)
class Strategy:
    """How the bidder behaves in the auction."""
    forecast_uncertainty: float = 0.1  # Relative error of forecast generation per hour of lead
    bid_markup: float = 0.0            # 0 = truthful. Anything else tests how the auction handles strategic bidders
    max_bundle_size: int = 3           # Largest task combination to bid on (the number of bids grows as 2^n)
