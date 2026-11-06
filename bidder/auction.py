"""Communication with the auction house: the real one over HTTP, or an in-process mock that speaks the same types."""
from __future__ import annotations
import http.client
import json
import random
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Protocol
from uuid import UUID

from .api import (Assignment, Auction, AuctionStatus, AuctionView, Award, Bid, BidRequest, Outcome, ResultReport,
                  Task, TaskOffer, TaskSpec, TaskStatus, Resources)
from .config import Hardware, Tariff


class AuctionHouse(Protocol):
    """The bidder's side of the API. `now` is simulation time; the real house runs on its own clock and ignores it."""

    def list_auctions(self, now: datetime) -> list[AuctionView]: ...

    def place_bid(self, auction_id: UUID, bid: BidRequest, now: datetime) -> None: ...

    def my_assignments(self, now: datetime) -> list[Assignment]: ...

    def report_result(self, task_id: UUID, report: ResultReport, now: datetime) -> None: ...


class MockAuctionHouse:
    """Stands in for the auction house: opens an auction every `interval`, open for bids for `bidding_window`.

    Task sizes are drawn so they take minutes to hours on the configured hardware, and the buyer's max budget is
    1-3x what the energy would cost from the grid, so both cheap (surplus) and expensive (grid) hours get tested.
    """

    def __init__(self, seed: int, interval: timedelta, hw: Hardware, tariff: Tariff,
                 bidding_window: timedelta = timedelta(minutes=1), bidder_id: str = "mock-bidder"):
        self.rng = random.Random(seed)
        self.interval = interval
        self.bidding_window = bidding_window
        self.hw = hw
        self.tariff = tariff
        self.bidder_id = bidder_id
        self.next_time: datetime | None = None
        self.auctions: dict[UUID, Auction] = {}       # Open auctions
        self.tasks: dict[UUID, Task] = {}             # Tasks in open auctions or awarded and not yet completed
        self.bids: dict[UUID, list[Bid]] = {}         # Bids per open auction
        self.assignments: dict[UUID, Assignment] = {}  # By task, until its result is reported
        self.cleared: dict[UUID, Auction] = {}         # Closed auctions with their outcome

    def _uuid(self) -> UUID:
        return UUID(int=self.rng.getrandbits(128), version=4)  # From the seeded RNG, so runs are reproducible

    def _advance(self, now: datetime) -> None:
        for auction in [a for a in self.auctions.values() if a.closes_at <= now]:
            self._clear(auction)
        if self.next_time is None or now >= self.next_time:
            self.next_time = now + self.interval
            self._open(now)

    def _open(self, now: datetime) -> None:
        auction_id = self._uuid()
        task_ids = []
        for _ in range(self.rng.randint(1, 4)):
            runtime_h = 10 ** self.rng.uniform(-1, 0.5)  # 6 minutes to ~3 hours
            grid_cost = self.hw.marginal_kw * runtime_h * self.tariff.import_price
            spec = TaskSpec(
                image="mock/task:latest",
                deadline=now + timedelta(hours=runtime_h + self.rng.uniform(1, 8)),
                max_budget=max(1, round(self.tariff.to_units(grid_cost) * self.rng.uniform(1, 3))),
                resources=Resources(flops=int(runtime_h * 3600 * self.hw.flops_per_s)),
            )
            task = Task(self._uuid(), "mock-submitter", spec, now, TaskStatus.IN_AUCTION, rounds=1,
                        auction_id=auction_id)
            self.tasks[task.task_id] = task
            task_ids.append(task.task_id)
        self.auctions[auction_id] = Auction(auction_id, task_ids, now + self.bidding_window)
        self.bids[auction_id] = []

    def _clear(self, auction: Auction) -> None:
        """With this bidder as the only one, VCG picks the bid that creates the most value for the buyer (sum of
        max budgets - bid price) and pays the buyer's full value, since that is the bidder's marginal contribution."""
        value = lambda b: sum(self.tasks[t].spec.max_budget for t in b.task_ids)
        bids = [b for b in self.bids.pop(auction.auction_id) if value(b) >= b.price]
        best = max(bids, key=lambda b: value(b) - b.price, default=None)
        won = set(best.task_ids) if best else set()

        awards = []
        for task_id in auction.task_ids:
            task = self.tasks[task_id]
            if task_id not in won:
                del self.tasks[task_id]  # A real house would put it back to pending; the mock lets it go
                continue
            award = Award(task_id, best.bidder_id, task.spec.max_budget)
            awards.append(award)
            self.tasks[task_id] = replace(task, status=TaskStatus.EXECUTING, bidder_id=best.bidder_id)
            self.assignments[task_id] = Assignment(auction.auction_id, award, self.tasks[task_id])
        welfare = value(best) - best.price if best else 0
        outcome = Outcome(awards, [t for t in auction.task_ids if t not in won], welfare)
        del self.auctions[auction.auction_id]
        self.cleared[auction.auction_id] = replace(auction, status=AuctionStatus.CLEARED, outcome=outcome)

    def inspect_auction(self, auction_id: UUID) -> Auction | None:
        """What the operator sees: everything about an auction, including its outcome."""
        return self.auctions.get(auction_id) or self.cleared.get(auction_id)

    def list_auctions(self, now: datetime) -> list[AuctionView]:
        self._advance(now)
        return [AuctionView(a.auction_id, a.status, a.closes_at,
                            [TaskOffer(t, self.tasks[t].spec.resources, self.tasks[t].spec.deadline) for t in a.task_ids])
                for a in self.auctions.values()]

    def place_bid(self, auction_id: UUID, bid: BidRequest, now: datetime) -> None:
        auction = self.auctions.get(auction_id)
        if auction is None or auction.closes_at <= now:
            print(f"  Mock house: auction {auction_id} is not open, bid ignored")
            return
        if not set(bid.task_ids) <= set(auction.task_ids):
            print(f"  Mock house: bid names tasks outside auction {auction_id}, bid ignored")
            return
        # Placing a bid on the same tasks again replaces it
        others = [b for b in self.bids[auction_id] if set(b.task_ids) != set(bid.task_ids)]
        self.bids[auction_id] = others + [Bid(bid.task_ids, bid.price, self.bidder_id, now)]

    def my_assignments(self, now: datetime) -> list[Assignment]:
        self._advance(now)
        return list(self.assignments.values())

    def report_result(self, task_id: UUID, report: ResultReport, now: datetime) -> None:
        # The mock does no verification: every reported task completes. Settled tasks are dropped to bound memory
        self.assignments.pop(task_id, None)
        self.tasks.pop(task_id, None)


class HttpAuctionHouse:
    """The real auction house, over its HTTP API (see `openapispec`)."""

    def __init__(self, host: str, api_key: str | None = None, timeout: float = 10):
        self.host = host
        self.api_key = api_key
        self.timeout = timeout

    def _request(self, method: str, path: str, body: dict | None = None,
                 ok: tuple[int, ...] = (200,)) -> object | None:
        """Send a request and return the decoded JSON (True for an empty success). None on any failure."""
        headers = {"Accept": "application/json"}
        if self.api_key:
            headers["X-API-Key"] = self.api_key
        payload = None
        if body is not None:
            payload = json.dumps(body)
            headers["Content-Type"] = "application/json"
        conn = http.client.HTTPConnection(self.host, timeout=self.timeout)
        try:
            conn.request(method, path, payload, headers)
            response = conn.getresponse()
            data = response.read()
        except OSError as e:
            print(f"Error contacting auction house at {self.host}: {method} {path}: {e}")
            return None
        finally:
            conn.close()
        if response.status not in ok:
            print(f"Error from auction house: {method} {path}: {response.status} {response.reason} {data[:500]!r}")
            return None
        if not data:
            return True
        try:
            return json.loads(data)
        except json.JSONDecodeError as e:
            print(f"Error decoding JSON response from auction house: {method} {path}: {e}")
            return None

    def list_auctions(self, now: datetime) -> list[AuctionView]:
        data = self._request("GET", "/auctions")
        return [AuctionView.from_dict(a) for a in data] if isinstance(data, list) else []

    def get_auction(self, auction_id: UUID) -> AuctionView | None:
        data = self._request("GET", f"/auctions/{auction_id}")
        return AuctionView.from_dict(data) if isinstance(data, dict) else None

    def place_bid(self, auction_id: UUID, bid: BidRequest, now: datetime) -> None:
        # The spec only has PUT /auctions/{auction_id}/tasks/{task_id}/bid, for a bid on one task. Bids here are on
        # task combinations, so they go to the auction itself
        self._request("PUT", f"/auctions/{auction_id}/bid", bid.to_dict(), ok=(200, 201, 204))

    def my_bids(self, auction_id: UUID) -> list[Bid]:
        data = self._request("GET", f"/auctions/{auction_id}/bids")
        return [Bid.from_dict(b) for b in data] if isinstance(data, list) else []

    def my_assignments(self, now: datetime) -> list[Assignment]:
        data = self._request("GET", "/assignments")
        return [Assignment.from_dict(a) for a in data] if isinstance(data, list) else []

    def report_result(self, task_id: UUID, report: ResultReport, now: datetime) -> None:
        self._request("POST", f"/assignments/{task_id}/result", report.to_dict())
