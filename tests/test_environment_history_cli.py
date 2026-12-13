import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROGRAM = ROOT / "projects/11_environment_history/main.py"
STATION = ROOT / "projects/02_environment_station/main.py"


class HistoryCliTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.csv = Path(directory.name) / "samples.csv"
        self.csv.write_text(
            "timestamp_utc,temperature_c,humidity_pct\n"
            "2026-10-10T01:00:00Z,10,40\n"
            "2026-10-10T01:00:30Z,20,60\n"
            "invalid,20,60\n",
            encoding="utf-8",
        )

    def command(self, *args):
        return subprocess.run(
            [sys.executable, *args],
            env=dict(os.environ, PYTHONPATH=str(ROOT / "src"), PYTHONIOENCODING="utf-8"),
            cwd=self.csv.parent,
            capture_output=True,
            encoding="utf-8",
            timeout=15,
            check=False,
        )

    def test_station_round_trip(self):
        output = self.csv.with_name("station.csv")
        result = self.command(
            STATION, "--sensor", "simulated", "--samples", "4", "--interval", "0.01",
            "--output", output,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        checked = self.command(PROGRAM, output, "--json", "--check")
        self.assertEqual(checked.returncode, 0, checked.stderr)
        self.assertEqual(json.loads(checked.stdout)["accepted"], 4)

    def test_quality_exit_code_preserves_full_report(self):
        result = self.command(PROGRAM, self.csv, "--gap-seconds", "20", "--check")
        self.assertEqual(result.returncode, 3)
        for word in ("第 4 行", "平均 15.000°C", "最长间断：30 秒", "时间格式错误"):
            self.assertIn(word, result.stdout)
        self.assertEqual(result.stderr, "")
        result = self.command(PROGRAM, self.csv, "--json", "--examples", "0")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(json.loads(result.stdout)["examples"], [])

    def test_empty_window(self):
        result = self.command(PROGRAM, self.csv, "--end", "2020-01-01T00:00:00Z", "--check")
        self.assertEqual(result.returncode, 3)
        self.assertIn("没有有效样本", result.stdout)

    def test_errors_do_not_pollute_stdout(self):
        for args in (
            (self.csv, "--strict"),
            (self.csv, "--gap-seconds", "nan"),
            (self.csv, "--start", "2026-12-01"),
            (self.csv.with_name("missing.csv"),),
        ):
            with self.subTest(args=args):
                result = self.command(PROGRAM, *args, "--json")
                self.assertEqual(result.returncode, 1)
                self.assertEqual(result.stdout, "")
                self.assertIn("无法分析", result.stderr)
                self.assertNotIn("Traceback", result.stderr)

    def test_html_output_is_self_contained(self):
        result = self.command(PROGRAM, self.csv, "--html")
        self.assertEqual(result.returncode, 0)
        self.assertTrue(result.stdout.startswith("<!doctype html>"))
        self.assertEqual(result.stdout.count("<svg"), 2)
        self.assertNotIn("<script", result.stdout)
        self.assertNotIn("src=", result.stdout)
        self.assertIn("未设置", result.stdout)
        self.assertEqual(self.command(PROGRAM, self.csv, "--html", "--json").returncode, 2)
