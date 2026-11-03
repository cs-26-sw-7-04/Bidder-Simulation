# Datasets for the bidder simulation

The three raw datasets are converted to one common format and combined with **actual weather** and the **weather forecast available 1 hour before** each hour. The bidder can then be replayed as if live: at hour `t` it sees power and actual weather up to `t`, plus a forecast for `t` that was issued at `t − 1h` or earlier.

Only weather that drives generation is kept: temperature (PV), wind speed at 10 m and 100 m (turbines) and solar irradiance (PV).

## Usage

```bash
uv run main.py prepare-data --site all        # or aau / rye / mexico
uv run main.py prepare-data --site aau --fc-availability-lag-h 2   # require forecasts to be 1+2 h old
uv run main.py prepare-data --site mexico --skip-forecast          # power + actual weather only
```

```python
from bidder_data import load_site
hourly = load_site("mexico")          # everything, indexed by timestamp_utc
fine   = load_site("aau", "1min")     # power only, 1-minute (AAU and Mexico)
```

Every download is cached in `data/cache/` (git-ignored), so reruns work offline and take a couple of minutes. An interrupted download resumes where it stopped when rerun. The code lives in `bidder_data/`.

## Output files (`data/processed/`)

| Site | Hourly file | 1-minute power | Period |
|---|---|---|---|
| Rye | `rye_hourly.parquet` (412 KB, 8,280 h) | none (the source is hourly) | 2020-01-01 → 2020-12-11 |
| AAU | `aau_hourly.parquet` (286 KB, 8,338 h) | `aau_power_1min.parquet` (4.9 MB) | 2025-11-01 → 2026-10-14 |
| Mexico | `mexico_hourly.parquet` (460 KB, 10,968 h) | `mexico_power_1min.parquet` (6.7 MB) | 2022-05-01 → 2023-07-31 |

The files are stored as float32 with zstd compression.

## Common schema

All timestamps are **UTC**. Each hourly row covers `[t, t+1h)`, so values are averages over that hour.

| Column | Meaning |
|---|---|
| `timestamp_utc` | Start of the hour (or minute) |
| `site` | `aau` / `rye` / `mexico` |
| `load_kw` | Consumption |
| `pv_kw` | Solar generation |
| `wind_kw` | Wind turbine generation |
| `other_gen_kw` | Dispatchable generation (Mexico: gas engine + fuel cell) |
| `battery_kw` | Battery, + = discharging |
| `grid_kw` | Grid exchange, + = import, − = export |
| `gen_available` | Share of the period generation is allowed (0–1 hourly, true/false per minute) |
| `coverage` | Share of the period with raw measurements (0 = gap) |
| `obs_temp_c`, `obs_wind_speed_10m_ms`, `obs_wind_speed_100m_ms`, `obs_ghi_wm2` | Actual weather |
| `obs_wind_is_reanalysis` | True where measured wind was missing and ERA5 was used |
| `fc_temp_c`, `fc_wind_speed_10m_ms`, `fc_wind_speed_100m_ms`, `fc_ghi_wm2` | Forecast weather for this hour |
| `fc_issue_utc`, `fc_lead_h`, `fc_model` | When the forecast run was issued, how many hours ahead, and which model |

Every row satisfies `load = grid + pv + wind + other_gen + battery`, counting missing values as 0. Columns that don't apply to a site are empty (for example `pv_kw` at AAU).

**Forecast rule:** each hour gets the newest model run issued at least 1 hour before it (plus the optional lag). If that run is missing, the next older run is used, and `fc_lead_h` shows the longer lead. A validation step refuses to write a file if any forecast was issued less than 1 hour before its target hour.

## Per dataset

### AAU: AAU Energy, Aalborg (DK)
- **Raw data:** smart meter at ~15 s. `p14` (import, W) → `load_kw`, `p23` (export, W) → `wind_kw`, which is the turbine's generation.
- **Turbine schedule:** generation is only allowed **17:35–07:30 local time** (Europe/Copenhagen), recorded in `gen_available`. 2,263 minutes show output outside this window; they are kept as measured.
- **Actual weather:**
  - DMI climateData (no API key): temperature and wind from station 06030 (Aalborg airport), irradiance for Aalborg municipality.
  - ERA5 for 100 m wind.
- **Forecast:** ECMWF IFS from the Open-Meteo Single Runs archive (runs at 00/06/12/18Z), so leads are 1–6 h.
  - DMI deletes its own forecasts after 24–48 h, so they can't be used for past data.
  - 6 hours (2026-06-23 01–06 UTC) have no forecast because that run is missing from the archive.
- **Accuracy:** forecast vs actual correlates 0.91 for wind and 0.99 for temperature.

### Rye: Rye microgrid, Trondheim (NO)
- **Raw data:** hourly, kW. `Consumption`, `Solar` and `Wind`. Grid exchange is derived.
- **Actual weather:**
  - Measured 10 m wind from `met_data.h5` until 2020-11-01.
  - Everything else from ERA5, including wind after that date (flagged in `obs_wind_is_reanalysis`).
- **Forecast:** MEPS runs included in `met_data.h5` (00/06/12/18Z), so leads are 1–6 h. No 100 m wind.
- **Accuracy:** forecast vs actual correlates 0.985 for temperature and 0.93 for irradiance.

### Mexico: Mesa del Sol microgrid, Albuquerque, New Mexico (US)
- **Raw data:** 10 s, kW, fixed UTC−7.
  - `PVPCS` → `pv_kw`, `Battery` → `battery_kw`, `GE` (gas engine) + `FC` (fuel cell) → `other_gen_kw`, `Island_mode_MCCB` → `grid_kw`.
  - Load is not measured, so it is calculated from the energy balance (median ~21 kW).
  - The dataset README calls GE "total consumption", which is wrong: it's a generator.
- **Data cleaning:**
  - `-999999` is treated as missing.
  - Padding rows with impossible dates (e.g. 2023/02/30) are dropped.
  - The PV was offline on 71 of 458 days, so filter those out when evaluating PV predictions.
- **Actual weather:** temperature and wind from NOAA ASOS station ABQ (Albuquerque airport, via Iowa Environmental Mesonet). Irradiance and 100 m wind from ERA5.
- **Forecast:** NOAA HRRR, which runs every hour. The run issued 1 h before is used, so the lead is exactly 1 h.
  - Only temperature and irradiance are fetched, since there is no turbine.
  - HRRR irradiance is a snapshot, so it is converted to an hourly average using a clear-sky model.
- **Accuracy:** forecast vs actual correlates 0.99 for temperature and 0.98 for irradiance. Forecast irradiance vs PV output is 0.90 on days the PV was running.

## Storage

- **Outputs:** about 13 MB in total.
- **Cache:** HRRR point values take 43 MB. The ~25 GB HRRR download was reduced to the single grid point on the fly and never stored. Other caches: about 23 MB of API responses and 66 MB of parsed raw power, the latter only to speed up reruns.
- **Raw data:** the original datasets (608 MB, of which the Mexico CSVs are 447 MB) are not needed once the outputs exist.
