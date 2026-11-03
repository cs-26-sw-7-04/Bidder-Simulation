from __future__ import annotations
from dataclasses import dataclass
from datetime import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATASETS = ROOT / "datasets"
CACHE = ROOT / "data" / "cache"
PROCESSED = ROOT / "data" / "processed"


@dataclass(frozen=True)
class Site:
    key: str
    name: str
    lat: float
    lon: float
    local_tz: str
    fc_model: str
    # Local wall-clock window in which generation is allowed. It may wrap past midnight. None = always allowed.
    gen_window: tuple[time, time] | None = None
    # Whether the raw data is fine enough to also produce a 1-minute power file
    has_fine_power: bool = False


# Coordinates are approximate site locations (confirm if the exact spot matters)
SITES = {
    "aau": Site(
        key="aau",
        name="AAU Energy, Aalborg University (DK)",
        lat=57.014, lon=9.988,
        local_tz="Europe/Copenhagen",
        fc_model="ecmwf_ifs",
        gen_window=(time(17, 35), time(7, 30)),  # The turbine is only allowed to run from 17:35 to 07:30
        has_fine_power=True,
    ),
    "rye": Site(
        key="rye",
        name="Rye microgrid, Trondheim (NO)",
        lat=63.41, lon=10.11,  # Same point as the met_data.h5 group name
        local_tz="Europe/Oslo",
        fc_model="meps",
    ),
    "mexico": Site(
        key="mexico",
        name="Mesa del Sol microgrid, Albuquerque, New Mexico (US)",
        lat=35.00, lon=-106.66,
        local_tz="Etc/GMT+7",  # The raw data is in fixed MST (UTC-7) with no DST shifts
        fc_model="hrrr",
        has_fine_power=True,
    ),
}

# Weather stations used for actual (observed) weather
DMI_STATION = "06030"       # Aalborg airport. It reports temp, wind and pressure, but no radiation or cloud
DMI_MUNICIPALITY = "0851"   # Aalborg municipality. Radiation is only available per municipality / grid
ASOS_STATION = "ABQ"        # Albuquerque Sunport, about 5 km from Mesa del Sol
