"""A steady load: requests at fixed moments, however long the answers take."""

import statistics
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from http.client import HTTPException

from tests.support.client import Answer

# More than can wait for an answer at the same time, so that no request starts late.
CALLERS = 32


@dataclass(frozen=True)
class Shot:
    """One request: its status, or None when the transport failed, and how long it took.

    The time counts from the moment the request was due, so a service that stalls shows in every
    request that it holds up.
    """

    status: int | None
    seconds: float


def fire(send: Callable[[], Answer], per_second: float, seconds: float) -> list[Shot]:
    """Calls `send` at a steady rate for that long."""
    begin = time.monotonic() + 0.1

    def shoot(number: int) -> Shot:
        due = begin + number / per_second
        time.sleep(max(0.0, due - time.monotonic()))
        try:
            status = send().status
        except (OSError, HTTPException):
            status = None
        return Shot(status, time.monotonic() - due)

    with ThreadPoolExecutor(CALLERS) as pool:
        return list(pool.map(shoot, range(round(per_second * seconds))))


def median(shots: list[Shot]) -> float:
    return statistics.median(shot.seconds for shot in shots)


def longest(shots: list[Shot]) -> float:
    return max(shot.seconds for shot in shots)


def summary(name: str, shots: list[Shot]) -> str:
    times = sorted(1000 * shot.seconds for shot in shots)
    late = times[round(0.99 * (len(times) - 1))]
    failed = sum(shot.status is None for shot in shots)
    return (
        f"{name}: {len(shots)} requests, {failed} failed in transport, "
        f"median {1000 * median(shots):.1f} ms, 99th percentile {late:.1f} ms, "
        f"longest {times[-1]:.1f} ms"
    )
