"""Communication with the auction house: the real one over HTTP, or an in-process mock that speaks the same types."""
from __future__ import annotations

import http.client
import json
import os
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Protocol
from uuid import UUID

from .api import (
    Assignment,
    AuctionView,
    Bid,
    BidRequest,
    ResultReport,
)


class AuctionHouse(Protocol):
    """The bidder's side of the API. `now` is simulation time; the real house runs on its own clock and ignores it."""

    def list_auctions(self, now: datetime) -> list[AuctionView]:
        """Get the auctions that are currently open for bidding."""
        ...

    def place_bid(self, auction_id: UUID, bid: BidRequest, now: datetime) -> bool:
        """Place or replace the bid on an auction. False if the house did not accept it."""
        ...

    def my_assignments(self, now: datetime) -> list[Assignment]: 
        """Get the assignments that have been awarded to this bidder, which may be for auctions that are still running."""
        ...

    def report_result(self, task_id: UUID, report: ResultReport, now: datetime) -> None: 
        """Report the result of a task that was assigned to this bidder. The house may reject it if the task is not assigned to this bidder."""
        ...


class HttpAuctionHouse:
    """The real auction house, over its HTTP API.

    `offset` is the house's clock minus the simulation's. Times coming from the house are shifted back by it, so
    auctions and deadlines line up with the replayed dataset.
    """

    def __init__(self, host: str, api_key: str | None = None, timeout: float = 10):
        self.host = host
        self.api_key = api_key
        self.timeout = timeout
        self.offset = timedelta(0)

    def _request(self, method: str, path: str, body: dict | None = None,
                 ok: tuple[int, ...] = (200,)) -> object | None:
        """Send a request and return the decoded JSON (True for an empty success). None on any failure."""
        headers = {"Accept": "application/json"}
        if self.api_key:
            header = os.environ.get("AH_AUTH_HEADER", "X-API-Key")  # "Authorization" switches to Bearer
            headers[header] = f"Bearer {self.api_key}" if header.lower() == "authorization" else self.api_key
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

    def _to_sim(self, auction: AuctionView) -> AuctionView:
        if not self.offset:
            return auction
        return replace(auction, closes_at=auction.closes_at - self.offset,
                       tasks=[replace(t, deadline=t.deadline - self.offset) for t in auction.tasks])

    def list_auctions(self, now: datetime) -> list[AuctionView]:
        data = self._request("GET", "/auctions")
        return [self._to_sim(AuctionView.from_dict(a)) for a in data] if isinstance(data, list) else []

    def get_auction(self, auction_id: UUID) -> AuctionView | None:
        data = self._request("GET", f"/auctions/{auction_id}")
        return self._to_sim(AuctionView.from_dict(data)) if isinstance(data, dict) else None

    def place_bid(self, auction_id: UUID, bid: BidRequest, now: datetime) -> bool:
        return self._request("PUT", f"/auctions/{auction_id}/bid", bid.to_dict(), ok=(200, 201, 204)) is not None

    def my_bid(self, auction_id: UUID) -> Bid | None:
        data = self._request("GET", f"/auctions/{auction_id}/bid")
        return Bid.from_dict(data) if isinstance(data, dict) else None

    def my_assignments(self, now: datetime) -> list[Assignment]:
        data = self._request("GET", "/assignments")
        return [Assignment.from_dict(a) for a in data] if isinstance(data, list) else []

    def report_result(self, task_id: UUID, report: ResultReport, now: datetime) -> None:
        # 403 when the task is already settled or failed, which is printed by _request and otherwise harmless
        self._request("POST", f"/assignments/{task_id}/result", report.to_dict())
