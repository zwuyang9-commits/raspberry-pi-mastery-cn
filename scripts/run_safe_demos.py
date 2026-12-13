"""Run bounded, simulated feature demos with isolated logs and a JSON summary."""

from __future__ import annotations

import argparse
import codecs
import json
import math
import os
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def demo_commands(data: Path) -> list[tuple[str, list[str]]]:
    return [
        ("led-simulated", ["projects/01_led_breathing/main.py", "--simulate", "--cycles", "1"]),
        (
            "environment-simulated",
            [
                "projects/02_environment_station/main.py",
                "--sensor",
                "simulated",
                "--samples",
                "3",
                "--interval",
                "0.5",
                "--output",
                str(data / "environment.csv"),
            ],
        ),
        ("home-hub-simulated", ["projects/05_resilient_home_hub/main.py", "--simulate"]),
        ("energy-plan", ["projects/06_local_energy_scheduler/main.py"]),
        (
            "operations",
            [
                "projects/07_local_operations_console/main.py",
                "--audit-log",
                str(data / "audit.jsonl"),
                "--json",
            ],
        ),
        (
            "audit-summary",
            ["projects/09_local_audit_explorer/main.py", str(data / "audit.jsonl"), "--summary"],
        ),
    ]


def select_commands(data: Path, steps: list[str] | None = None) -> list[tuple[str, list[str]]]:
    commands = demo_commands(data)
    if steps is None:
        return commands
    names = {name for name, _ in commands}
    if not steps or any(step not in names for step in steps):
        raise ValueError("select at least one valid demo name")
    selected = set(steps)
    if "audit-summary" in selected:
        selected.add("operations")  # Produce the isolated audit input first.
    return [(name, command) for name, command in commands if name in selected]


@contextmanager
def live_log(path: Path):
    """Tail bytes incrementally, including UTF-8 characters split across writes."""
    done = threading.Event()

    def display():
        decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        with path.open("rb") as reader:
            while True:
                # Only trust EOF if the writer had already finished before this read.
                finished = done.is_set()
                chunk = reader.read(8192)
                if chunk:
                    print(decoder.decode(chunk), end="", flush=True)
                elif finished:
                    print(decoder.decode(b"", final=True), end="", flush=True)
                    return
                else:
                    done.wait(0.05)

    worker = threading.Thread(target=display, name="demo-live-log", daemon=True)
    worker.start()
    try:
        yield
    finally:
        done.set()
        worker.join()


def _write_summary(output: Path, summary: dict) -> None:
    """Publish a complete snapshot while keeping the previous one readable."""
    pending = output / ".summary.json.tmp"
    try:
        pending.write_text(json.dumps(summary, indent=2), encoding="utf-8")
        pending.replace(output / "summary.json")
    finally:
        pending.unlink(missing_ok=True)


def run_demos(output: Path, timeout: float = 30, steps: list[str] | None = None) -> dict:
    if not math.isfinite(timeout) or timeout <= 0 or timeout > 300:
        raise ValueError("timeout must be finite and between 0 (exclusive) and 300 seconds")
    output = output.resolve()
    commands = select_commands(output, steps)
    # Never overwrite a previous run or user data.
    output.mkdir(parents=True, exist_ok=False)
    env = dict(
        os.environ, PYTHONPATH=str(ROOT / "src"), PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1"
    )
    results = []
    summary = {
        "schema_version": 1,
        "complete": False,
        "ok": False,
        "mode": "simulated",
        "planned_steps": [name for name, _ in commands],
        "steps": results,
    }
    _write_summary(output, summary)
    for name, arguments in commands:
        print(f"\n>>> RUNNING {name} (simulated hardware)", flush=True)
        started = time.monotonic()
        log = output / f"{name}.log"
        status = "failed"
        code = None
        with log.open("w", encoding="utf-8", buffering=1) as stream, live_log(log):
            try:
                completed = subprocess.run(
                    [sys.executable, str(ROOT / arguments[0]), *arguments[1:]],
                    cwd=output,
                    env=env,
                    stdout=stream,
                    stderr=subprocess.STDOUT,
                    timeout=timeout,
                    check=False,
                )
                code = completed.returncode
                status = "passed" if code == 0 else "failed"
            except subprocess.TimeoutExpired:
                status = "timeout"
            except OSError as error:
                stream.write(f"Launch failed: {error}\n")
        entry = {
            "name": name,
            "status": status,
            "exit_code": code,
            "duration_seconds": round(time.monotonic() - started, 3),
            "log": log.name,
        }
        results.append(entry)
        _write_summary(output, summary)
        print(f"<<< {name}: {status.upper()}", flush=True)
    summary.update(complete=True, ok=all(step["status"] == "passed" for step in results))
    _write_summary(output, summary)
    return summary


MAX_SUMMARY_BYTES = 1024 * 1024


def read_summary(source: Path) -> dict:
    """Read one bounded snapshot. Never execute commands or open log paths from JSON."""
    path = source / "summary.json" if source.is_dir() else source
    if not path.is_file():
        raise ValueError(f"summary file not found: {path}")
    with path.open("rb") as stream:
        raw = stream.read(MAX_SUMMARY_BYTES + 1)
    if len(raw) > MAX_SUMMARY_BYTES:
        raise ValueError("summary exceeds 1 MiB")
    try:
        summary = json.loads(raw.decode("utf-8"))
    except (ValueError, RecursionError) as error:
        raise ValueError(f"cannot decode summary: {path}") from error
    if not isinstance(summary, dict) or summary.get("mode") != "simulated":
        raise ValueError("expected a simulated demo summary")
    version = summary.get("schema_version")
    if not isinstance(version, int) or isinstance(version, bool) or version != 1:
        raise ValueError("unsupported summary schema")
    planned = summary.get("planned_steps")
    if not isinstance(planned, list) or not all(isinstance(name, str) for name in planned):
        raise ValueError("invalid planned_steps")
    expected = [name for name, _ in select_commands(ROOT, planned)]
    if planned != expected:
        raise ValueError("invalid demo order, duplicate step or missing dependency")
    entries = summary.get("steps")
    if not isinstance(entries, list) or len(entries) > len(planned):
        raise ValueError("invalid steps")
    for index, entry in enumerate(entries):
        validate_entry(entry, planned[index])
    complete = summary.get("complete")
    if not isinstance(complete, bool) or (complete and len(entries) != len(planned)):
        raise ValueError("inconsistent completion state")
    success = complete and all(entry["status"] == "passed" for entry in entries)
    if summary.get("ok") is not success:
        raise ValueError("inconsistent success state")
    return summary


def validate_entry(entry: dict, expected: str) -> None:
    if not isinstance(entry, dict) or entry.get("name") != expected:
        raise ValueError(f"expected a result for {expected}")
    status = entry.get("status")
    if status not in ("passed", "failed", "timeout"):
        raise ValueError(f"invalid status for {expected}")
    seconds = entry.get("duration_seconds")
    if (
        not isinstance(seconds, (int, float))
        or isinstance(seconds, bool)
        or not 0 <= seconds <= sys.float_info.max
    ):
        raise ValueError(f"invalid duration for {expected}")
    code = entry.get("exit_code")
    if code is not None and (not isinstance(code, int) or isinstance(code, bool)):
        raise ValueError(f"invalid exit code for {expected}")
    if (status == "passed") != (code == 0) or (status == "timeout" and code is not None):
        raise ValueError(f"exit code disagrees with status for {expected}")


def retry_steps(summary: dict) -> list[str]:
    """Retry failures and the unrecorded suffix of an interrupted run."""
    passed = {entry["name"] for entry in summary["steps"] if entry["status"] == "passed"}
    planned = summary["planned_steps"]
    if not summary["complete"] and len(passed) == len(planned):
        # The final success snapshot was never committed. Revalidate the whole plan.
        return list(planned)
    return [name for name in planned if name not in passed]


def result_map(summary: dict) -> dict[str, dict]:
    return {entry["name"]: entry for entry in summary["steps"]}


def report_rows(summary: dict) -> list[dict]:
    results = result_map(summary)
    rows = []
    for name in summary["planned_steps"]:
        entry = results.get(name, {})
        rows.append(
            {
                "name": name,
                "status": entry.get("status", "pending"),
                "duration_seconds": entry.get("duration_seconds"),
                "exit_code": entry.get("exit_code"),
            }
        )
    return rows


def render_report(summary: dict) -> str:
    """Show pending work explicitly even when no subprocess has finished."""
    rows = report_rows(summary)
    state = "PASSED" if summary["ok"] else "FAILED"
    if not summary["complete"]:
        state = "INCOMPLETE"
    lines = [
        f"Demo report: {state}",
        f"{'Step':<26} {'Status':<10} {'Seconds':>10} {'Exit':>6}",
    ]
    for row in rows:
        seconds = row["duration_seconds"]
        elapsed = "-" if seconds is None else f"{seconds:.3f}"
        code = row["exit_code"]
        exit_text = "-" if code is None else str(code)
        lines.append(f"{row['name']:<26} {row['status']:<10} {elapsed:>10} {exit_text:>6}")
    counts = [
        f"{status}={sum(row['status'] == status for row in rows)}"
        for status in ("passed", "failed", "timeout", "pending")
    ]
    lines.append("  ".join(counts))
    retry = retry_steps(summary)
    if retry:
        lines.append("Retry plan: " + ", ".join(name for name, _ in select_commands(ROOT, retry)))
    return "\n".join(lines)


def markdown_report(summary: dict) -> str:
    """Produce a portable table for project notes without embedding raw log data."""
    state = "passed" if summary["ok"] else "failed"
    if not summary["complete"]:
        state = "incomplete"
    lines = [
        f"## Simulated demo results ({state})",
        "",
        "| Step | Status | Seconds | Exit code |",
        "| --- | --- | ---: | ---: |",
    ]
    for row in report_rows(summary):
        seconds = row["duration_seconds"]
        elapsed = "-" if seconds is None else f"{seconds:.3f}"
        code = row["exit_code"]
        exit_text = "-" if code is None else str(code)
        lines.append(f"| {row['name']} | {row['status']} | {elapsed} | {exit_text} |")
    lines.extend(["", "Simulated hardware only. No physical device validation."])
    return "\n".join(lines)


def compare_runs(before: dict, after: dict) -> str:
    """Compare like-for-like successes only. Missing steps are not failures."""
    old = {row["name"]: row for row in report_rows(before)}
    new = {row["name"]: row for row in report_rows(after)}
    lines = [f"{'Step':<26} {'Before':<10} {'After':<10} {'Delta (s)':>10}"]
    for name, _ in demo_commands(ROOT):
        if name not in old and name not in new:
            continue
        left = old.get(name, {})
        right = new.get(name, {})
        previous = left.get("status", "absent")
        current = right.get("status", "absent")
        delta = "-"
        if previous == current == "passed":
            difference = right["duration_seconds"] - left["duration_seconds"]
            delta = f"{difference:+.3f}"
        lines.append(f"{name:<26} {previous:<10} {current:<10} {delta:>10}")
    return "\n".join(lines)


def show_plan(steps: list[str] | None, timeout: float) -> None:
    commands = select_commands(ROOT, steps)
    print(f"Simulated steps: {len(commands)}; timeout per step: {timeout:g}s")
    for index, (name, arguments) in enumerate(commands, start=1):
        print(f"{index}. {name} ({arguments[0]})")
    print(f"Sum of step timeouts: {len(commands) * timeout:g}s (excludes startup and logging)")


def parse_options() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output", type=Path, help="new directory only; defaults to isolated temp data"
    )
    parser.add_argument("--timeout", type=float, help="per-demo seconds, default 30, maximum 300")
    parser.add_argument(
        "--dry-run", action="store_true", help="preview the resolved plan without writing files"
    )
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument(
        "--list", action="store_true", help="list demos without running or writing"
    )
    selection.add_argument(
        "--step",
        action="append",
        choices=[name for name, _ in demo_commands(ROOT)],
        help="run selected demos; repeatable; audit includes operations",
    )
    selection.add_argument(
        "--retry", type=Path, metavar="RUN", help="retry failed, timed-out and pending demos"
    )
    selection.add_argument(
        "--report", type=Path, metavar="RUN", help="read a run directory or summary.json"
    )
    selection.add_argument(
        "--compare",
        type=Path,
        nargs=2,
        metavar=("BEFORE", "AFTER"),
        help="compare two saved runs without executing any demos",
    )
    parser.add_argument(
        "--markdown", action="store_true", help="format --report as a Markdown table"
    )
    args = parser.parse_args()
    if args.markdown and not args.report:
        parser.error("--markdown requires --report")
    execution_options = args.dry_run or args.output or args.timeout is not None
    if (args.report or args.compare) and execution_options:
        parser.error("report and compare do not accept execution options")
    if args.timeout is None:
        args.timeout = 30
    if not math.isfinite(args.timeout) or not 0 < args.timeout <= 300:
        parser.error("timeout must be finite and between 0 (exclusive) and 300 seconds")
    return args


def execute(args: argparse.Namespace) -> int:
    if args.list:
        for name, _ in demo_commands(ROOT):
            print(name)
        return 0
    if args.report:
        render = markdown_report if args.markdown else render_report
        print(render(read_summary(args.report)))
        return 0
    if args.compare:
        before, after = args.compare
        print(compare_runs(read_summary(before), read_summary(after)))
        return 0
    steps = args.step
    if args.retry:
        steps = retry_steps(read_summary(args.retry))
        if not steps:
            print("All planned steps already passed. Nothing to retry.")
            return 0
    if args.dry_run:
        show_plan(steps, args.timeout)
        return 0
    output = args.output or Path(tempfile.mkdtemp(prefix="rpi-demos-")) / "run"
    print(f"Results: {output.resolve()}", flush=True)
    summary = run_demos(output, args.timeout, steps)
    print(f"FINISHED: {'PASSED' if summary['ok'] else 'FAILED'}", flush=True)
    return 0 if summary["ok"] else 1


def main() -> int:
    try:
        return execute(parse_options())
    except (OSError, ValueError) as error:
        print(f"Cannot run demos: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Interrupted; no successful completion is claimed.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
