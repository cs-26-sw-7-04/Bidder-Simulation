from __future__ import annotations
import io

import h5py
import numpy as np
import pandas as pd

from . import http
from .sites import ASOS_STATION, DATASETS, DMI_MUNICIPALITY, DMI_STATION, Site

# Only weather that drives generation: wind for the turbines, irradiance and temperature for PV
WEATHER_VARS = ["temp_c", "wind_speed_10m_ms", "wind_speed_100m_ms", "ghi_wm2"]
OBS_COLUMNS = [f"obs_{v}" for v in WEATHER_VARS] + ["obs_wind_is_reanalysis"]

DMI_URL = "https://opendataapi.dmi.dk/v2/climateData/collections/{collection}/items"
ERA5_URL = "https://archive-api.open-meteo.com/v1/archive"
IEM_URL = "https://mesonet.agron.iastate.edu/cgi-bin/request/asos.py"

# Open-Meteo variable -> our variable. shortwave_radiation is the mean over the preceding hour.
# More is requested than we keep, so that already-cached responses (the cache key includes the params) stay valid.
OPEN_METEO_VARS = {
    "temperature_2m": "temp_c",
    "wind_speed_10m": "wind_speed_10m_ms",
    "wind_direction_10m": "wind_dir_10m_deg",
    "wind_speed_100m": "wind_speed_100m_ms",
    "cloud_cover": "cloud_cover_frac",
    "shortwave_radiation": "ghi_wm2",
    "pressure_msl": "pressure_msl_hpa",
}


def open_meteo_frame(hourly: dict) -> pd.DataFrame:
    """Turn an Open-Meteo `hourly` block into our variables, indexed by hour-beginning UTC.

    Irradiance is stamped at the end of its hour, so it is shifted back one hour to become the mean over [t, t+1h).
    """
    idx = pd.DatetimeIndex(pd.to_datetime(hourly["time"]).tz_localize("UTC"), name="timestamp_utc")
    df = pd.DataFrame({ours: pd.to_numeric(pd.Series(hourly.get(theirs), index=idx), errors="coerce")
                       for theirs, ours in OPEN_METEO_VARS.items()})
    df["cloud_cover_frac"] /= 100
    df["ghi_wm2"] = df["ghi_wm2"].shift(-1)
    return df


def era5(site: Site, start: pd.Timestamp, end: pd.Timestamp) -> pd.DataFrame:
    """ERA5 reanalysis from Open-Meteo. `models=era5` is explicit because the default mixes in ECMWF forecasts for recent dates."""
    df = None
    for a in pd.date_range(start.normalize(), end, freq="180D"):
        # Chunks overlap by a day so the irradiance shift doesn't leave a gap at each seam
        b = min(a + pd.Timedelta(days=180), end + pd.Timedelta(days=1))
        d = http.get_json(ERA5_URL, {
            "latitude": site.lat, "longitude": site.lon, "models": "era5",
            "start_date": a.strftime("%Y-%m-%d"), "end_date": b.strftime("%Y-%m-%d"),
            "hourly": ",".join(OPEN_METEO_VARS), "wind_speed_unit": "ms", "timezone": "GMT",
        })
        if d is None:
            raise RuntimeError(f"ERA5 request failed for {site.key} {a:%Y-%m-%d}..{b:%Y-%m-%d}")
        part = open_meteo_frame(d["hourly"])
        df = part if df is None else df.combine_first(part)
    return df


def dmi_climate(collection: str, id_field: str, id_value: str, parameter: str,
                start: pd.Timestamp, end: pd.Timestamp) -> pd.Series:
    """Hourly DMI climateData values (QC'd, no API key needed), indexed by the start of each hour in UTC."""
    values = {}
    for a in pd.date_range(start.normalize() - pd.offsets.MonthBegin(1), end, freq="MS"):
        b = a + pd.offsets.MonthBegin(1)
        d = http.get_json(DMI_URL.format(collection=collection), {
            id_field: id_value, "parameterId": parameter, "timeResolution": "hour",
            "datetime": f"{a:%Y-%m-%dT%H:%M:%SZ}/{b:%Y-%m-%dT%H:%M:%SZ}", "limit": 300000,
        })
        for f in (d or {}).get("features", []):
            p = f["properties"]
            values[pd.Timestamp(p["from"]).tz_convert("UTC")] = p["value"]
    return pd.Series(values, dtype=float).sort_index()


def aau_actual(site: Site, start: pd.Timestamp, end: pd.Timestamp) -> pd.DataFrame:
    station = lambda p: dmi_climate("stationValue", "stationId", DMI_STATION, p, start, end)
    df = pd.DataFrame({
        "temp_c": station("mean_temp"),
        "wind_speed_10m_ms": station("mean_wind_speed"),
        "ghi_wm2": dmi_climate("municipalityValue", "municipalityId", DMI_MUNICIPALITY, "mean_radiation", start, end),
    })
    return df


def mexico_actual(site: Site, start: pd.Timestamp, end: pd.Timestamp) -> pd.DataFrame:
    """Routine hourly METARs from Albuquerque Sunport via the Iowa Environmental Mesonet."""
    a, b = start - pd.Timedelta(hours=1), end + pd.Timedelta(days=1)
    body = http.get(IEM_URL, {
        "station": ASOS_STATION, "data": ["tmpf", "sknt"],
        "year1": a.year, "month1": a.month, "day1": a.day, "year2": b.year, "month2": b.month, "day2": b.day,
        "tz": "Etc/UTC", "format": "onlycomma", "latlon": "no", "missing": "M", "trace": "T",
        "direct": "no", "report_type": "3",
    })
    raw = pd.read_csv(io.BytesIO(body), na_values=["M"])
    # METARs are issued around :52, so they are snapped to the nearest hour
    ts = pd.to_datetime(raw["valid"]).dt.tz_localize("UTC").dt.round("1h")
    df = pd.DataFrame({
        "temp_c": (raw["tmpf"].to_numpy(float) - 32) * 5 / 9,
        "wind_speed_10m_ms": raw["sknt"].to_numpy(float) * 0.514444,
    }, index=pd.DatetimeIndex(ts, name="timestamp_utc"))
    return df[~df.index.duplicated(keep="last")]


def rye_actual(site: Site, start: pd.Timestamp, end: pd.Timestamp) -> pd.DataFrame:
    """Measured 10 m wind speed shipped with the dataset (runs until 2020-11-01)."""
    with h5py.File(DATASETS / "Norway Rye" / "met_data.h5", "r") as f:
        g = f["lat63_41_lon10_11/wind_speed_10m/actual"]
        idx = pd.DatetimeIndex(pd.to_datetime(g["index"][:], utc=True), name="timestamp_utc")
        return pd.DataFrame({"wind_speed_10m_ms": g["values"][:]}, index=idx)


SITE_ACTUAL = {"aau": aau_actual, "mexico": mexico_actual, "rye": rye_actual}


def fetch(site: Site, index: pd.DatetimeIndex) -> pd.DataFrame:
    """Actual weather on the hourly `index`. Measurements come first, and ERA5 fills whatever they don't cover.

    100 m wind always comes from ERA5, because none of the stations measure it.
    """
    start, end = index[0], index[-1]
    measured = SITE_ACTUAL[site.key](site, start, end).reindex(index)
    reanalysis = era5(site, start, end).reindex(index)
    out = pd.DataFrame(index=index)
    for v in WEATHER_VARS:
        m = measured[v] if v in measured else pd.Series(np.nan, index=index)
        out[f"obs_{v}"] = m.fillna(reanalysis[v])
    wind_measured = measured["wind_speed_10m_ms"]
    out["obs_wind_is_reanalysis"] = wind_measured.isna() & out["obs_wind_speed_10m_ms"].notna()
    return out
