"""Forecasts a site's power surplus from its weather forecast, for pricing tasks against it."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta

from .timeseries import HOUR


@dataclass(frozen=True)
class Slot:
    """Forecast for [start, end). Scenario surplus = surplus_kw + z * uncertainty * lead_h * fc_gen_kw."""
    start: datetime
    end: datetime
    surplus_kw: float  # + = the site would export
    fc_gen_kw: float   # Forecast generation the surplus relies on, which is what can turn out wrong
    lead_h: float


def _ewma(old: float | None, new: float, alpha: float) -> float:
    return new if old is None else old + alpha * (new - old)


def _num(row: dict, col: str) -> float | None:
    v = row.get(col)
    return v if isinstance(v, float) else None


def _wind_speed(row: dict, prefix: str) -> float | None:
    v = _num(row, f"{prefix}wind_speed_100m_ms")
    return v if v is not None else _num(row, f"{prefix}wind_speed_10m_ms")


@dataclass
class SiteForecaster:
    """Learns how the site's generation and load respond to weather, from hours that have already passed.

    Generation is modelled per source (PV from irradiance, wind from wind speed cubed up to the largest output
    seen) and load per UTC hour of day. Forecasts are applied as changes from now, so whatever the models don't
    cover (battery, gas engine, fuel cell) is assumed to stay as it is.
    """
    alpha: float = 0.05
    k_pv: float | None = None    # kW per W/m2
    k_wind: float | None = None  # kW per (m/s)^3
    wind_cap_kw: float = 0.0
    pv_last_active: datetime | None = None
    load_profile: dict[int, float] = field(default_factory=dict)

    def observe(self, row: dict) -> None:
        """Learn from a finished hourly row (its observed weather and power)."""
        ts = row["timestamp_utc"]
        pv, ghi = _num(row, "pv_kw"), _num(row, "obs_ghi_wm2")
        if pv is not None and pv > 0:
            self.pv_last_active = ts
            if ghi is not None and ghi > 100:
                self.k_pv = _ewma(self.k_pv, pv / ghi, self.alpha)

        wind, v = _num(row, "wind_kw"), _wind_speed(row, "obs_")
        if wind is not None and v is not None and v > 3 and (_num(row, "gen_available") or 0) > 0.9:
            self.k_wind = _ewma(self.k_wind, wind / v**3, self.alpha)
            self.wind_cap_kw = max(self.wind_cap_kw, wind)

        load = _num(row, "load_kw")
        if load is not None and (_num(row, "coverage") or 0) > 0.5:
            self.load_profile[ts.hour] = _ewma(self.load_profile.get(ts.hour), load, self.alpha)

    def _generation(self, row: dict, now: datetime) -> tuple[float | None, float | None]:
        """Model PV and wind (kW) for a row's forecast weather. None where the model can't say anything."""
        pv = wind = None
        ghi = _num(row, "fc_ghi_wm2")
        # The PV is sometimes offline for days. Then forecast sunshine says nothing about its output
        pv_online = self.pv_last_active is not None and now - self.pv_last_active < timedelta(hours=24)
        if self.k_pv is not None and ghi is not None and pv_online:
            pv = self.k_pv * ghi
        v = _wind_speed(row, "fc_")
        if self.k_wind is not None and v is not None:
            wind = min(self.k_wind * v**3, self.wind_cap_kw) * (_num(row, "gen_available") or 0)
        return pv, wind

    def surplus_timeline(self, now: datetime, current: dict, hourly_rows: list[dict]) -> list[Slot]:
        """Forecast the surplus from `now` to the end of the given hourly rows.

        `current` is the latest 1-minute power row. `hourly_rows` start with the hour containing `now`. A row's
        forecast is only used if its run was issued by `now`. Later hours keep the last usable forecast.
        """
        surplus_now = -(current.get("grid_kw") or 0.0)
        if not hourly_rows:
            return []
        first_end = hourly_rows[0]["timestamp_utc"] + HOUR
        slots = [Slot(now, first_end, surplus_now, 0.0, 0.0)]

        # The forecast for the current hour is the reference the changes are measured from
        pv_ref, wind_ref = self._generation(hourly_rows[0], now)
        load_ref = self.load_profile.get(now.hour)
        surplus, fc_gen = surplus_now, 0.0
        for row in hourly_rows[1:]:
            start = row["timestamp_utc"]
            issue = row.get("fc_issue_utc")
            if isinstance(issue, datetime) and issue <= now:
                pv, wind = self._generation(row, now)
                delta, fc_gen = 0.0, 0.0
                for model, ref in ((pv, pv_ref), (wind, wind_ref)):
                    if model is not None and ref is not None:
                        delta += model - ref
                        fc_gen += model
                load = self.load_profile.get(start.hour)
                if load is not None and load_ref is not None:
                    delta -= load - load_ref
                surplus = surplus_now + delta
            slots.append(Slot(start, start + HOUR, surplus, fc_gen, (start - now) / HOUR))
        return slots
