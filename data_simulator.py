"""Replays a site's 1-minute power data and runs the bidder against it as if live."""
import time
from datetime import datetime, timedelta
from uuid import UUID

from bidder.api import AuctionStatus, ResultReport
from bidder.auction import AuctionHouse
from bidder.config import Hardware, Strategy, Tariff
from bidder.forecasting import SiteForecaster
from bidder.ledger import Ledger
from bidder.pricing import PricedBid, make_bids
from bidder.timeseries import CsvTimeSeries, HourlySeries


def data_simulator_start(dataset: str, house: AuctionHouse, simulation_speed: float,
                         simulation_start_point: datetime | None, hw: Hardware, tariff: Tariff, strategy: Strategy,
                         tick_seconds: float = 60, warmup_hours: float = 168, max_steps: int | None = None,
                         horizon_hours: float = 12) -> None:
    print("Running data simulation...")

    # 1 min file for current generation
    series = CsvTimeSeries(f"data/processed/{dataset}_power_1min.csv")
    # Hourly file used for weather predictions
    hourly = HourlySeries(f"data/processed/{dataset}_hourly.csv")
    forecaster = SiteForecaster()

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
    seen_auctions = set()
    my_bids: dict[UUID, tuple[datetime, list[PricedBid]]] = {}  # Closing time and bids placed, per auction
    seen_assignments = set()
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

        # Take on what was won first, so new bids are priced against the updated schedule
        award_new_assignments(house, internal_time, my_bids, seen_assignments, ledger, tariff)

        # Bid on auctions that haven't been bid on previously
        for auction in house.list_auctions(internal_time):
            if auction.auction_id in seen_auctions or auction.status != AuctionStatus.OPEN or current is None:
                continue
            seen_auctions.add(auction.auction_id)
            timeline = forecaster.surplus_timeline(internal_time, current, hourly.ahead(internal_time, horizon_hours))
            if not timeline:
                print("Reached the end of the hourly data")
                max_steps = step  # Stop once this step is done
                break
            print(f"\n[{internal_time}] Auction {auction.auction_id}: {len(auction.tasks)} tasks, closes {auction.closes_at}, "
                  f"surplus now {timeline[0].surplus_kw:.2f} kW, forecast {' '.join(f'{s.surplus_kw:.1f}' for s in timeline[1:7])} kW, "
                  f"busy until {ledger.busy_until}")
            for task in auction.tasks:
                print(f"  task {task.task_id}: {hw.runtime(task.resources.flops)} runtime, deadline {task.deadline}")

            # Nothing can start before the auction clears
            bids = make_bids(auction.tasks, max(internal_time, auction.closes_at), ledger.busy_until, timeline, hw,
                             tariff, strategy)
            print(f"  Placing {len(bids)} bids")
            for bid in bids:
                print(f"    {bid.to_dict()}")
                house.place_bid(auction.auction_id, bid.to_request(), internal_time)
            my_bids[auction.auction_id] = (auction.closes_at, bids)

        internal_time += tick
        for job in ledger.finish_jobs(internal_time):
            for task_id in job.task_ids:
                house.report_result(task_id, ResultReport(), internal_time)
        if simulation_speed > 0:
            time.sleep(tick_seconds / simulation_speed)

    print(f"\nDone at {internal_time}: revenue {ledger.revenue:.4f}, energy cost {ledger.energy_cost:.4f} "
          f"over {ledger.finished} finished jobs ({len(ledger.jobs)} still running)")
    series.close()
    hourly.close()


def award_new_assignments(house: AuctionHouse, now: datetime, my_bids: dict[UUID, tuple[datetime, list[PricedBid]]],
                          seen: set[UUID], ledger: Ledger, tariff: Tariff) -> None:
    """Find which of our bids each newly won auction accepted, and put its tasks on the schedule.

    Bids on auctions closed for a day without an award are forgotten: those auctions were lost.
    """
    won: dict[UUID, list] = {}
    for assignment in house.my_assignments(now):
        if assignment.award.task_id not in seen:
            seen.add(assignment.award.task_id)
            won.setdefault(assignment.auction_id, []).append(assignment)
    for auction_id, assignments in won.items():
        task_ids = {a.award.task_id for a in assignments}
        payment = sum(a.award.payment for a in assignments)
        _, bids = my_bids.pop(auction_id, (None, []))
        bid = next((b for b in bids if set(b.task_ids) == task_ids), None)
        print(f"  [{now}] Won {len(task_ids)} tasks in auction {auction_id}, paid {payment} units "
              f"({tariff.to_currency(payment):.4f})")
        if bid is None:
            print("    No bid of ours matches the tasks won, so they are not scheduled")
            continue
        ledger.award(bid, payment)
    for auction_id in [a for a, (closes_at, _) in my_bids.items() if closes_at + timedelta(days=1) < now]:
        del my_bids[auction_id]


def get_current_data(internal_time: datetime, dataset: str, series: CsvTimeSeries) -> dict | None:
    # Data is found in data/processed/{dataset}_power_1min.csv, sorted by timestamp_utc
    # The series keeps a cursor into the file and reads forward from the last position
    return series.row_after_closest(internal_time)
