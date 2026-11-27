"""Won jobs run one at a time. Run with: uv run --with pytest python -m pytest tests"""
import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import data_simulator
from bidder.api import Assignment, Award, Resources, TaskOffer
from bidder.config import CostModel, Hardware, Strategy
from bidder.forecasting import Slot
from bidder.ledger import Ledger
from bidder.pricing import make_bids, reschedule

T0 = datetime(2024, 1, 1, tzinfo=UTC)
HW = Hardware(peak_gflops=2, efficiency=0.5, max_power_w=10, idle_power_w=2)  # 1 GFLOP/s
COSTS = CostModel(operational_cost_per_min=1)
STRATEGY = Strategy(forecast_uncertainty=0.0, bid_markup=0.0, max_bundle_size=1)


def offer(seconds: float, deadline_s: float) -> TaskOffer:
    return TaskOffer(uuid4(), Resources(flops=int(seconds * 1e9)), T0 + timedelta(seconds=deadline_s))


def timeline() -> list[Slot]:
    """Free surplus for the first 10 minutes, then nothing."""
    return [Slot(T0, T0 + timedelta(minutes=10), surplus_kw=1.0, fc_gen_kw=1.0, lead_h=0),
            Slot(T0 + timedelta(minutes=10), T0 + timedelta(hours=2), surplus_kw=-1.0, fc_gen_kw=0.0, lead_h=0)]


def test_a_queued_job_is_priced_again_and_keeps_its_price():
    a = offer(400, 3600)
    [bid] = make_bids([a], T0, T0, timeline(), HW, COSTS, STRATEGY)
    moved, late = reschedule(bid, T0 + timedelta(seconds=400), {a.task_id: a}, timeline(), HW)
    assert not late and moved.price == bid.price
    assert moved.estimate.start == T0 + timedelta(seconds=400) and moved.estimate.finish == T0 + timedelta(seconds=800)
    assert bid.estimate.grid_kwh == 0 and moved.estimate.grid_kwh > 0  # pushed out of the free window
    assert moved.true_cost_units(COSTS) > bid.true_cost_units(COSTS)
    assert reschedule(bid, T0, {a.task_id: a}, timeline(), HW) == (bid, False)  # not later: unchanged


def test_a_queued_job_can_miss_its_deadline():
    a = offer(400, 500)
    [bid] = make_bids([a], T0, T0, timeline(), HW, COSTS, STRATEGY)
    _, late = reschedule(bid, T0 + timedelta(seconds=200), {a.task_id: a}, timeline(), HW)
    assert late


class FakeHouse:
    def __init__(self, assignments):
        self.assignments = assignments

    def my_assignments(self, now):
        return self.assignments


def test_jobs_won_together_run_one_after_another_earliest_deadline_first(capsys):
    late_deadline, early_deadline = offer(100, 3600), offer(100, 1000)
    placed = {}
    for task in (late_deadline, early_deadline):  # two open auctions, each priced against the same free time
        bids = make_bids([task], T0, T0, timeline(), HW, COSTS, STRATEGY)
        placed[uuid4()] = data_simulator.PlacedBid(T0, bids, {task.task_id: task}, T0, timeline())
    house = FakeHouse([Assignment(auction, Award("me", [p.bids[0].task_ids[0]], p.bids[0].price), [p.bids[0].task_ids[0]])
                       for auction, p in placed.items()])
    ledger = Ledger(HW, COSTS, busy_until=T0)
    data_simulator.award_new_assignments(house, T0, dict(placed), set(), ledger, COSTS, HW, STRATEGY)

    jobs = sorted(ledger.jobs, key=lambda j: j.start)
    assert [j.task_ids[0] for j in jobs] == [early_deadline.task_id, late_deadline.task_id]
    assert jobs[0].start == T0 and jobs[1].start == jobs[0].finish  # no overlap
    events = [json.loads(line.removeprefix("BIDLOG ")) for line in capsys.readouterr().out.splitlines()
              if line.startswith("BIDLOG ")]
    queued = next(e for e in events if e["delay_s"] > 0)
    assert queued["delay_s"] == 100 and queued["scheduled_cost"] >= queued["true_cost"] and not queued["deadline_miss"]
