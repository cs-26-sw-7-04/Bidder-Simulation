# Weather download status (updated every minute while running)

Last update: 2026-11-03 19:48

| Dataset | Forecast runs cached | Process |
|---|---|---|
| AAU (ECMWF, Open-Meteo) | 1392 of ~1,400 (99%) | stopped (finished or interrupted) |
| Mexico (NOAA HRRR) | 10968 of 10,968 (100%) | running |

Finished outputs: aau_hourly.csv aau_hourly.parquet aau_power_1min.csv aau_power_1min.parquet mexico_hourly.csv mexico_hourly.parquet mexico_power_1min.csv mexico_power_1min.parquet rye_hourly.csv rye_hourly.parquet 

## Resuming after losing the connection
Everything downloaded is cached in data/cache/, so rerunning simply continues where it stopped:

    uv run main.py prepare-data --site aau
    uv run main.py prepare-data --site mexico

If a run says "stopped" but data/processed/<site>_hourly.parquet was not updated after it, it was interrupted. Rerun it.
