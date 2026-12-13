"""Generate standalone, script-free HTML with time-scaled inline SVG charts."""

from __future__ import annotations

from datetime import datetime
from html import escape

from .environment_trend import Trend

STYLE = """
* {box-sizing:border-box}
body {margin:0 auto;padding:32px 5%;max-width:1120px;background:#f3f5f2;color:#19352e;
 font:16px/1.6 system-ui,sans-serif;font-variant-numeric:tabular-nums}
header {display:flex;align-items:baseline;justify-content:space-between;flex-wrap:wrap}
h1,h2,p {margin:0 0 12px}
h1 {font-size:clamp(24px,4vw,36px);letter-spacing:-.03em}
h2 {font-size:18px}
small,footer {color:#49645f}
section,article {padding:20px;margin:12px 0;background:white;border:1px solid #dfe6e2;
 border-radius:14px;break-inside:avoid}
.metrics {display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:12px}
strong {display:block;font-size:28px}
svg {display:block;width:100%;height:auto;min-width:560px}
.plot {overflow-x:auto}
pre {font:inherit;white-space:pre-wrap;overflow-wrap:anywhere}
@media print {body {padding:0;background:white;font-size:12px} svg {min-width:0}}
"""


def chart(trend: Trend, key: str, title: str, unit: str, color: str) -> str:
    buckets = trend.buckets
    if not buckets:
        return ""
    origin = buckets[0].start
    span = (buckets[-1].end - origin).total_seconds()
    low = min(getattr(bucket.low, key) for bucket in buckets)
    high = max(getattr(bucket.high, key) for bucket in buckets)
    padding = max((high - low) * 0.1, 0.005)
    floor, ceiling = low - padding, high + padding

    def x(stamp: datetime) -> float:
        return 84 + 780 * (stamp - origin).total_seconds() / span if span else 474

    def y(value: float) -> float:
        return 192 - 164 * (value - floor) / (ceiling - floor)

    parts = [
        f"<article><h2>{escape(title)} · {escape(unit)}</h2>",
        '<div class="plot"><svg viewBox="0 0 920 246" role="img" '
        + f'aria-label="{escape(title)}趋势" xmlns="http://www.w3.org/2000/svg">',
    ]
    for i in range(5):
        value = floor + (ceiling - floor) * i / 4
        pos = y(value)
        parts.append(
            f'<path d="M84 {pos:.2f}H864" stroke="#dce6e2"/>'
            f'<text x="74" y="{pos + 5:.2f}" text-anchor="end" fill="#49645f" '
            f'font-size="13">{value:.3f}</text>'
        )
    for fraction in ((0, 0.5, 1) if span else (0,)):
        tick = origin + (buckets[-1].end - origin) * fraction
        anchor = "middle"
        if span and fraction != 0.5:
            anchor = "start" if fraction == 0 else "end"
        label = tick.isoformat(sep=" ", timespec="milliseconds").split("+")[0]
        parts.append(
            f'<text x="{x(tick):.2f}" y="224" text-anchor="{anchor}" '
            f'fill="#49645f" font-size="13">{label}</text>'
        )
    previous = None
    for bucket in buckets:
        px = (x(bucket.start) + x(bucket.end)) / 2
        minimum = getattr(bucket.low, key)
        maximum = getattr(bucket.high, key)
        mean = getattr(bucket.average, key)
        py = y(mean)
        if previous is not None and not bucket.gaps:
            parts.append(
                f'<path d="M{previous[0]:.2f} {previous[1]:.2f}L{px:.2f} {py:.2f}" '
                f'stroke="{color}" stroke-width="1.5"/>'
            )
        if bucket.gaps:
            parts.append(
                f'<path d="M{px:.2f} 22V192" stroke="#b65613" stroke-dasharray="4 4"/>'
            )
        parts.append(
            f"<g><title>{bucket.start.isoformat()} – {bucket.end.isoformat()} · "
            f"{bucket.count} 条 · 范围 {minimum:.3f}–{maximum:.3f} · "
            f"均值 {mean:.3f} · 间断 {bucket.gaps} 次</title>"
            f'<path d="M{px:.2f} {y(minimum):.2f}V{y(maximum):.2f}" '
            f'stroke="{color}" stroke-width="2"/>'
            f'<circle cx="{px:.2f}" cy="{py:.2f}" r="2.5" fill="{color}"/></g>'
        )
        previous = None if bucket.gaps and bucket.count > 1 else (px, py)
    parts.append("</svg></div></article>")
    return "".join(parts)


def render_html(report: dict, trend: Trend, details: str) -> str:
    metrics = (
        ("有效样本", report["accepted"]),
        ("窗口外", report["outside_window"]),
        ("拒绝行", sum(report["rejected"].values())),
        ("采样间断", report["gap_count"] if report["gap_seconds"] is not None else "未设置"),
    )
    cards = "".join(
        f"<section><small>{label}</small><strong>{value}</strong></section>"
        for label, value in metrics
    )
    temperature = chart(trend, "temperature_c", "温度", "°C", "#b74727")
    humidity = chart(trend, "humidity_pct", "相对湿度", "%", "#087569")
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>环境站 · 采样报告</title><style>{STYLE}</style></head>
<body><header><h1>环境站采样报告</h1><small>本地分析 · UTC</small></header>
<div class="metrics">{cards}</div>
{temperature}{humidity}
<article><h2>数据质量</h2><pre>{escape(details)}</pre></article>
<footer>横轴为 UTC 时间。圆点表示各组均值，实线竖条表示组内范围。
橙色虚线标记发生间断的采样组，悬停查看分组详情。间断不等于设备故障。</footer>
</body></html>"""
