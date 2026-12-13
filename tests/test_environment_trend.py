import statistics
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from rpi_mastery.environment_history import HistoryOptions, analyze_history
from rpi_mastery.environment_trend import Trend
from rpi_mastery.sensors import Reading


class TrendTests(unittest.TestCase):
    def test_capacity_edges_keep_every_extreme_and_gap(self):
        start = datetime(2026, 1, 1, tzinfo=timezone.utc)
        for capacity in (2, 6, 480):
            trend = Trend(capacity)
            values = []
            for index in range(5003):
                value = 150 if index == 33 else index % 20 - 10
                values.append(value)
                stamp = start + timedelta(seconds=index)
                trend.append(stamp, Reading(value, index % 101), index in (50, 51, 1024))
                self.assertLessEqual(len(trend.buckets), capacity)
            buckets = trend.buckets
            self.assertEqual(sum(bucket.gaps for bucket in buckets), 3)
            self.assertEqual(max(bucket.high.temperature_c for bucket in buckets), 150)
            self.assertEqual(min(bucket.low.humidity_pct for bucket in buckets), 0)
            self.assertEqual(max(bucket.high.humidity_pct for bucket in buckets), 100)
            offset = 0
            for bucket in buckets:
                end = offset + bucket.count
                group = values[offset:end]
                self.assertEqual(bucket.start, start + timedelta(seconds=offset))
                self.assertEqual(bucket.end, start + timedelta(seconds=end - 1))
                self.assertEqual(bucket.low.temperature_c, min(group))
                self.assertEqual(bucket.high.temperature_c, max(group))
                self.assertAlmostEqual(bucket.average.temperature_c, statistics.mean(group))
                offset = end
            self.assertEqual(offset, len(values))

    def test_reject_invalid_capacity_and_unordered_data(self):
        for size in (0, 1, 3, 5.0, False, 2050):
            with self.subTest(size=size), self.assertRaises(ValueError):
                Trend(size)
        trend = Trend()
        now = datetime.now(timezone.utc)
        trend.append(now, Reading(0, 0), False)
        with self.assertRaises(ValueError):
            trend.append(now, Reading(0, 0), False)

    def test_only_accepted_samples_appear_in_trend(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "samples.csv"
            path.write_text(
                "timestamp_utc,temperature_c,humidity_pct\n"
                "2026-01-01T00:00:00Z,10,20\n"
                "2026-01-01T00:00:05Z,1,200\n"
                "2026-01-01T00:00:10Z,30,40\n",
                encoding="utf-8",
            )
            trend = Trend()
            options = HistoryOptions(gap_seconds=6)
            result = analyze_history(path, options, trend=trend)
            self.assertEqual(result, analyze_history(path, options))
            self.assertEqual(len(trend.buckets), 2)
            self.assertEqual(trend.buckets[-1].gaps, 1)
            with self.assertRaises(ValueError):
                analyze_history(path, options, trend=trend)
