import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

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
