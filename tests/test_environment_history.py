import json
import statistics
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from rpi_mastery.environment_history import (
    HEADER,
    HistoryOptions,
    analyze_history,
    parse_timestamp,
)


class HistoryTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "history.csv"

    def analyze(self, lines, **options):
        contents = ",".join(HEADER) + "\n" + "\n".join(lines)
        self.path.write_text(contents, encoding="utf-8-sig")
        original = self.path.read_bytes()
        result = analyze_history(self.path, HistoryOptions(**options))
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(
            result["rows"],
            result["accepted"] + result["outside_window"] + sum(result["rejected"].values()),
        )
        json.dumps(result, allow_nan=False)
        return result

    def test_summary_is_finite_for_empty_and_single_reading(self):
        empty = self.analyze([])
        for key in ("first_utc", "last_utc", "temperature_c", "humidity_pct", "interval_seconds"):
            self.assertIsNone(empty[key])
        one = self.analyze(["2026-03-01T10:00:00+03:00,-100,100"])
        self.assertEqual(one["first_utc"], "2026-03-01T07:00:00+00:00")
        self.assertEqual(one["temperature_c"]["stddev"], 0)
        self.assertIsNone(one["interval_seconds"])

    def test_compare_online_statistics_with_reference(self):
        start = datetime(2026, 12, 1, tzinfo=timezone.utc)
        values = [i % 43 - 20 for i in range(5000)]
        result = self.analyze(
            [
                f"{(start + timedelta(seconds=i)).isoformat()},{value},30"
                for i, value in enumerate(values)
            ],
            gap_seconds=1,
        )
        temp = result["temperature_c"]
        self.assertAlmostEqual(temp["mean"], statistics.mean(values))
        self.assertAlmostEqual(temp["stddev"], statistics.pstdev(values))
        self.assertEqual((temp["min"], temp["max"]), (min(values), max(values)))
        self.assertEqual(result["gap_count"], 0)

    def test_rejections_do_not_advance_last_valid_timestamp(self):
        result = self.analyze(
            [
                "2026-12-01T00:00:00Z,20,45",
                "2026-12-01T03:00:00+03:00,21,45",
                "2026-11-30T23:59:59Z,20,45",
                "2026-12-01T00:00:05Z,nan,50",
                "2026-12-01T00:00:06Z,25,101",
                "2026-12-01T00:00:07,20,45",
                "short,row",
                "2026-12-01T00:00:10Z,22,55",
                "2026-12-01T00:00:30Z,23,55",
                "2026-12-01T00:00:36Z,24,55",
            ],
            example_limit=2,
            gap_seconds=5,
        )
        self.assertEqual(result["gap_count"], 3)
        self.assertEqual(result["longest_gap"]["seconds"], 20)
        self.assertEqual(result["interval_seconds"]["mean"], 12)
        self.assertEqual(
            result["rejected"],
            {"duplicate": 1, "out_of_order": 1, "reading": 2, "timestamp": 1, "column_count": 1},
        )
        self.assertEqual([item["line"] for item in result["examples"]], [3, 4])

    def test_half_open_window_and_timezone_conversion(self):
        result = self.analyze(
            [
                "2026-11-30T23:59:59Z,1,1",
                "2026-12-01T00:00:00Z,2,2",
                "2026-12-01T00:00:01Z,3,3",
            ],
            start=parse_timestamp("2026-12-01T03:00:00+03:00"),
            end=parse_timestamp("2026-12-01T00:00:01Z"),
        )
        self.assertEqual(result["outside_window"], 2)
        self.assertEqual(result["temperature_c"]["mean"], 2)

    def test_corruption_and_strict_mode(self):
        for content in ("", "a,b,c", ",".join(HEADER) + '\n"unfinished'):
            self.path.write_text(content, encoding="utf-8")
            with self.assertRaises(ValueError):
                analyze_history(self.path)
        with self.assertRaisesRegex(ValueError, "line 2: timestamp"):
            self.analyze(["unknown,1,1"], strict=True)

    def test_invalid_options(self):
        start = parse_timestamp("2026-01-01T00:00:00Z")
        with self.assertRaises(TypeError):
            HistoryOptions(strict=1)
        for options in (
            {"gap_seconds": True},
            {"gap_seconds": 0},
            {"gap_seconds": float("inf")},
            {"gap_seconds": float("nan")},
            {"example_limit": -1},
            {"example_limit": 101},
            {"example_limit": 1.5},
            {"start": datetime(2026, 1, 1)},
            {"start": start, "end": start},
        ):
            with self.subTest(options=options), self.assertRaises(ValueError):
                HistoryOptions(**options)
