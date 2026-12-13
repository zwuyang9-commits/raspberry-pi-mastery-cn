"""Keep a bounded envelope of environmental readings for offline charts."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from .sensors import Reading


@dataclass(frozen=True)
class Envelope:
    start: datetime
    end: datetime
    count: int
    low: Reading
    high: Reading
    average: Reading
    gaps: int

    def combine(self, other: Envelope) -> Envelope:
        """Merge two consecutive ranges, preserving spikes and gap counts."""
        count = self.count + other.count
        a, b = self.average, other.average
        weight = other.count / count
        return Envelope(
            start=self.start,
            end=other.end,
            count=count,
            low=Reading(
                min(self.low.temperature_c, other.low.temperature_c),
                min(self.low.humidity_pct, other.low.humidity_pct),
            ),
            high=Reading(
                max(self.high.temperature_c, other.high.temperature_c),
                max(self.high.humidity_pct, other.high.humidity_pct),
            ),
            average=Reading(
                a.temperature_c + (b.temperature_c - a.temperature_c) * weight,
                a.humidity_pct + (b.humidity_pct - a.humidity_pct) * weight,
            ),
            gaps=self.gaps + other.gaps,
        )


class Trend:
    """Double the samples per bucket when the chart runs out of horizontal space."""

    def __init__(self, capacity: int = 480) -> None:
        if (
            not isinstance(capacity, int)
            or isinstance(capacity, bool)
            or not 2 <= capacity <= 2048
            or capacity % 2
        ):
            raise ValueError("capacity must be even and between 2 and 2048")
        self.capacity = capacity
        self._width = 1
        self._buckets: list[Envelope] = []

    @property
    def buckets(self) -> tuple[Envelope, ...]:
        return tuple(self._buckets)

    def append(self, stamp: datetime, reading: Reading, gap: bool) -> None:
        if self._buckets and stamp <= self._buckets[-1].end:
            raise ValueError("trend samples must be chronological")
        sample = Envelope(stamp, stamp, 1, reading, reading, reading, int(gap))
        if self._buckets and self._buckets[-1].count < self._width:
            self._buckets[-1] = self._buckets[-1].combine(sample)
            return
        if len(self._buckets) == self.capacity:
            self._buckets = [
                self._buckets[i].combine(self._buckets[i + 1])
                for i in range(0, self.capacity, 2)
            ]
            self._width *= 2
        self._buckets.append(sample)
