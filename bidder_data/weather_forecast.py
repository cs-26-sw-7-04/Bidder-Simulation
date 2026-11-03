from __future__ import annotations
import json
import math
from concurrent.futures import ThreadPoolExecutor

import h5py
import numcodecs
import numpy as np
import pandas as pd
import pygrib

from . import http
from .sites import CACHE, DATASETS, Site
from .weather_actual import OPEN_METEO_VARS, WEATHER_VARS, open_meteo_frame

FC_COLUMNS = [f"fc_{v}" for v in WEATHER_VARS] + ["fc_issue_utc", "fc_lead_h", "fc_model"]


def select_latest_run(runs: pd.DataFrame, index: pd.DatetimeIndex, min_lead_h: float = 1, lag_h: float = 0) -> pd.DataFrame:
    """Pick the forecast for each target hour from the newest run issued at least `min_lead_h + lag_h` hours before it.

    `runs` is a long table with one row per (issue_utc, valid_utc) holding WEATHER_VARS. If the newest run
    is missing, the next older run that covers the hour is used, and `fc_lead_h` shows the longer lead.
    """
    lead = (runs["valid_utc"] - runs["issue_utc"]) / pd.Timedelta(hours=1)
    ok = runs[lead >= min_lead_h + lag_h].sort_values(["valid_utc", "issue_utc"])
    # Take whole rows (not per-column last non-null) so every value comes from the run named in fc_issue_utc
    best = ok.drop_duplicates("valid_utc", keep="last").set_index("valid_utc").reindex(index)
    out = best[WEATHER_VARS].add_prefix("fc_")
    out["fc_issue_utc"] = best["issue_utc"]
    out["fc_lead_h"] = (out.index - out["fc_issue_utc"]) / pd.Timedelta(hours=1)
    return out


# --- Rye: MEPS forecasts shipped in met_data.h5 (runs at 00/06/12/18Z, 61 h ahead) -------------------------

MEPS_VARS = {
    "air_temperature_2m": "temp_c",
    "wind_speed_10m": "wind_speed_10m_ms",
    "integral_of_surface_downwelling_shortwave_flux_in_air_wrt_time": "ghi_wm2",
}


def rye_runs() -> pd.DataFrame:
    """Every MEPS run as a long table. Each frame is a pandas 'fixed' layout: axis1 = valid time (ns), block0_values = grid points."""
    per_run: dict[pd.Timestamp, dict[str, pd.Series]] = {}
    with h5py.File(DATASETS / "Norway Rye" / "met_data.h5", "r") as f:
        root = f["lat63_41_lon10_11"]
        for theirs, ours in MEPS_VARS.items():
            for run_name, g in root[theirs]["forecast"].items():
                valid = pd.DatetimeIndex(pd.to_datetime(g["axis1"][:], utc=True))
                # (lead, neighbouring grid points)
                s = pd.Series(g["block0_values"][:].mean(axis=1), index=valid)
                if ours == "temp_c":
                    s = s - 273.15
                elif ours == "ghi_wm2":
                    # Irradiance is accumulated J/m2 since the run started, so the mean over [t, t+1h) = (acc[t+1] - acc[t]) / 3600
                    s = (s.shift(-1) - s).clip(lower=0) / 3600
                issue = pd.Timestamp(run_name.replace("Z", ""), tz="UTC")
                per_run.setdefault(issue, {})[ours] = s
    frames = []
    for issue, cols in per_run.items():
        df = pd.DataFrame(cols)
        df.index.name = "valid_utc"
        frames.append(df.reset_index().assign(issue_utc=issue))
    runs = pd.concat(frames, ignore_index=True)
    runs["wind_speed_100m_ms"] = np.nan  # Not in the MEPS extract
    return runs


# --- AAU: ECMWF IFS runs from the Open-Meteo Single Runs archive (00/06/12/18Z) ------------------------------

SINGLE_RUNS_URL = "https://single-runs-api.open-meteo.com/v1/forecast"


def _ecmwf_run(site: Site, issue: pd.Timestamp) -> pd.DataFrame | None:
    d = http.get_json(SINGLE_RUNS_URL, {
        "latitude": site.lat, "longitude": site.lon, "models": "ecmwf_ifs",
        # 14 hours covers leads up to 12 h (a 6 h lag), plus the following hour that shifted irradiance needs
        "run": issue.strftime("%Y-%m-%dT%H:%M"), "forecast_hours": 14,
        "hourly": ",".join(OPEN_METEO_VARS), "wind_speed_unit": "ms", "timezone": "GMT",
    })
    if d is None or d.get("error"):
        return None
    df = open_meteo_frame(d["hourly"])
    df.index.name = "valid_utc"
    return df.reset_index().assign(issue_utc=issue)


def ecmwf_runs(site: Site, index: pd.DatetimeIndex, max_lead_h: int = 6) -> pd.DataFrame:
    issues = pd.date_range((index[0] - pd.Timedelta(hours=max_lead_h)).floor("6h"), index[-1], freq="6h")
    with ThreadPoolExecutor(3) as pool:  # Cold runs take ~15 s server-side, and more parallel requests trigger 429s
        frames = [f for f in pool.map(lambda t: _ecmwf_run(site, t), issues) if f is not None]
    missing = len(issues) - len(frames)
    if missing:
        print(f"  ecmwf: {missing}/{len(issues)} runs not available in the archive")
    return pd.concat(frames, ignore_index=True)


# --- Mexico: NOAA HRRR, run t-1h, forecast hour 1 (later with an availability lag) --------------------------------------------------------------
# Mexico's only weather-driven generator is PV, so only irradiance and temperature are fetched.
# Temperature comes from the hrrrzarr archive (one 150x150 chunk). The archive has no radiation chunks,
# so DSWRF is fetched as a single GRIB message from NOAA's bucket with an HTTP range request.

HRRR_ZARR = "https://hrrrzarr.s3.amazonaws.com/sfc/{d}/{d}_{h}z_fcst.zarr/{var}"
HRRR_GRIB = "https://noaa-hrrr-bdp-pds.s3.amazonaws.com/hrrr.{d}/conus/hrrr.t{h}z.wrfsfcf{f:02d}.grib2"
HRRR_ZARR_VARS = {  # name -> (zarr path, dtype)
    "TMP": ("2m_above_ground/TMP/2m_above_ground/TMP", "<f2"),
}
# HRRR Lambert conformal grid: 1799 x 1059 cells at 3 km
_R, _LAT1, _LON0 = 6371229.0, math.radians(38.5), math.radians(-97.5)
_N = math.sin(_LAT1)
_F = math.cos(_LAT1) * math.tan(math.pi / 4 + _LAT1 / 2) ** _N / _N
_RHO0 = _R * _F / math.tan(math.pi / 4 + _LAT1 / 2) ** _N
_X0, _Y0, _DX = -2697520.14252193, -1587306.15255666, 3000.0


def hrrr_grid_index(lat: float, lon: float) -> tuple[int, int]:
    rho = _R * _F / math.tan(math.pi / 4 + math.radians(lat) / 2) ** _N
    theta = _N * (math.radians(lon) - _LON0)
    x, y = rho * math.sin(theta), _RHO0 - rho * math.cos(theta)
    return round((y - _Y0) / _DX), round((x - _X0) / _DX)


def hrrr_cell_latlon(iy: int, ix: int) -> tuple[float, float]:
    x, y = _X0 + ix * _DX, _Y0 + iy * _DX
    rho = math.copysign(math.hypot(x, _RHO0 - y), _N)
    theta = math.atan2(x, _RHO0 - y)
    lat = 2 * math.atan((_R * _F / rho) ** (1 / _N)) - math.pi / 2
    return math.degrees(lat), math.degrees(theta / _N + _LON0)


def _hrrr_zarr_point(issue: pd.Timestamp, fxx: int, path: str, dtype: str, iy: int, ix: int) -> float | None:
    d, h = issue.strftime("%Y%m%d"), issue.strftime("%H")
    body = http.get(HRRR_ZARR.format(d=d, h=h, var=path) + f"/0.{iy // 150}.{ix // 150}", cache=False)
    if body is None:
        return None
    chunk = np.frombuffer(numcodecs.Blosc().decode(body), dtype=dtype).reshape(-1, 150, 150)  # 18 or 48 leads
    v = float(chunk[fxx - 1, iy % 150, ix % 150])  # Index 0 = forecast hour 1
    return None if v <= -9999 else v


def _hrrr_grib_point(issue: pd.Timestamp, fxx: int, field: str, iy: int, ix: int) -> float | None:
    url = HRRR_GRIB.format(d=issue.strftime("%Y%m%d"), h=issue.strftime("%H"), f=fxx)
    idx = http.get(url + ".idx", cache=False)
    if idx is None:
        return None
    lines = idx.decode().splitlines()
    for i, line in enumerate(lines):
        if f":{field}:" in line:
            start = int(line.split(":")[1])
            end = int(lines[i + 1].split(":")[1]) - 1 if i + 1 < len(lines) else ""
            body = http.get(url, headers={"Range": f"bytes={start}-{end}"}, cache=False)
            return None if body is None else float(pygrib.fromstring(body).values[iy, ix])
    return None


def _hrrr_run(issue: pd.Timestamp, fxx: int, iy: int, ix: int) -> dict:
    """Point values for one run and forecast hour, cached as a small JSON file so the multi-hour download can resume."""
    path = CACHE / "hrrr" / f"{issue:%Y%m%d%H}_f{fxx:02d}_{iy}_{ix}.json"
    if path.exists():
        return json.loads(path.read_text())
    vals = {name: _hrrr_zarr_point(issue, fxx, p, dt, iy, ix) for name, (p, dt) in HRRR_ZARR_VARS.items()}
    vals["DSWRF"] = _hrrr_grib_point(issue, fxx, "DSWRF:surface", iy, ix)
    vals["issue"] = issue.isoformat()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(vals))
    return vals


def _cos_zenith(times: pd.DatetimeIndex, lat: float, lon: float) -> np.ndarray:
    """Solar zenith cosine (NOAA's simplified equations, about 0.1 degrees accurate)."""
    hour = times.hour + times.minute / 60 + times.second / 3600
    g = 2 * np.pi / 365 * (times.dayofyear - 1 + (hour - 12) / 24)
    decl = (0.006918 - 0.399912 * np.cos(g) + 0.070257 * np.sin(g) - 0.006758 * np.cos(2 * g)
            + 0.000907 * np.sin(2 * g) - 0.002697 * np.cos(3 * g) + 0.00148 * np.sin(3 * g))
    eqtime = 229.18 * (0.000075 + 0.001868 * np.cos(g) - 0.032077 * np.sin(g)
                       - 0.014615 * np.cos(2 * g) - 0.040849 * np.sin(2 * g))
    hour_angle = np.radians((hour * 60 + eqtime + 4 * lon) / 4 - 180)
    lat_r = np.radians(lat)
    return np.asarray(np.sin(lat_r) * np.sin(decl) + np.cos(lat_r) * np.cos(decl) * np.cos(hour_angle))


def _clear_sky(cosz: np.ndarray) -> np.ndarray:
    # Haurwitz clear-sky GHI model (W/m2)
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(cosz > 0, 1098 * cosz * np.exp(-0.057 / cosz), 0.0)


def _hour_mean_ghi(valid: pd.DatetimeIndex, dswrf_inst: np.ndarray, lat: float, lon: float) -> np.ndarray:
    """Turn HRRR's instantaneous DSWRF at t into the mean over [t, t+1h), like the other sources.

    The clear-sky index (DSWRF / clear-sky at t) is scaled onto the clear-sky mean over the hour (Open-Meteo
    does the same). Near sunrise the index is unstable, so it assumes clear sky there (those hours are small).
    """
    cs_now = _clear_sky(_cos_zenith(valid, lat, lon))
    steps = [valid + pd.Timedelta(minutes=m) for m in np.arange(2.5, 60, 5)]
    cs_mean = np.mean([_clear_sky(_cos_zenith(s, lat, lon)) for s in steps], axis=0)
    with np.errstate(divide="ignore", invalid="ignore"):
        k = np.where(cs_now >= 50, dswrf_inst / cs_now, 1.0)
    return np.clip(k, 0, 1.2) * cs_mean


def hrrr_runs(site: Site, index: pd.DatetimeIndex, lag_h: float = 0, workers: int = 16) -> pd.DataFrame:
    # HRRR runs every hour, so the newest usable run is always t - fxx. Only that forecast hour is fetched.
    fxx = 1 + math.ceil(lag_h)
    iy, ix = hrrr_grid_index(site.lat, site.lon)
    cell = hrrr_cell_latlon(iy, ix)
    print(f"  hrrr: grid cell y={iy} x={ix} at {cell[0]:.4f}, {cell[1]:.4f}, forecast hour {fxx}")
    issues = index - pd.Timedelta(hours=fxx)
    rows = []
    with ThreadPoolExecutor(workers) as pool:
        for i, vals in enumerate(pool.map(lambda t: _hrrr_run(t, fxx, iy, ix), issues), 1):
            rows.append(vals)
            if i % 250 == 0 or i == len(issues):
                print(f"  hrrr: {i}/{len(issues)} runs", flush=True)
    raw = pd.DataFrame(rows, dtype=float, columns=[*HRRR_ZARR_VARS, "DSWRF"])
    valid = pd.DatetimeIndex(index)
    return pd.DataFrame({
        "valid_utc": valid,
        "issue_utc": issues,
        "temp_c": raw["TMP"] - 273.15,
        "wind_speed_10m_ms": np.nan,  # No turbine at Mesa del Sol, so wind isn't downloaded
        "wind_speed_100m_ms": np.nan,
        "ghi_wm2": _hour_mean_ghi(valid, raw["DSWRF"].to_numpy(), site.lat, site.lon),
    })


SITE_RUNS = {
    "rye": lambda site, index, lag_h: rye_runs(),
    "aau": lambda site, index, lag_h: ecmwf_runs(site, index, max_lead_h=6 + math.ceil(lag_h)),
    "mexico": hrrr_runs,
}


def fetch(site: Site, index: pd.DatetimeIndex, lag_h: float = 0) -> pd.DataFrame:
    runs = SITE_RUNS[site.key](site, index, lag_h)
    out = select_latest_run(runs, index, min_lead_h=1, lag_h=lag_h)
    out["fc_model"] = site.fc_model
    return out
