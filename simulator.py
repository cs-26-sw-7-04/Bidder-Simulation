"""Bidder simulator: poll the house, ask the energy cost of every bundle, report results.

The two bidder kinds differ only in where the energy state comes from:
`ConstantState` (fixed numbers) or `DatasetState` (replayed from a dataset).
"""
import itertools
import math
import os
import time
from dataclasses import dataclass
from typing import Protocol

import httpx

MAX_BUNDLE_TASKS = 6    # 2**6 - 1 = 63 bundles, under the house's 64-bundle limit
WATTS_PER_CORE = 15.0   # assumed draw of one fully used core
EST_HOURS = 0.1         # assumed run time of a task
POLL_SECONDS = 1.0

# Dataset column names. Change these to match the processed files.
DATA_COLUMNS = {"generation": "power_generation", "consumption": "power_consumption"}


# --- energy state ------------------------------------------------------------

@dataclass(frozen=True)
class State:
    """Power in W. Surplus power during a task is turned into energy by EST_HOURS."""
    generation_w: float
    consumption_w: float
    compute: int
    grid_price: float  # price per Wh bought from the grid

    @property
    def surplus_w(self) -> float:
        return self.generation_w - self.consumption_w


class StateSource(Protocol):
    def current(self) -> State: ...


class ConstantState:
    """Always returns the same state."""
    def __init__(self, state: State):
        self._state = state

    def current(self) -> State:
        return self._state


class DatasetState:
    """Replays a dataset as if it were live. Simulated time starts at `start` and
    runs `speed` times faster than the wall clock, wrapping around at the end."""

    def __init__(self, path: str, start: str | None, speed: float, compute: int, grid_price: float):
        import pandas as pd  # only the data bidder needs pandas

        df = pd.read_parquet(path)
        if "timestamp_utc" in df and "load_kw" in df:
            generation_columns = [
                column for column in ("pv_kw", "wind_kw", "other_gen_kw", "battery_kw")
                if column in df
            ]
            if not generation_columns:
                raise ValueError(f"Dataset {path!r} has no generation columns")
            df["timestamp"] = pd.to_datetime(df.pop("timestamp_utc"), utc=True)
            df["power_generation"] = df[generation_columns].fillna(0).sum(axis=1) * 1000
            df["power_consumption"] = df["load_kw"] * 1000
        elif "timestamp" in df and {"power_generation", "power_consumption"} <= set(df.columns):
            df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True)
        else:
            raise ValueError(
                f"Dataset {path!r} must contain either timestamp_utc/load_kw with generation columns "
                "or timestamp/power_generation/power_consumption"
            )
        self.df = df.sort_values("timestamp").set_index("timestamp")
        self.df.index = self.df.index.as_unit("ns")
        self.start = pd.Timestamp(start, tz="UTC") if start else self.df.index[0]
        self.pd = pd
        self.speed, self.compute, self.grid_price = speed, compute, grid_price
        self._t0 = time.monotonic()

    def current(self) -> State:
        first, span = self.df.index[0], self.df.index[-1] - self.df.index[0]
        elapsed = self.pd.Timedelta(seconds=(time.monotonic() - self._t0) * self.speed)
        now = first + ((self.start - first + elapsed) % span)
        # Last row at or before simulated time: no look-ahead.
        row = self.df.iloc[max(self.df.index.searchsorted(now, side="right") - 1, 0)]
        return State(
            generation_w=float(row[DATA_COLUMNS["generation"]]),
            consumption_w=float(row[DATA_COLUMNS["consumption"]]),
            compute=self.compute,
            grid_price=self.grid_price,
        )


# --- pricing -----------------------------------------------------------------

def task_energy_wh(task: dict) -> float:
    return task["resources"]["cpu_millis"] / 1000 * WATTS_PER_CORE * EST_HOURS


def bundle_cost(tasks: list[dict], state: State, margin: float) -> int:
    """Energy not covered by surplus power is bought from the grid. The surplus is
    shared by the whole bundle, so the cost is not the sum of the task costs."""
    energy = sum(task_energy_wh(t) for t in tasks) / max(state.compute, 1)
    free = max(0.0, state.surplus_w) * EST_HOURS
    return math.ceil(state.grid_price * max(0.0, energy - free) * (1 + margin))


def make_bundles(tasks: list[dict], state: State, margin: float) -> list[dict]:
    tasks = tasks[:MAX_BUNDLE_TASKS]
    return [
        {"tasks": [t["task_id"] for t in combo], "price": bundle_cost(list(combo), state, margin)}
        for n in range(1, len(tasks) + 1)
        for combo in itertools.combinations(tasks, n)
    ]


# --- house API ---------------------------------------------------------------

def make_client(url: str, api_key: str | None) -> httpx.Client:
    header = os.environ.get("AH_AUTH_HEADER", "X-API-Key")  # "Authorization" switches to Bearer
    value = f"Bearer {api_key}" if header.lower() == "authorization" else api_key
    return httpx.Client(base_url=url, headers={header: value} if api_key else {}, timeout=10)


def _get(client: httpx.Client, path: str) -> list[dict]:
    response = client.get(path)
    response.raise_for_status()
    return response.json()


def submit_bid(client: httpx.Client, auction_id: str, bundles: list[dict]) -> bool:
    """PUT replaces the whole bid. False if the auction no longer accepts bids."""
    response = client.put(f"/auctions/{auction_id}/bid", json={"bundles": bundles})
    if response.status_code == 409:
        return False
    response.raise_for_status()
    return True


# --- the loop ----------------------------------------------------------------

def run(
    source: StateSource,
    url: str,
    api_key: str | None,
    margin: float,
    report_results: bool = False,
) -> None:
    bid_on: set[str] = set()
    announced: set[str] = set()
    reported: set[str] = set()
    print(f"Bidder up, house at {url}", flush=True)
    with make_client(url, api_key) as client:
        while True:
            try:
                state = source.current()
                for auction in _get(client, "/auctions"):
                    if auction["status"] != "open" or auction["auction_id"] in bid_on:
                        continue
                    bundles = make_bundles(auction["tasks"], state, margin)
                    if submit_bid(client, auction["auction_id"], bundles):
                        print(f"Bid on {auction['auction_id']}: {len(bundles)} bundles, "
                              f"surplus {state.surplus_w:.0f} W", flush=True)
                    bid_on.add(auction["auction_id"])

                for assignment in _get(client, "/assignments"):
                    for task_id in assignment["task_ids"]:
                        if task_id not in announced:
                            print(f"Won {task_id}, paid {assignment['award']['payment']}", flush=True)
                            announced.add(task_id)
                        if report_results and task_id not in reported:
                            # Demo shortcut: report at once. Needs verification "none" on the task.
                            response = client.post(
                                f"/assignments/{task_id}/result",
                                json={"result_hash": None},
                            )
                            if response.status_code == 403:
                                # Assignments remain visible after a task is settled or failed.
                                print(f"Task {task_id} is no longer executable", flush=True)
                            else:
                                response.raise_for_status()
                            reported.add(task_id)
            except httpx.HTTPError as error:
                print(f"Request failed: {error}", flush=True)
            time.sleep(POLL_SECONDS)
