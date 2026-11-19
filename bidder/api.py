"""The auction house's API types, as given in `openapispec`.

One deliberate deviation: the spec's `Bid` and `BidRequest` name a single `task_id`. Here they carry `task_ids`,
because a bid prices a combination of tasks: running one task can change what another costs (it pushes the
second out of a surplus window), so valuations are not independent and the auction is combinatorial.
"""
from __future__ import annotations
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from uuid import UUID

from .timeseries import parse_utc


MAX_BUNDLES = 128  # the house's limit on bundles per bid


def _uuid_or_none(value: str | None) -> UUID | None:
    return None if value is None else UUID(value)


def _str_or_none(value: object) -> str | None:
    return None if value is None else str(value)


class AuctionStatus(StrEnum):
    """Where an auction is in its life."""
    OPEN = "open"
    CLEARING = "clearing"
    CLEARED = "cleared"
    FAILED = "failed"


class TaskStatus(StrEnum):
    """Where a task is in its life. Normal path: pending -> in_auction -> executing -> completed or failed."""
    PENDING = "pending"
    IN_AUCTION = "in_auction"
    EXECUTING = "executing"
    COMPLETED = "completed"
    FAILED = "failed"
    UNALLOCATED = "unallocated"
    EXPIRED = "expired"


class Verification(StrEnum):
    NONE = "none"
    HASH = "hash"


@dataclass(frozen=True)
class Resources:
    """What a task needs to run. Bidders see it so they can valuate the task."""
    cpu_millis: int = 500
    memory_mb: int = 256
    gpu: bool = False
    flops: int = 1

    @classmethod
    def from_dict(cls, d: dict) -> Resources:
        return cls(int(d.get("cpu_millis", 500)), int(d.get("memory_mb", 256)), bool(d.get("gpu", False)),
                   int(d.get("flops", 1)))

    def to_dict(self) -> dict:
        return {"cpu_millis": self.cpu_millis, "memory_mb": self.memory_mb, "gpu": self.gpu, "flops": self.flops}


@dataclass(frozen=True)
class TaskOffer:
    """What a bidder is shown of a task: enough to price it, not to run it or see its budget."""
    task_id: UUID
    resources: Resources
    deadline: datetime

    @classmethod
    def from_dict(cls, d: dict) -> TaskOffer:
        return cls(UUID(d["task_id"]), Resources.from_dict(d["resources"]), parse_utc(d["deadline"]))

    def to_dict(self) -> dict:
        return {"task_id": str(self.task_id), "resources": self.resources.to_dict(),
                "deadline": self.deadline.isoformat()}


@dataclass(frozen=True)
class AuctionView:
    """The public face of an auction: no bids, no outcome."""
    auction_id: UUID
    status: AuctionStatus
    closes_at: datetime
    tasks: list[TaskOffer]

    @classmethod
    def from_dict(cls, d: dict) -> AuctionView:
        return cls(UUID(d["auction_id"]), AuctionStatus(d["status"]), parse_utc(d["closes_at"]),
                   [TaskOffer.from_dict(t) for t in d["tasks"]])

    def to_dict(self) -> dict:
        return {"auction_id": str(self.auction_id), "status": str(self.status),
                "closes_at": self.closes_at.isoformat(), "tasks": [t.to_dict() for t in self.tasks]}


@dataclass(frozen=True)
class BundleBid:
    """One bundle: asks `price` to run all of `task_ids` together."""
    task_ids: list[UUID]
    price: int  # >= 0

    def __post_init__(self):
        if not self.task_ids:
            raise ValueError("A bundle needs at least one task")
        if self.price < 0:
            raise ValueError(f"Bundle price must be >= 0, got {self.price}")

    @classmethod
    def from_dict(cls, d: dict) -> BundleBid:
        return cls([UUID(t) for t in d["tasks"]], int(d["price"]))

    def to_dict(self) -> dict:
        return {"tasks": [str(t) for t in self.task_ids], "price": self.price}


@dataclass(frozen=True)
class BidRequest:
    """Sealed. XOR bid: the bidder runs at most one of the bundles."""
    bundles: list[BundleBid]

    def __post_init__(self):
        if not 1 <= len(self.bundles) <= MAX_BUNDLES:
            raise ValueError(f"A bid needs 1 to {MAX_BUNDLES} bundles, got {len(self.bundles)}")

    @classmethod
    def from_dict(cls, d: dict) -> BidRequest:
        return cls([BundleBid.from_dict(b) for b in d["bundles"]])

    def to_dict(self) -> dict:
        return {"bundles": [b.to_dict() for b in self.bundles]}


@dataclass(frozen=True)
class Bid:
    """A bid as stored: the request plus the auction, who placed it and when."""
    bundles: list[BundleBid]
    auction_id: UUID
    bidder_id: str
    placed_at: datetime

    @classmethod
    def from_dict(cls, d: dict) -> Bid:
        return cls([BundleBid.from_dict(b) for b in d["bundles"]], UUID(d["auction_id"]), d["bidder_id"],
                   parse_utc(d["placed_at"]))

    def to_dict(self) -> dict:
        return {"bundles": [b.to_dict() for b in self.bundles], "auction_id": str(self.auction_id),
                "bidder_id": self.bidder_id, "placed_at": self.placed_at.isoformat()}


@dataclass(frozen=True)
class Award:
    """What one winning bidder gets from one auction: all its tasks, and the total payment for them."""
    bidder_id: str
    task_ids: list[UUID]
    payment: int

    @classmethod
    def from_dict(cls, d: dict) -> Award:
        return cls(d["bidder_id"], [UUID(t) for t in d["task_ids"]], int(d["payment"]))

    def to_dict(self) -> dict:
        return {"bidder_id": self.bidder_id, "task_ids": [str(t) for t in self.task_ids],
                "payment": self.payment}


@dataclass(frozen=True)
class Outcome:
    """The result of clearing an auction: who won what, which tasks nobody won, and the welfare."""
    awards: list[Award]
    unallocated: list[UUID]
    welfare: int

    @classmethod
    def from_dict(cls, d: dict) -> Outcome:
        return cls([Award.from_dict(a) for a in d["awards"]], [UUID(t) for t in d["unallocated"]], int(d["welfare"]))

    def to_dict(self) -> dict:
        return {"awards": [a.to_dict() for a in self.awards], "unallocated": [str(t) for t in self.unallocated],
                "welfare": self.welfare}


@dataclass(frozen=True)
class TaskSpec:
    """What a submitter sends."""
    image: str
    deadline: datetime
    max_budget: int  # > 0. The most the submitter will pay; used as the task's value
    resources: Resources = field(default_factory=Resources)
    verification: Verification = Verification.NONE
    expected_result_hash: str | None = None

    @classmethod
    def from_dict(cls, d: dict) -> TaskSpec:
        return cls(d["image"], parse_utc(d["deadline"]), int(d["max_budget"]),
                   Resources.from_dict(d.get("resources") or {}), Verification(d.get("verification", "none")),
                   d.get("expected_result_hash"))

    def to_dict(self) -> dict:
        return {"image": self.image, "deadline": self.deadline.isoformat(), "max_budget": self.max_budget,
                "resources": self.resources.to_dict(), "verification": str(self.verification),
                "expected_result_hash": self.expected_result_hash}


@dataclass(frozen=True)
class Task:
    """A task as the house stores it: the submitter's spec plus what the house has learned about it since."""
    task_id: UUID
    owner: str
    spec: TaskSpec
    submitted_at: datetime
    status: TaskStatus = TaskStatus.PENDING
    rounds: int = 0
    auction_id: UUID | None = None
    bidder_id: str | None = None  # The winner, once awarded
    handle: str | None = None     # Deployer handle, e.g. a Job name

    @classmethod
    def from_dict(cls, d: dict) -> Task:
        return cls(UUID(d["task_id"]), d["owner"], TaskSpec.from_dict(d["spec"]), parse_utc(d["submitted_at"]),
                   TaskStatus(d.get("status", "pending")), int(d.get("rounds", 0)),
                   _uuid_or_none(d.get("auction_id")), d.get("bidder_id"), d.get("handle"))

    def to_dict(self) -> dict:
        return {"task_id": str(self.task_id), "owner": self.owner, "spec": self.spec.to_dict(),
                "submitted_at": self.submitted_at.isoformat(), "status": str(self.status), "rounds": self.rounds,
                "auction_id": _str_or_none(self.auction_id), "bidder_id": self.bidder_id, "handle": self.handle}


@dataclass(frozen=True)
class Assignment:
    """An award as the winning bidder sees it. One per auction."""
    auction_id: UUID
    award: Award
    task_ids: list[UUID]

    @classmethod
    def from_dict(cls, d: dict) -> Assignment:
        return cls(UUID(d["auction_id"]), Award.from_dict(d["award"]), [UUID(t) for t in d["task_ids"]])

    def to_dict(self) -> dict:
        return {"auction_id": str(self.auction_id), "award": self.award.to_dict(),
                "task_ids": [str(t) for t in self.task_ids]}


@dataclass(frozen=True)
class ResultReport:
    result_hash: str | None = None  # 64 lowercase hex characters

    @classmethod
    def from_dict(cls, d: dict) -> ResultReport:
        return cls(d.get("result_hash"))

    def to_dict(self) -> dict:
        return {"result_hash": self.result_hash}


@dataclass(frozen=True)
class Auction:
    """The full record, for the operator."""
    auction_id: UUID
    task_ids: list[UUID]
    closes_at: datetime
    status: AuctionStatus = AuctionStatus.OPEN
    outcome: Outcome | None = None
    handles: dict[UUID, str] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, d: dict) -> Auction:
        outcome = d.get("outcome")
        return cls(UUID(d["auction_id"]), [UUID(t) for t in d["task_ids"]], parse_utc(d["closes_at"]),
                   AuctionStatus(d.get("status", "open")), None if outcome is None else Outcome.from_dict(outcome),
                   {UUID(k): v for k, v in (d.get("handles") or {}).items()})

    def to_dict(self) -> dict:
        return {"auction_id": str(self.auction_id), "task_ids": [str(t) for t in self.task_ids],
                "closes_at": self.closes_at.isoformat(), "status": str(self.status),
                "outcome": None if self.outcome is None else self.outcome.to_dict(),
                "handles": {str(k): v for k, v in self.handles.items()}}
