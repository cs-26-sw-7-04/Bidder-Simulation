from __future__ import annotations
import pandas as pd

from . import power, schema, weather_actual, weather_forecast
from .sites import PROCESSED, SITES


def build_site(key: str, *, skip_forecast: bool = False, lag_h: float = 0) -> pd.DataFrame:
    """Build data/processed/{key}_hourly.parquet (and {key}_power_1min.parquet if the raw data is fine enough)."""
    site = SITES[key]
    print(f"[{key}] loading power")
    raw = power.load_raw(site)
    hourly = power.to_grid(raw, "1h", site)

    print(f"[{key}] actual weather")
    parts = [hourly, weather_actual.fetch(site, hourly.index)]
    if not skip_forecast:
        print(f"[{key}] forecasts ({site.fc_model}, issued >= {1 + lag_h:g} h ahead)")
        parts.append(weather_forecast.fetch(site, hourly.index, lag_h))
    df = schema.conform(pd.concat(parts, axis=1), key, schema.HOURLY_COLUMNS)
    if skip_forecast:
        df["fc_model"] = None

    for w in schema.validate(df, lag_h):
        print(f"[{key}] warning: {w}")
    print(schema.summary(df))

    PROCESSED.mkdir(parents=True, exist_ok=True)
    schema.compact(df).to_parquet(PROCESSED / f"{key}_hourly.parquet", index=False, compression="zstd")

    if site.has_fine_power:
        fine = schema.conform(power.to_grid(raw, "1min", site), key, schema.FINE_COLUMNS)
        schema.validate(fine, freq="1min")
        if site.gen_window is not None:
            outside = int(((fine["wind_kw"] > 0) & ~fine["gen_available"]).sum())
            print(f"[{key}] {outside} minutes with turbine output outside the allowed window (kept as measured)")
        schema.compact(fine).to_parquet(PROCESSED / f"{key}_power_1min.parquet", index=False, compression="zstd")
        print(f"[{key}] 1-minute power: {len(fine)} rows")
    return df


def load_site(key: str, resolution: str = "1h") -> pd.DataFrame:
    """Read a processed site, indexed by timestamp_utc. Use resolution "1h" (everything) or "1min" (power only)."""
    name = f"{key}_hourly.parquet" if resolution == "1h" else f"{key}_power_1min.parquet"
    return pd.read_parquet(PROCESSED / name).set_index("timestamp_utc")
