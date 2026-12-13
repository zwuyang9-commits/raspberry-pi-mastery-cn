import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from scripts import run_safe_demos as demos
from scripts.run_safe_demos import _write_summary, live_log


class DemoOutputTests(unittest.TestCase):
    def test_interrupted_write_preserves_previous_snapshot(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            previous = {"complete": False, "steps": [{"name": "energy-plan"}]}
            _write_summary(output, previous)
            with (
                patch.object(Path, "replace", side_effect=KeyboardInterrupt),
                self.assertRaises(KeyboardInterrupt),
            ):
                _write_summary(output, {"complete": True})
            snapshot = output / "summary.json"
            self.assertEqual(json.loads(snapshot.read_text(encoding="utf-8")), previous)
            self.assertEqual(list(output.iterdir()), [snapshot])

    def test_eof_during_shutdown_does_not_drop_last_bytes(self):
        # Force the first read to return stale EOF just after shutdown starts.
        from threading import Event

        started, released = Event(), Event()
        reader = io.BytesIO("完成\n".encode())
        original_read = reader.read

        def read(size):
            if not started.is_set():
                started.set()
                released.wait(3)
                return b""
            return original_read(size)

        reader.read = read
        captured = io.StringIO()
        with (
            patch.object(Path, "open", return_value=reader),
            redirect_stdout(captured),
            patch("scripts.run_safe_demos.threading.Thread.join", new=join_after_release(released)),
            live_log(Path("demo.log")),
        ):
            self.assertTrue(started.wait(3))
        self.assertEqual(captured.getvalue(), "完成\n")


def join_after_release(event):
    from threading import Thread

    original_join = Thread.join

    def join(worker):
        event.set()
        original_join(worker)

    return join


class DemoRecoveryTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.path = self.root / "summary.json"
        self.output = self.root / "retry"
        self.summary = {
            "schema_version": 1,
            "mode": "simulated",
            "planned_steps": ["energy-plan", "operations", "audit-summary"],
            "complete": False,
            "ok": False,
            "steps": [
                {"name": "energy-plan", "status": "passed", "duration_seconds": 1, "exit_code": 0},
                {
                    "name": "operations",
                    "status": "timeout",
                    "duration_seconds": 3,
                    "exit_code": None,
                },
            ],
        }
        self.save()

    def save(self):
        self.path.write_text(json.dumps(self.summary), encoding="utf-8")

    def cli(self, *args):
        console = io.StringIO()
        with (
            patch.object(sys, "argv", ["demo", *map(str, args)]),
            redirect_stdout(console),
            redirect_stderr(console),
        ):
            status = demos.main()
        return status, console.getvalue()

    def test_preview_includes_pending_and_timeout(self):
        status, text = self.cli("--retry", self.root, "--dry-run", "--output", self.output)
        self.assertEqual(status, 0)
        self.assertNotIn("energy-plan", text)
        self.assertLess(text.index("operations"), text.index("audit-summary"))
        self.assertIn("60s", text)
        self.assertFalse(self.output.exists())

    def test_retry_rebuilds_audit_dependency(self):
        self.summary["steps"][1].update(status="passed", exit_code=0)
        self.save()
        original = self.path.read_bytes()
        completed = demos.subprocess.CompletedProcess([], 0)
        with patch.object(demos.subprocess, "run", return_value=completed):
            status, _ = self.cli("--retry", self.path, "--output", self.output)
        self.assertEqual(status, 0)
        self.assertEqual(self.path.read_bytes(), original)
        result = demos.read_summary(self.output)
        self.assertEqual(result["planned_steps"], ["operations", "audit-summary"])
        self.assertTrue(result["ok"])

    def test_success_and_interrupted_final_snapshot(self):
        self.summary["planned_steps"] = ["energy-plan"]
        self.summary["steps"] = self.summary["steps"][:1]
        self.assertEqual(demos.retry_steps(self.summary), ["energy-plan"])
        self.summary.update(complete=True, ok=True)
        self.save()
        status, text = self.cli("--retry", self.root, "--output", self.output)
        self.assertEqual(status, 0)
        self.assertIn("Nothing to retry", text)
        self.assertFalse(self.output.exists())

    def test_reports_and_comparison(self):
        status, text = self.cli("--report", self.root)
        self.assertEqual(status, 0)
        self.assertIn("INCOMPLETE", text)
        self.assertIn("pending=1", text)
        _, markdown = self.cli("--report", self.path, "--markdown")
        self.assertIn("| audit-summary | pending |", markdown)
        self.output.mkdir()
        self.summary["steps"][0]["duration_seconds"] = 0.5
        self.summary["steps"][1].update(status="failed", exit_code=1)
        self.summary["planned_steps"].pop()
        self.summary["complete"] = True
        demos._write_summary(self.output, self.summary)
        status, text = self.cli("--compare", self.root, self.output)
        self.assertEqual(status, 0)
        for word in ("-0.500", "absent", "failed", "timeout"):
            self.assertIn(word, text)
        self.assertEqual(demos.retry_steps(demos.read_summary(self.output)), ["operations"])

    def test_invalid_snapshots_cannot_start_demos(self):
        for changes in (
            {"schema_version": True},
            {"mode": "hardware"},
            {"planned_steps": ["audit-summary"]},
            {"planned_steps": ["operations", "operations"]},
            {"planned_steps": ["unknown"]},
            {"complete": True},
            {"ok": True},
            {"steps": [None]},
            {"steps": [dict(self.summary["steps"][0], duration_seconds=float("nan"))]},
            {"steps": [dict(self.summary["steps"][0], exit_code=1)]},
        ):
            with self.subTest(changes=changes):
                demos._write_summary(self.root, {**self.summary, **changes})
                self.assertEqual(self.cli("--retry", self.root, "--output", self.output)[0], 1)
                self.assertFalse(self.output.exists())

    def test_malformed_and_oversized_input(self):
        for raw in (b"{", b"[]" + b" " * demos.MAX_SUMMARY_BYTES, b"\xff"):
            self.path.write_bytes(raw)
            self.assertEqual(self.cli("--report", self.path)[0], 1)
