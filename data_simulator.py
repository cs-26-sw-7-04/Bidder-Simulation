"""Replays a site's 1-minute power data and runs the bidder against it as if live."""
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone
from uuid import UUID

from bidder.api import MAX_BUNDLES, AuctionStatus, BidRequest, ResultReport, TaskOffer
from bidder.auction import AuctionHouse, HttpAuctionHouse
from bidder.config import CostModel, Hardware, Strategy
from bidder.eventlog import emit
from bidder.forecasting import SiteForecaster, Slot
from bidder.ledger import Ledger
from bidder.pricing import PricedBid, combine_singles, make_bids, reschedule, select_bundles
from bidder.timeseries import CsvTimeSeries, HourlySeries


@dataclass(frozen=True)
class PlacedBid:
    """A bid placed on an auction, with what it was priced against, so an award of tasks never priced together can be
    priced again later on the same terms (see `combine_singles`)."""
    closes_at: datetime
    bids: list[PricedBid]
    offers: dict[UUID, TaskOffer]
    start: datetime
    timeline: list[Slot]


def data_simulator_start(dataset: str, house: AuctionHouse, simulation_speed: float,
                         simulation_start_point: datetime | None, hw: Hardware, costs: CostModel, strategy: Strategy,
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

    # Setting the speed of the wall-clock simulation
    live = isinstance(house, HttpAuctionHouse)
    if live:
        if simulation_speed != 1:
            print(f"--speed {simulation_speed} ignored: the real house runs on wall-clock time")
        house.offset = datetime.now(timezone.utc) - internal_time
        print(f"Real house: simulation time runs {house.offset} behind the house's clock")

    # Learn from every hour before the start
    hourly.advance(internal_time, forecaster.observe)
    print(f"Starting at {internal_time}. Learned: pv {forecaster.k_pv} kW per W/m2, wind {forecaster.k_wind} kW per (m/s)^3 "
          f"(cap {forecaster.wind_cap_kw:.1f} kW), load profile for {len(forecaster.load_profile)} hours of day")

    ledger = Ledger(hw, costs, busy_until=internal_time)
    seen_auctions = set()
    my_bids: dict[UUID, PlacedBid] = {}  # Bids placed, per auction
    seen_assignments: set[UUID] = set()  # Auctions whose award has been taken on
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
        award_new_assignments(house, internal_time, my_bids, seen_assignments, ledger, costs, hw, strategy)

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
            now = max(internal_time, auction.closes_at)
            bids = make_bids(auction.tasks, now, ledger.busy_until, timeline, hw, costs, strategy)
            if len(bids) > MAX_BUNDLES:
                print(f"  {len(bids)} bundles exceeds the house limit of {MAX_BUNDLES}, keeping the singles and the cheapest combinations")
                # Select the cheapest bundles per task, keeping the singles first so any task can still be won
                bids = select_bundles(bids, MAX_BUNDLES)
            print(f"  Placing {len(bids)} bundles")
            for bid in bids:
                print(f"    {bid.to_dict()}")
            if not bids:
                continue
            if house.place_bid(auction.auction_id, BidRequest([b.to_request() for b in bids]), internal_time):
                my_bids[auction.auction_id] = PlacedBid(auction.closes_at, bids, {t.task_id: t for t in auction.tasks},
                                                        max(now, ledger.busy_until), timeline)
                emit("bid", auction_id=auction.auction_id, sim_time=internal_time, bundles=[
                    {"tasks": b.task_ids, "ask": b.price, "true_cost": b.true_cost_units(costs)} for b in bids])
            else:
                print("  The house did not accept the bid")

        internal_time += tick
        for job in ledger.finish_jobs(internal_time):
            # RESULT-REPORT (toggle): the real Kubernetes Job of a won task reports its own result, so reporting it
            # here as well makes the second request fail with 403. Uncomment only with AH_DEPLOYER__NAME=log,
            # where no Job runs and nothing else would move the task out of `executing`.
            # for task_id in job.task_ids:
            #     house.report_result(task_id, ResultReport(), internal_time)
            emit("finish", tasks=job.task_ids, payment=job.payment, sim_start=job.start, sim_finish=job.finish,
                 expected_cost=job.expected_cost, realised_cost=ledger.realised_cost(job),
                 energy_kwh=job.energy_kwh, grid_kwh=job.grid_kwh)
        if live:
            delay = (internal_time + house.offset - datetime.now(UTC)).total_seconds()
            time.sleep(max(0.0, delay))
        elif simulation_speed > 0:
            time.sleep(tick_seconds / simulation_speed)

    print(f"\nDone at {internal_time}: revenue {ledger.revenue} units, cost {ledger.cost:.1f} units "
          f"over {ledger.finished} finished jobs ({len(ledger.jobs)} still running)")
    series.close()
    hourly.close()


def award_new_assignments(house: AuctionHouse, now: datetime, my_bids: dict[UUID, PlacedBid], seen: set[UUID],
                          ledger: Ledger, costs: CostModel, hw: Hardware, strategy: Strategy) -> None:
    """Match each newly won auction to the bundle we bid, and put its tasks on the schedule.

    The house returns one assignment per auction, with the total payment for all its tasks. Bids on auctions closed
    for a day without an award are forgotten: those auctions were lost.

    The machine runs one job at a time. Every open auction is priced against the same free time, so a job won
    alongside others is queued behind them (see `reschedule`): new wins are taken on earliest deadline first, each
    starting when the work already committed is done, and never before now (a win is only known once it is seen).
    The award event keeps the cost as bid (`true_cost`) and adds the cost as scheduled (`scheduled_cost`), so the
    analysis can tell the cost of queueing from forecast error.
    """
    new = [a for a in house.my_assignments(now) if a.auction_id not in seen]

    def earliest_deadline(assignment) -> datetime:
        placed = my_bids.get(assignment.auction_id)
        offers = placed.offers if placed else {}
        return min((offers[t].deadline for t in assignment.award.task_ids if t in offers), default=datetime.max.replace(tzinfo=UTC))

    for assignment in sorted(new, key=earliest_deadline):
        seen.add(assignment.auction_id)
        task_ids = set(assignment.award.task_ids)
        payment = assignment.award.payment
        placed = my_bids.pop(assignment.auction_id, None)
        bids = placed.bids if placed else []
        # Find the bid that matches the tasks won, or price the set again if we never priced those tasks together
        bid = next((b for b in bids if set(b.task_ids) == task_ids), None)
        combined, late = bid is None, False
        if bid is None and placed is not None:
            bid, late = combine_singles(bids, task_ids, placed.offers, placed.start, placed.timeline, hw,
                                        strategy.forecast_uncertainty)
            if late:
                print("    Running these tasks back to back misses a deadline")
        print(f"  [{now}] Won {len(task_ids)} tasks in auction {assignment.auction_id}, paid {payment} units")
        if bid is None:
            print("    No bid of ours matches the tasks won, so they are not scheduled")
            continue
        start = max(bid.estimate.start, ledger.busy_until, now)
        scheduled, queued_late = reschedule(bid, start, placed.offers if placed else None,
                                            placed.timeline if placed else None, hw, strategy.forecast_uncertainty)
        if scheduled is not bid:
            print(f"    Queued {start - bid.estimate.start} behind the jobs already won"
                  + (", which misses a deadline" if queued_late else ""))
        ledger.award(scheduled, payment)
        emit("award", auction_id=assignment.auction_id, tasks=bid.task_ids, payment=payment, ask=bid.price,
             true_cost=bid.true_cost_units(costs), scheduled_cost=scheduled.true_cost_units(costs),
             delay_s=(scheduled.estimate.start - bid.estimate.start).total_seconds(),
             sim_start=scheduled.estimate.start, sim_finish=scheduled.estimate.finish,
             combined=combined, deadline_miss=late or queued_late)
    for auction_id in [a for a, placed in my_bids.items() if placed.closes_at + timedelta(days=1) < now]:
        del my_bids[auction_id]


def get_current_data(internal_time: datetime, dataset: str, series: CsvTimeSeries) -> dict | None:
    # Data is found in data/processed/{dataset}_power_1min.csv, sorted by timestamp_utc
    # The series keeps a cursor into the file and reads forward from the last position
    return series.row_after_closest(internal_time)
