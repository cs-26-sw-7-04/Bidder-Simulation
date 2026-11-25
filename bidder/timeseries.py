"""Forward-only readers for the processed CSVs, so a file is never loaded into memory at once."""

from __future__ import annotations

import csv
import datetime
from collections import deque
from collections.abc import Iterator
from typing import Any, TextIO

HOUR = datetime.timedelta(hours=1)
TIMESTAMP_COLUMN = "timestamp_utc"


def parse_utc(value: str) -> datetime.datetime:
    """Parses a timestamp string into a timezone-aware UTC datetime. Naive datetimes are assumed to be UTC."""
    ts = datetime.datetime.fromisoformat(value)
    return (
        ts.replace(tzinfo=datetime.UTC)
        if ts.tzinfo is None
        else ts.astimezone(datetime.UTC)
    )


def _convert(row: dict) -> dict:
    # Timestamps become datetimes, empty cells None, and numeric cells floats
    data = {}
    for column, value in row.items():
        if column == TIMESTAMP_COLUMN:
            data[column] = parse_utc(value)
        elif value == "":
            data[column] = None
        else:
            try:
                data[column] = float(value)
            except ValueError:
                data[column] = value
    return data


class CsvTimeSeries:
    """Streams a time-sorted CSV row by row, so the file is never loaded into memory.

    Simulation time only moves forward, so this is a forward-only cursor holding three rows:
    the last row at or before the previous lookup time, the row after it, and the one after that.
    """

    def __init__(self, path: str):
        self.path: str = path
        self.file: TextIO
        self.rows: Iterator[dict[str, Any]]
        self.prev: dict[str, Any] | None = None
        self.next: dict[str, Any] | None = None
        self.after: dict[str, Any] | None = None

        self._open()

    def _open(self) -> None:
        """Opens the CSV file and initializes the row buffer."""
        self.file = open(self.path, newline="", encoding="utf-8")
        self.rows = map(_convert, csv.DictReader(self.file))
        self.prev = None
        self.next = next(self.rows, None)
        self.after = next(self.rows, None)

    def close(self) -> None:
        """Closes the CSV file."""
        self.file.close()

    def first_timestamp(self) -> datetime.datetime:
        """Returns the timestamp of the first row in the file, without advancing the cursor."""
        with open(self.path, newline="", encoding="utf-8") as f:
            return parse_utc(next(csv.DictReader(f))[TIMESTAMP_COLUMN])

    def row_after_closest(self, t: datetime.datetime) -> dict | None:
        """Finds the row closest to t and returns the row after it."""
        if self.prev is not None and t < self.prev[TIMESTAMP_COLUMN]:
            # Time went backwards, so start over from the top of the file
            self.close()
            self._open()
        while self.next is not None and self.next[TIMESTAMP_COLUMN] <= t:
            self.prev, self.next, self.after = (
                self.next,
                self.after,
                next(self.rows, None),
            )

        if self.next is None:
            return None  # t is past the end of the dataset
        if (
            self.prev is not None
            and t - self.prev[TIMESTAMP_COLUMN] <= self.next[TIMESTAMP_COLUMN] - t
        ):
            return self.next
        return self.after


def _convert_hourly(row: dict) -> dict:
    data = _convert(row)
    if isinstance(data.get("fc_issue_utc"), str):
        data["fc_issue_utc"] = parse_utc(data["fc_issue_utc"])
    return data


class HourlySeries:
    """Streams the hourly file (power, actual weather and forecasts) forward, buffering only the hours ahead.

    Hours that have ended are handed to `observe` (the bidder may learn from them), the rest stay in the buffer
    for `ahead`. Nothing in the buffer is actual data the bidder could not have yet: callers only read the
    timestamp, the generation schedule and forecasts already issued.
    """

    file: TextIO
    rows: Iterator[dict[str, Any]]
    buffer: deque[dict[str, Any]]
    exhausted: bool

    def __init__(self, path: str):
        self.path: str = path
        self.file: TextIO
        self.rows: Iterator[dict[str, Any]]
        self.buffer: deque[dict[str, Any]]
        self.exhausted: bool

        self.file = open(path, newline="", encoding="utf-8")
        self.rows = map(_convert_hourly, csv.DictReader(self.file))
        self.buffer: deque[dict] = deque()
        self.exhausted = False

    def close(self) -> None:
        """Closes the CSV file."""
        self.file.close()

    def _fill(self, until: datetime.datetime) -> None:
        """Fills the buffer with rows up to `until`."""
        while not self.exhausted and (
            not self.buffer or self.buffer[-1][TIMESTAMP_COLUMN] < until
        ):
            row = next(self.rows, None)
            if row is None:
                self.exhausted = True
            else:
                self.buffer.append(row)

    def advance(self, now: datetime.datetime, observe) -> None:
        """Advances the buffer to `now`, calling `observe` on any hours that have ended."""
        self._fill(now)
        while self.buffer and self.buffer[0][TIMESTAMP_COLUMN] + HOUR <= now:
            observe(self.buffer.popleft())

    def ahead(self, now: datetime.datetime, hours: float) -> list[dict]:
        """Rows from the hour containing `now` up to `hours` ahead."""
        end = now + datetime.timedelta(hours=hours)
        self._fill(end)
        return [
            r
            for r in self.buffer
            if r[TIMESTAMP_COLUMN] + HOUR > now and r[TIMESTAMP_COLUMN] < end
        ]
