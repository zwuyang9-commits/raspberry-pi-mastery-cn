"""只读分析项目 02 的环境站 CSV，默认输出中文摘要。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from rpi_mastery.environment_history import HistoryOptions, analyze_history, parse_timestamp
from rpi_mastery.environment_html import render_html
from rpi_mastery.environment_trend import Trend

REASONS = {
    "column_count": "列数不符",
    "timestamp": "时间格式错误",
    "reading": "读数无效",
    "duplicate": "时间重复",
    "out_of_order": "时间倒退",
}


def format_report(report: dict) -> str:
    rejected = sum(report["rejected"].values())
    overview = (
        f"共 {report['rows']} 行，采纳 {report['accepted']} 行，"
        f"窗口外 {report['outside_window']} 行，拒绝 {rejected} 行。"
    )
    lines = [overview]
    if report["accepted"]:
        lines.append(f"UTC 时间范围：{report['first_utc']} 至 {report['last_utc']}")
    else:
        lines.append("选定时间内没有有效样本。")
    for key, name, unit in (
        ("temperature_c", "温度", "°C"),
        ("humidity_pct", "相对湿度", "%"),
        ("interval_seconds", "采样间隔", " 秒"),
    ):
        stats = report[key]
        if stats is not None:
            lines.append(
                f"{name}：平均 {stats['mean']:.3f}{unit}，"
                f"范围 {stats['min']:.3f} 至 {stats['max']:.3f}{unit}，"
                f"标准差 {stats['stddev']:.3f}{unit}"
            )
    if report["gap_seconds"] is not None:
        lines.append(f"超过 {report['gap_seconds']:g} 秒的间断：{report['gap_count']} 次")
        gap = report["longest_gap"]
        if gap:
            lines.append(f"最长间断：{gap['seconds']:g} 秒，{gap['start']} 至 {gap['end']}")
    if rejected:
        lines.append("拒绝原因：" + "、".join(
            f"{REASONS[reason]} {count} 行" for reason, count in report["rejected"].items()
        ))
        for item in report["examples"]:
            lines.append(f"第 {item['line']} 行：{REASONS[item['reason']]}")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv", type=Path, help="项目 02 生成的 CSV 文件")
    parser.add_argument("--start", help="含起点，ISO 8601 时间，必须带时区")
    parser.add_argument("--end", help="不含终点，ISO 8601 时间，必须带时区")
    parser.add_argument("--gap-seconds", type=float, help="相邻有效样本间隔超过此秒数时记录")
    parser.add_argument("--examples", type=int, default=5, help="错误示例数，0 至 100")
    parser.add_argument("--strict", action="store_true", help="遇到首个无效样本即停止")
    output = parser.add_mutually_exclusive_group()
    output.add_argument("--html", action="store_true", help="向标准输出写入离线 HTML 图表")
    output.add_argument("--json", action="store_true", help="向标准输出写入 JSON")
    parser.add_argument(
        "--check", action="store_true", help="无样本、有拒绝行或有间断时返回退出码 3"
    )
    args = parser.parse_args()
    try:
        options = HistoryOptions(
            start=parse_timestamp(args.start) if args.start is not None else None,
            end=parse_timestamp(args.end) if args.end is not None else None,
            gap_seconds=args.gap_seconds,
            strict=args.strict,
            example_limit=args.examples,
        )
        trend = Trend() if args.html else None
        report = analyze_history(args.csv, options, trend=trend)
    except (ValueError, OSError) as error:
        print(f"无法分析环境记录：{error}", file=sys.stderr)
        return 1
    if trend is not None:
        print(render_html(report, trend, format_report(report)))
    elif args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))
    else:
        print(format_report(report))
    if args.check and (not report["accepted"] or report["rejected"] or report["gap_count"]):
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
