"""Replays a site's 1-minute power data and runs the bidder against it as if live."""
import time
from datetime import datetime, timedelta

from bidder.auction import MockAuctionHouse, get_current_bundle, submit_bids, wait_for_auction_results
from bidder.config import Hardware, Strategy, Tariff
from bidder.forecasting import SiteForecaster
from bidder.ledger import Ledger
from bidder.pricing import Task, make_bids
from bidder.timeseries import CsvTimeSeries, HourlySeries


def data_simulator_start(dataset: str, auction_ip: str, simulation_speed: float, simulation_start_point: datetime | None,
                         hw: Hardware, tariff: Tariff, strategy: Strategy, tick_seconds: float = 60,
                         warmup_hours: float = 168, max_steps: int | None = None, bundle_interval_min: float = 15,
                         seed: int = 0, horizon_hours: float = 12) -> None:
    print("Running data simulation...")

    # 1 min file for current generation
    series = CsvTimeSeries(f"data/processed/{dataset}_power_1min.csv")
    # Hourly file used for weather predictions
    hourly = HourlySeries(f"data/processed/{dataset}_hourly.csv")
    forecaster = SiteForecaster()
    auction_house = MockAuctionHouse(seed, timedelta(minutes=bundle_interval_min), hw, tariff)

    if simulation_start_point:
        internal_time = simulation_start_point
    else:
        # Start after a warm-up period, so the forecaster has history to learn from
        internal_time = series.first_timestamp() + timedelta(hours=warmup_hours)
    # Learn from every hour before the start
    hourly.advance(internal_time, forecaster.observe)
    print(f"Starting at {internal_time}. Learned: pv {forecaster.k_pv} kW per W/m2, wind {forecaster.k_wind} kW per (m/s)^3 "
          f"(cap {forecaster.wind_cap_kw:.1f} kW), load profile for {len(forecaster.load_profile)} hours of day")

    ledger = Ledger(hw, tariff, busy_until=internal_time)
    set_of_prev_auctions = set()
    tick = timedelta(seconds=tick_seconds)
    current = None
    step = 0
    while max_steps is None or step < max_steps:
        step += 1
        data_object = get_current_data(internal_time, dataset, series)
        if data_object is None:
            print("Reached the end of the dataset")
            break
        if data_object.get("grid_kw") is not None:
            current = data_object  # Keep the last row with measurements across data gaps

        hourly.advance(internal_time, forecaster.observe)
        ledger.account(internal_time, internal_time + tick, current)

        # Get auctions that havent been bid on previsouly
        current_bundle = get_current_bundle(auction_ip, auction_house, internal_time)
        returned_auction_id = current_bundle["auction_bundle_id"]
        if returned_auction_id not in set_of_prev_auctions and current is not None:
            set_of_prev_auctions.add(returned_auction_id)
            tasks = [Task.from_dict(t) for t in current_bundle["tasks"]]
            timeline = forecaster.surplus_timeline(internal_time, current, hourly.ahead(internal_time, horizon_hours))
            if not timeline:
                print("Reached the end of the hourly data")
                break
            print(f"\n[{internal_time}] Bundle {returned_auction_id}: {len(tasks)} tasks, surplus now {timeline[0].surplus_kw:.2f} kW, "
                  f"forecast {' '.join(f'{s.surplus_kw:.1f}' for s in timeline[1:7])} kW, busy until {ledger.busy_until}")
            for task in tasks:
                print(f"  task {task.task_id}: {hw.runtime(task.flops)} runtime, max price {task.max_price:.4f}, deadline {task.deadline}")

            bids = make_bids(tasks, internal_time, ledger.busy_until, timeline, hw, tariff, strategy)
            submit_bids(auction_ip, returned_auction_id, bids)

            # Wait for auction house to respond with results of the auction
            auction_results = wait_for_auction_results(auction_ip, current_bundle, bids)

            # Process the auction results
            print(f"  Auction results: {auction_results}")
            won = next((b for b in bids if list(b.task_ids) == auction_results["won"]), None)
            if won is not None:
                ledger.award(won, auction_results["payment"])

        internal_time += tick
        ledger.finish_jobs(internal_time)
        if simulation_speed > 0:
            time.sleep(tick_seconds / simulation_speed)

    print(f"\nDone at {internal_time}: revenue {ledger.revenue:.4f}, energy cost {ledger.energy_cost:.4f} "
          f"over {ledger.finished} finished jobs ({len(ledger.jobs)} still running)")
    series.close()
    hourly.close()


def get_current_data(internal_time: datetime, dataset: str, series: CsvTimeSeries) -> dict | None:
    # Data is found in data/processed/{dataset}_power_1min.csv, sorted by timestamp_utc
    # The series keeps a cursor into the file and reads forward from the last position
    return series.row_after_closest(internal_time)
