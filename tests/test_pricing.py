"""Run with: uv run --with pytest python -m pytest tests"""
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bidder.api import Resources, TaskOffer
from bidder.config import CostModel, Hardware, Strategy
from bidder.forecasting import Slot
from bidder.pricing import combine_singles, make_bids

T0 = datetime(2024, 1, 1, tzinfo=UTC)
HW = Hardware(peak_gflops=2, efficiency=0.5, max_power_w=10, idle_power_w=2)  # 1 GFLOP/s
COSTS = CostModel()
STRATEGY = Strategy(forecast_uncertainty=0.0, bid_markup=0.0, max_bundle_size=1)


def offer(seconds: float, deadline_s: float) -> TaskOffer:
    return TaskOffer(uuid4(), Resources(flops=int(seconds * 1e9)), T0 + timedelta(seconds=deadline_s))


def timeline() -> list[Slot]:
    """Free surplus for the first 10 minutes, then nothing."""
    return [Slot(T0, T0 + timedelta(minutes=10), surplus_kw=1.0, fc_gen_kw=1.0, lead_h=0),
            Slot(T0 + timedelta(minutes=10), T0 + timedelta(hours=2), surplus_kw=-1.0, fc_gen_kw=0.0, lead_h=0)]


def test_combined_award_is_priced_back_to_back():
    # Each task alone fits in the free window; together the second one runs past it and imports from the grid.
    a, b = offer(400, 3600), offer(400, 3600)
    bids = make_bids([a, b], T0, T0, timeline(), HW, COSTS, STRATEGY)
    assert len(bids) == 2 and all(bid.estimate.grid_kwh == 0 for bid in bids)

    naive, _ = combine_singles(bids, {a.task_id, b.task_id})
    repriced, late = combine_singles(bids, {a.task_id, b.task_id}, {a.task_id: a, b.task_id: b}, T0, timeline(), HW)
    assert naive.estimate.grid_kwh == 0
    assert repriced.estimate.grid_kwh > 0 and not late
    assert repriced.estimate.finish == T0 + timedelta(seconds=800)
    assert repriced.price == naive.price == sum(bid.price for bid in bids)
    assert repriced.true_cost_units(COSTS) > naive.true_cost_units(COSTS)


def test_combined_award_flags_a_missed_deadline():
    a, b = offer(400, 500), offer(400, 600)  # Each fits alone, but the second finishes at 800 s
    bids = make_bids([a, b], T0, T0, timeline(), HW, COSTS, STRATEGY)
    repriced, late = combine_singles(bids, {a.task_id, b.task_id}, {a.task_id: a, b.task_id: b}, T0, timeline(), HW)
    assert late and repriced is not None


def test_unknown_task_gives_no_bid():
    a = offer(10, 3600)
    bids = make_bids([a], T0, T0, timeline(), HW, COSTS, STRATEGY)
    assert combine_singles(bids, {a.task_id, uuid4()}) == (None, False)


def test_infeasible_combinations_are_not_extended():
    # a and b can't both meet their deadlines, so no bundle holding both is priced; c fits with either
    a, b, c = offer(400, 450), offer(400, 500), offer(10, 3600)
    strategy = Strategy(forecast_uncertainty=0.0, bid_markup=0.0, max_bundle_size=3)
    bundles = {frozenset(bid.task_ids) for bid in make_bids([a, b, c], T0, T0, timeline(), HW, COSTS, strategy)}
    ids = a.task_id, b.task_id, c.task_id
    assert bundles == {frozenset(s) for s in ([ids[0]], [ids[1]], [ids[2]], [ids[0], ids[2]], [ids[1], ids[2]])}


def test_large_auctions_use_a_bounded_beam():
    # 30 tasks with bundles of 8 is ~8 million combinations; the beam prices a few thousand
    tasks = [offer(5, 7000) for _ in range(30)]
    strategy = Strategy(forecast_uncertainty=0.0, bid_markup=0.0, max_bundle_size=8)
    bids = make_bids(tasks, T0, T0, timeline(), HW, COSTS, strategy, beam_width=16)
    assert len(bids) <= 30 + 7 * 16 * 30
    assert {len(bid.task_ids) for bid in bids} == set(range(1, 9))
    assert sum(len(bid.task_ids) == 1 for bid in bids) == 30  # Every task keeps its single


def test_bundle_synergy_prices_combinations_below_the_sum_of_singles():
    costs = CostModel(operational_cost_per_min=60, bundle_synergy=0.5, synergy_seed="bob-key")
    a, b = offer(60, 3600), offer(60, 3600)  # 1 minute each, on free surplus: 60 units each
    bids = {frozenset(bid.task_ids): bid for bid in make_bids([a, b], T0, T0, timeline(), HW, costs,
                                                              Strategy(0.0, 0.0, max_bundle_size=2))}
    single, pair = bids[frozenset([a.task_id])], bids[frozenset([a.task_id, b.task_id])]
    factor = costs.synergy([b.task_id, a.task_id])
    assert single.estimate.cost_factor == 1 and single.price == 60
    assert 0.5 <= factor < 1 and pair.estimate.cost_factor == factor
    assert pair.true_cost_units(costs) == 120 * factor and pair.price == CostModel.to_units(120 * factor)


def test_bundle_synergy_is_seeded_per_bidder_and_combination():
    ids = [uuid4() for _ in range(3)]
    bob, carol = (CostModel(bundle_synergy=0.3, synergy_seed=s) for s in ("bob-key", "carol-key"))
    assert bob.synergy(ids) == bob.synergy(reversed(ids))  # the combination, not the order
    assert bob.synergy(ids) != carol.synergy(ids)
    assert CostModel().synergy(ids) == 1  # off by default: costs add up
    none = CostModel(bundle_synergy=0.3, synergy_share=0.0, synergy_seed="bob-key")
    assert none.synergy(ids) == 1
