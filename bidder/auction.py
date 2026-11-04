"""Communication with the auction house. Placeholders backed by a mock until the API exists."""
from __future__ import annotations
import random
from datetime import datetime, timedelta

from .config import Hardware, Tariff
from .pricing import Bid


class MockAuctionHouse:
    """Stands in for the auction house until the API exists: posts a new bundle every `interval`.

    Task sizes are drawn so they take minutes to hours on the configured hardware, and the buyer's max price is
    1-3x what the energy would cost from the grid, so both cheap (surplus) and expensive (grid) hours get tested.
    """

    def __init__(self, seed: int, interval: timedelta, hw: Hardware, tariff: Tariff):
        self.rng = random.Random(seed)
        self.interval = interval
        self.hw = hw
        self.tariff = tariff
        self.bundle_id = 0
        self.task_id = 0
        self.next_time: datetime | None = None
        self.bundle: dict = {}

    def bundle_at(self, now: datetime) -> dict:
        if self.next_time is None or now >= self.next_time:
            self.next_time = now + self.interval
            self.bundle_id += 1
            tasks = []
            for _ in range(self.rng.randint(1, 4)):
                self.task_id += 1
                runtime_h = 10 ** self.rng.uniform(-1, 0.5)  # 6 minutes to ~3 hours
                grid_cost = self.hw.marginal_kw * runtime_h * self.tariff.import_price
                tasks.append({
                    "task_id": self.task_id,
                    "flops": runtime_h * 3600 * self.hw.flops_per_s,
                    "max_price": round(grid_cost * self.rng.uniform(1, 3), 6),
                    "deadline": (now + timedelta(hours=runtime_h + self.rng.uniform(1, 8))).isoformat(),
                })
            self.bundle = {"auction_bundle_id": self.bundle_id, "tasks": tasks}
        return self.bundle


def get_current_bundle(auction_ip: str, auction_house: MockAuctionHouse, now: datetime) -> dict:
    # Placeholder for API call to auction house to get current bundle
    # List of tasks with their respective prices and quantities + additional information about the auction
    # Reference task size: inference on a small YOLO11S model on an image set with 3000 images, using 640x640 pictures,
    # with 24 classes, took 21.4 GFLOP, or 0.00713 GFLOP per image (evaluated on 2 RTX 4090's)
    # https://arxiv.org/html/2411.00201v1
    return auction_house.bundle_at(now)

def submit_bids(auction_ip: str, auction_bundle_id: int, bids: list[Bid]) -> None:
    # Placeholder for API call to auction house to submit bids
    print(f"  Submitting {len(bids)} bids for bundle {auction_bundle_id} to {auction_ip}")
    for bid in bids:
        print(f"    {bid.to_dict()}")

def wait_for_auction_results(auction_ip: str, bundle: dict, bids: list[Bid]) -> dict:
    # Placeholder for API call to auction house to wait for results
    # Mock: with this bidder as the only one, VCG picks the bid that creates the most value for the buyer
    # (sum of max prices - bid price) and pays the buyer's full value, since that is the bidder's marginal contribution
    max_price = {t["task_id"]: t["max_price"] for t in bundle["tasks"]}
    value = lambda b: sum(max_price[i] for i in b.task_ids)
    best = max(bids, key=lambda b: value(b) - b.bid_price, default=None)
    if best is None:
        return {"auction_bundle_id": bundle["auction_bundle_id"], "won": [], "payment": 0.0}
    return {"auction_bundle_id": bundle["auction_bundle_id"], "won": list(best.task_ids), "payment": round(value(best), 6)}
