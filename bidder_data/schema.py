from __future__ import annotations
import numpy as np
import pandas as pd

from .power import POWER_COLUMNS
from .weather_actual import OBS_COLUMNS
from .weather_forecast import FC_COLUMNS

HOURLY_COLUMNS = ["timestamp_utc", "site", *POWER_COLUMNS, "gen_available", "coverage", *OBS_COLUMNS, *FC_COLUMNS]
FINE_COLUMNS = ["timestamp_utc", "site", *POWER_COLUMNS, "gen_available", "coverage"]

# Plausible ranges. Values outside them are reported, not removed.
RANGES = {
    "temp_c": (-50, 55), "wind_speed_10m_ms": (0, 60), "wind_speed_100m_ms": (0, 80),
    "ghi_wm2": (0, 1400), "gen_available": (0, 1), "coverage": (0, 1),
}


def compact(df: pd.DataFrame) -> pd.DataFrame:
    """float32 is far more precise than any of these measurements, and it halves the file size."""
    return df.astype({c: "float32" for c in df.columns if df[c].dtype == "float64"})


def conform(df: pd.DataFrame, site_key: str, columns: list[str]) -> pd.DataFrame:
    """Make a frame from the indexed parts, with every schema column present and in schema order."""
    out = df.copy()
    out.index.name = "timestamp_utc"
    out = out.reset_index()
    out["site"] = site_key
    for col in columns:
        if col not in out:
            out[col] = np.nan
    return out[columns]


def validate(df: pd.DataFrame, lag_h: float = 0, freq: str = "1h") -> list[str]:
    """Hard checks raise. Soft checks (ranges, gaps) come back as warnings."""
    ts = df["timestamp_utc"]
    if not ts.is_monotonic_increasing or ts.duplicated().any():
        raise ValueError("timestamp_utc is not strictly increasing")
    if (ts.diff().dropna() != pd.Timedelta(freq)).any():
        raise ValueError(f"timestamp_utc is not a regular {freq} grid")

    if "fc_issue_utc" in df and df["fc_issue_utc"].notna().any():
        leak = df["fc_issue_utc"] > ts - pd.Timedelta(hours=1 + lag_h)
        if leak.any():
            raise ValueError(f"{int(leak.sum())} rows use a forecast issued less than {1 + lag_h} h before the target hour")

    parts = df[["grid_kw", "pv_kw", "wind_kw", "other_gen_kw", "battery_kw"]].fillna(0).sum(axis=1)
    check = df["load_kw"].notna() & df["grid_kw"].notna()
    imbalance = (df["load_kw"] - parts)[check].abs()
    if (imbalance > 1e-6).any():
        raise ValueError(f"energy balance broken in {int((imbalance > 1e-6).sum())} rows (max {imbalance.max():.3f} kW)")

    warnings = []
    for col in df.columns:
        var = col.removeprefix("obs_").removeprefix("fc_")
        if var in RANGES and df[col].notna().any():
            lo, hi = RANGES[var]
            bad = int(((df[col] < lo) | (df[col] > hi)).sum())
            if bad:
                warnings.append(f"{col}: {bad} values outside [{lo}, {hi}]")
    return warnings


def summary(df: pd.DataFrame) -> str:
    ts = df["timestamp_utc"]
    lines = [f"{df['site'].iloc[0]}: {len(df)} rows, {ts.iloc[0]} -> {ts.iloc[-1]}"]
    nan_share = df.drop(columns=["timestamp_utc", "site"]).isna().mean()
    always = nan_share[nan_share == 1].index.tolist()
    partly = nan_share[(nan_share > 0) & (nan_share < 1)]
    if always:
        lines.append(f"  not available: {', '.join(always)}")
    for col, share in partly.items():
        lines.append(f"  {col}: {share:.1%} missing")
    if "fc_lead_h" in df and df["fc_lead_h"].notna().any():
        lines.append(f"  fc_lead_h: {df['fc_lead_h'].min():g}-{df['fc_lead_h'].max():g} h (median {df['fc_lead_h'].median():g})")
    return "\n".join(lines)
