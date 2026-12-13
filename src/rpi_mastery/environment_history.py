"""Read the environment station CSV without loading the complete history into RAM."""

from __future__ import annotations

import csv
import math
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from .environment_trend import Trend
from .sensors import Reading

HEADER = ["timestamp_utc", "temperature_c", "humidity_pct"]


def parse_timestamp(value: str) -> datetime:
    """Require an explicit offset and normalize timestamps to UTC on Python 3.10+."""
    try:
        stamp = datetime.fromisoformat(value[:-1] + "+00:00" if value.endswith("Z") else value)
        if stamp.tzinfo is None:
            raise ValueError("timezone missing")
        return stamp.astimezone(timezone.utc)
    except (ValueError, OverflowError) as error:
        raise ValueError("expected an ISO 8601 timestamp with timezone") from error


@dataclass(frozen=True)
class HistoryOptions:
    start: datetime | None = None
    end: datetime | None = None
    gap_seconds: float | None = None
    strict: bool = False
    example_limit: int = 5

    def __post_init__(self) -> None:
        for bound in (self.start, self.end):
            if bound is not None and (not isinstance(bound, datetime) or bound.utcoffset() is None):
                raise ValueError("time bounds require a timezone")
        if self.start and self.end and self.start >= self.end:
            raise ValueError("start must precede end")
        gap = self.gap_seconds
        if gap is not None and (
            isinstance(gap, bool)
            or not isinstance(gap, (int, float))
            or not 0 < gap <= 1e12
        ):
            raise ValueError("gap_seconds must be positive and at most 1e12")
        limit = self.example_limit
        if isinstance(limit, bool) or not isinstance(limit, int) or not 0 <= limit <= 100:
            raise ValueError("example_limit must be an integer from 0 to 100")
        if not isinstance(self.strict, bool):
            raise TypeError("strict must be a boolean")


@dataclass
class Statistics:
    """Online mean and population variance using Welford's recurrence."""

    count: int = 0
    minimum: float = math.inf
    maximum: float = -math.inf
    mean: float = 0.0
    m2: float = 0.0

    def add(self, number: float) -> None:
        self.count += 1
        self.minimum = min(self.minimum, number)
        self.maximum = max(self.maximum, number)
        delta = number - self.mean
        self.mean += delta / self.count
        self.m2 += delta * (number - self.mean)

    def summary(self) -> dict | None:
        if not self.count:
            return None
        return {
            "min": self.minimum,
            "max": self.maximum,
            "mean": self.mean,
            "stddev": math.sqrt(max(0.0, self.m2 / self.count)),
        }


@dataclass
class History:
    options: HistoryOptions
    trend: Trend | None = None
    rows: int = 0
    outside_window: int = 0
    first: datetime | None = None
    last: datetime | None = None
    temperature: Statistics = field(default_factory=Statistics)
    humidity: Statistics = field(default_factory=Statistics)
    intervals: Statistics = field(default_factory=Statistics)
    rejected: Counter[str] = field(default_factory=Counter)
    examples: list[dict] = field(default_factory=list)
    gaps: int = 0
    longest_gap: dict | None = None

    def reject(self, line: int, reason: str) -> None:
        if self.options.strict:
            raise ValueError(f"line {line}: {reason}")
        self.rejected[reason] += 1
        if len(self.examples) < self.options.example_limit:
            self.examples.append({"line": line, "reason": reason})

    def consume(self, line: int, row: list[str]) -> None:
        self.rows += 1
        if len(row) != 3:
            self.reject(line, "column_count")
            return
        try:
            stamp = parse_timestamp(row[0])
        except ValueError:
            self.reject(line, "timestamp")
            return
        if (self.options.start and stamp < self.options.start) or (
            self.options.end and stamp >= self.options.end
        ):
            self.outside_window += 1
            return
        try:
            reading = Reading(float(row[1]), float(row[2]))
        except ValueError:
            self.reject(line, "reading")
            return
        gap = False
        if self.last is not None:
            if stamp <= self.last:
                self.reject(line, "duplicate" if stamp == self.last else "out_of_order")
                return
            seconds = (stamp - self.last).total_seconds()
            self.intervals.add(seconds)
            if self.options.gap_seconds is not None and seconds > self.options.gap_seconds:
                gap = True
                self.gaps += 1
                if self.longest_gap is None or seconds > self.longest_gap["seconds"]:
                    self.longest_gap = {
                        "start": self.last.isoformat(),
                        "end": stamp.isoformat(),
                        "seconds": seconds,
                    }
        if self.trend is not None:
            self.trend.append(stamp, reading, gap)
        self.first = self.first or stamp
        self.last = stamp
        self.temperature.add(reading.temperature_c)
        self.humidity.add(reading.humidity_pct)

    def summary(self) -> dict:
        return {
            "schema_version": 1,
            "rows": self.rows,
            "accepted": self.temperature.count,
            "outside_window": self.outside_window,
            "rejected": dict(self.rejected),
            "examples": self.examples,
            "first_utc": self.first.isoformat() if self.first else None,
            "last_utc": self.last.isoformat() if self.last else None,
            "temperature_c": self.temperature.summary(),
            "humidity_pct": self.humidity.summary(),
            "interval_seconds": self.intervals.summary(),
            "gap_seconds": self.options.gap_seconds,
            "gap_count": self.gaps,
            "longest_gap": self.longest_gap,
        }


def analyze_history(
    path: Path, options: HistoryOptions | None = None, *, trend: Trend | None = None
) -> dict:
    if trend is not None and trend.buckets:
        raise ValueError("supply an empty trend for each analysis")
    history = History(options or HistoryOptions(), trend=trend)
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream, strict=True)
        try:
            if next(reader, None) != HEADER:
                raise ValueError("expected CSV header: " + ",".join(HEADER))
            for row in reader:
                history.consume(reader.line_num, row)
        except csv.Error as error:
            raise ValueError(f"invalid CSV near line {reader.line_num}") from error
    return history.summary()
