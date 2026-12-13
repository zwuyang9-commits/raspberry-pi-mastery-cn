# 11 · 环境站历史分析

项目 02 负责采集，本项目只读 CSV。无需 GPIO、网络服务或第三方绘图库。
在仓库根目录安装 `python -m pip install -e .` 后即可使用。

## 用模拟数据生成一份报告

先选一个新的输出目录。下面的 HTML 保存命令会覆盖同名报告，请勿把输出重定向到输入 CSV。

```bash
python projects/02_environment_station/main.py --sensor simulated --samples 12 --interval 0.5 --output data/demo-history.csv
python projects/11_environment_history/main.py data/demo-history.csv --gap-seconds 2
python projects/11_environment_history/main.py data/demo-history.csv --gap-seconds 2 --html > history.html
```

用浏览器打开 `history.html`。报告不加载外部资源。悬停图上的数据点可查看分组时间、
样本数和极值。横轴是实际时间，图中时间统一为 UTC。纵轴自动缩放，比较波动前先看刻度。

## 只分析莫斯科当地的一天

```bash
python projects/11_environment_history/main.py data/environment.csv \
  --start 2026-12-13T00:00:00+03:00 --end 2026-12-14T00:00:00+03:00 \
  --gap-seconds 90 --examples 3 --json --check
```

时间窗口包含起点、不含终点，要求带时区。90 秒是示例值，按实际采样周期调整。
间断仅统计窗口内相邻有效时间戳之差严格超过阈值的情况。首尾没有记录的时间不推算为断采。
不传 `--gap-seconds` 时不判断间断。间断可能来自手动停机、读数无效或设备故障。

## 数据与退出状态

- 表头固定为 `timestamp_utc,temperature_c,humidity_pct`。支持 UTF-8 和 UTF-8 BOM。
- 时间戳无法解析、列数异常、窗口内读数无效、时间与上一条有效记录相同或倒退时跳过该行。
  只要时间戳有效，窗口外的行不再检查温湿度。记录按文件顺序处理，不自动重排。
- 读数沿用项目传感器范围，温度 −100 至 150°C，相对湿度 0 至 100%，均包括端点。
  统计按样本等权计算，标准差为总体标准差。无样本时 JSON 统计值为 `null`。
- 默认列出前 5 个错误行号，`--examples` 范围是 0 至 100。`--strict` 遇到第一条拒绝记录即停止。
  表头不匹配或 CSV 引号结构损坏时始终停止。
- `--json` 与 `--html` 只能选一个。退出码 0 表示报告生成成功，1 表示文件或数据错误，
  2 表示命令行语法错误。加 `--check` 后，若无有效样本、存在拒绝行或检测到间断，
  仍输出报告并返回 3。
- 图表最多保留 480 个分组。容量满时合并相邻组，保留极值、样本加权平均值及间断数。
  橙色虚线表示该组包含间断，压缩后的位置只精确到组，最长间断的准确时间见摘要。
