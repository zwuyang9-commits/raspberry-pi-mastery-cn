import re
import tempfile
import unittest
from pathlib import Path
from xml.etree import ElementTree

from rpi_mastery.environment_history import HistoryOptions, analyze_history
from rpi_mastery.environment_html import render_html
from rpi_mastery.environment_trend import Trend


class EnvironmentHtmlTests(unittest.TestCase):
    def page(self, rows, capacity=480):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "readings.csv"
            source.write_text(
                "timestamp_utc,temperature_c,humidity_pct\n" + "\n".join(rows),
                encoding="utf-8",
            )
            trend = Trend(capacity)
            report = analyze_history(source, HistoryOptions(gap_seconds=5), trend=trend)
            return render_html(report, trend, "<script>unsafe</script>")

    def test_empty_data_and_escaped_details(self):
        html = self.page([])
        self.assertIn("&lt;script&gt;", html)
        self.assertNotIn("<script", html)
        self.assertNotIn("<svg", html)

    def test_single_sample_and_constant_values(self):
        html = self.page(["2026-01-01T00:00:00Z,20,50"])
        charts = re.findall("<svg.*?</svg>", html)
        self.assertEqual(len(charts), 2)
        for chart in charts:
            root = ElementTree.fromstring(chart)
            point = root.find(".//{*}circle")
            self.assertEqual(float(point.attrib["cx"]), 474)
            self.assertAlmostEqual(float(point.attrib["cy"]), 110)
            self.assertNotIn("nan", chart.lower())

    def test_break_lines_at_gap_and_keep_time_scale(self):
        html = self.page(
            [
                "2026-01-01T00:00:00Z,15,50",
                "2026-01-01T00:00:01Z,18,55",
                "2026-01-01T00:00:10Z,20,60",
            ]
        )
        self.assertEqual(html.count('stroke-dasharray="4 4"'), 2)
        self.assertEqual(html.count('stroke-width="1.5"'), 2)
        self.assertEqual(html.count('cx="162.00"'), 2)
        self.assertIn("间断 1 次", html)

    def test_aggregated_gap_does_not_invent_continuity(self):
        html = self.page(
            [
                "2026-01-01T00:00:00Z,10,50",
                "2026-01-01T00:00:20Z,30,55",
                "2026-01-01T00:00:21Z,20,60",
            ],
            capacity=2,
        )
        self.assertIn("范围 10.000–30.000", html)
        self.assertNotIn('stroke-width="1.5"', html)
