"""The counters behind `/stats` (section 9 of the spec)."""

from collections import Counter
from datetime import UTC, datetime
from threading import Lock
from typing import Literal, get_args

type Snapshot = dict[str, str | int]
type CounterName = Literal[
    "incoming_json",
    "incoming_rejected",
    "filter_passed",
    "filter_dropped",
    "route_passed",
    "route_dropped",
    "forward_failed",
    "internal_error",
]


class Stats:
    """Counts in memory from its creation; safe to use from many threads."""

    def __init__(self) -> None:
        self._started_at = datetime.now(UTC)
        self._counts: Counter[CounterName] = Counter()
        self._lock = Lock()

    def count(self, *names: CounterName) -> None:
        """Adds one to each counter in a single step, so that no snapshot falls in between."""
        with self._lock:
            self._counts.update(names)

    def snapshot(self) -> Snapshot:
        with self._lock:
            counts = {name: self._counts[name] for name in get_args(CounterName.__value__)}
        return {"started_at": self._started_at.strftime("%Y-%m-%dT%H:%M:%SZ"), **counts}
