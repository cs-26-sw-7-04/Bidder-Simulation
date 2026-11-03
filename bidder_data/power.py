from __future__ import annotations
import numpy as np
import pandas as pd

from .sites import CACHE, DATASETS, Site

POWER_COLUMNS = ["load_kw", "pv_kw", "wind_kw", "other_gen_kw", "battery_kw", "grid_kw"]


def load_aau() -> pd.DataFrame:
    """AAU smart meter (~15 s). p14 = import, p23 = export, and the export is the turbine's generation. Values are in W."""
    files = sorted((DATASETS / "AAU").glob("smartmeter_*.xlsx"))
    raw = pd.concat([pd.read_excel(f, engine="calamine") for f in files], ignore_index=True)
    raw = raw.drop_duplicates()  # Files overlap by a few rows at their boundaries
    ts = pd.to_datetime(raw["timeinstant"], format="%d-%m-%Y %H:%M:%S %z", utc=True)
    imp = raw["p14_actualpowerpplus"].to_numpy(float) / 1000
    exp = raw["p23_actualpowerpminus"].to_numpy(float) / 1000
    df = pd.DataFrame({"load_kw": imp, "wind_kw": exp, "grid_kw": imp - exp}, index=pd.DatetimeIndex(ts, name="timestamp_utc"))
    return df.sort_index()


def load_rye() -> pd.DataFrame:
    """Rye hourly data in kW. Timestamps are UTC and mark the start of each hour."""
    raw = pd.read_csv(DATASETS / "Norway Rye" / "rye_generation_and_load.csv")
    ts = pd.to_datetime(raw["index"]).dt.tz_localize("UTC")
    df = pd.DataFrame({
        "load_kw": raw["Consumption"].to_numpy(float),
        "pv_kw": raw["Solar"].to_numpy(float),
        "wind_kw": raw["Wind"].to_numpy(float),
    }, index=pd.DatetimeIndex(ts, name="timestamp_utc"))
    df["grid_kw"] = df["load_kw"] - df["pv_kw"] - df["wind_kw"]
    return df.sort_index()


def load_mexico() -> pd.DataFrame:
    """Mesa del Sol microgrid (10 s, kW, fixed UTC-7).

    GE is a gas engine (a generator), not "total consumption" as the dataset README claims. Island_mode_MCCB
    is the connection point, with + meaning import. Load is not measured, so it comes from the energy balance.
    """
    cols = {
        "PVPCS_Active_Power": "pv_kw",
        "Battery_Active_Power": "battery_kw",
        "GE_Active_Power": "ge_kw",
        "FC_Active_Power": "fc_kw",
        "Island_mode_MCCB_Active_Power": "grid_kw",
    }
    frames = [pd.read_csv(f, usecols=["Timestamp", *cols]) for f in sorted((DATASETS / "Mexico").glob("*.csv"))]
    raw = pd.concat(frames, ignore_index=True).replace(-999999.0, np.nan)
    # Some monthly files are padded to 31 days with impossible dates (e.g. 2023/02/30). Those rows are all -999999
    ts = pd.to_datetime(raw["Timestamp"], format="%Y/%m/%d %H:%M:%S", errors="coerce")
    raw, ts = raw[ts.notna()], ts[ts.notna()]
    ts = ts.dt.tz_localize("Etc/GMT+7").dt.tz_convert("UTC")
    df = raw[list(cols)].rename(columns=cols).astype(float)
    df.index = pd.DatetimeIndex(ts, name="timestamp_utc")
    df["other_gen_kw"] = df.pop("ge_kw") + df.pop("fc_kw")
    df["load_kw"] = df["grid_kw"] + df["pv_kw"] + df["other_gen_kw"] + df["battery_kw"]
    return df.sort_index()


LOADERS = {"aau": (load_aau, "AAU"), "rye": (load_rye, "Norway Rye"), "mexico": (load_mexico, "Mexico")}


def load_raw(site: Site) -> pd.DataFrame:
    """Raw power at native resolution, normalised to UTC/kW. It is cached as parquet because the xlsx/csv parsing is slow."""
    loader, folder = LOADERS[site.key]
    cache = CACHE / f"power_raw_{site.key}.parquet"
    newest_source = max(p.stat().st_mtime for p in (DATASETS / folder).iterdir() if not p.name.startswith("."))
    if cache.exists() and cache.stat().st_mtime > newest_source:
        return pd.read_parquet(cache)
    df = loader()
    cache.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(cache)
    return df


def gen_available(index: pd.DatetimeIndex, freq: str, site: Site) -> pd.Series:
    """The share of each period in which generation is allowed, using the site's local wall-clock window.

    The value is a 0-1 fraction for hourly rows and True/False for 1-minute rows.
    """
    if site.gen_window is None:
        out = pd.Series(1.0, index=index)
    else:
        start, end = site.gen_window
        minutes = pd.date_range(index[0], index[-1] + pd.Timedelta(freq), freq="1min", inclusive="left")
        local = minutes.tz_convert(site.local_tz)
        mod = local.hour * 60 + local.minute
        lo, hi = start.hour * 60 + start.minute, end.hour * 60 + end.minute
        allowed = (mod >= lo) | (mod < hi) if lo > hi else (mod >= lo) & (mod < hi)
        out = pd.Series(allowed.astype(float), index=minutes).resample(freq).mean().reindex(index)
    return out.astype(bool) if freq == "1min" else out


def to_grid(raw: pd.DataFrame, freq: str, site: Site) -> pd.DataFrame:
    """Average power onto a complete regular grid, adding `coverage` and `gen_available`.

    `coverage` is the share of minutes in the period that had at least one raw sample. For data that is
    already hourly (Rye), it is 1 when the row is present.
    """
    index = pd.date_range(raw.index[0].floor(freq), raw.index[-1].floor(freq), freq=freq, name="timestamp_utc")
    out = raw.resample(freq).mean().reindex(index)
    present = raw.notna().any(axis=1)
    native_step = raw.index.to_series().diff().median()
    if native_step >= pd.Timedelta(freq):
        coverage = present.astype(float).resample(freq).max()
    else:
        coverage = present.resample("1min").max().fillna(0).astype(float).resample(freq).mean()
    out["coverage"] = coverage.reindex(index).fillna(0.0)
    out["gen_available"] = gen_available(index, freq, site)
    for col in POWER_COLUMNS:
        if col not in out:
            out[col] = np.nan
    return out[POWER_COLUMNS + ["gen_available", "coverage"]]
