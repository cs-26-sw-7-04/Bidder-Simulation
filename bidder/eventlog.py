"""Machine-readable event lines for the experiment analysis.

The house only sees a bidder's asks. The true cost lives here, so each bid, award and finished job is written to stdout as one `BIDLOG {json}` line, which `kubectl logs deploy/bidder-<name>` collects. Prices and costs are in auction units, where a cost is the grid energy a job imports (see `--price-unit`) plus its operational cost per minute (see `--operational-cost`).
"""
import json

PREFIX = "BIDLOG "


def emit(event: str, **fields) -> None:
    print(PREFIX + json.dumps({"event": event, **fields}, default=str, separators=(",", ":")), flush=True)
