"""MCP 工具调用遥测报表（读取本地 SQLite，不新增任何公开 HTTP 端点）。

用途：
  - 回答 ADR-005 的可证伪删减条件（逐工具调用率需要 N≥30 次真实会话数据）；
  - 线上查看：docker exec kujiale-mcp python scripts/report_mcp_telemetry.py

用法：
  python scripts/report_mcp_telemetry.py            # 表格输出
  python scripts/report_mcp_telemetry.py --json     # 原始 JSON
  python scripts/report_mcp_telemetry.py --db path/to/app.sqlite3
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default="", help="SQLite 路径；默认读取应用配置的 database_path")
    parser.add_argument("--json", action="store_true", help="输出原始 JSON")
    args = parser.parse_args()

    if args.db:
        db = Path(args.db)
    else:
        from app.config import get_settings

        db = get_settings().database_path

    from app.metrics_store import MetricsStore

    metrics = MetricsStore(db).mcp_metrics()
    if args.json:
        print(json.dumps(metrics, ensure_ascii=False, indent=2))
        return 0

    tools_metrics = metrics.get("tools", {})
    if not tools_metrics:
        print(f"无遥测记录（db={db}）")
        return 0

    total = sum(t.get("total_requests", 0) for t in tools_metrics.values())
    header = f"{'tool':<26}{'calls':>7}{'share':>8}{'ok':>6}{'fail':>6}{'avg_ms':>10}{'p95_ms':>9}"
    print(f"db={db}  window={metrics.get('window_limit')}  total_calls={total}")
    print(header)
    print("-" * len(header))
    for name, t in sorted(tools_metrics.items(), key=lambda kv: -kv[1].get("total_requests", 0)):
        calls = t.get("total_requests", 0)
        share = f"{calls / total * 100:.1f}%" if total else "-"
        p95 = t.get("p95_duration_ms", t.get("p95", ""))
        print(
            f"{name:<26}{calls:>7}{share:>8}{t.get('successful_requests', 0):>6}"
            f"{t.get('failed_requests', 0):>6}{t.get('avg_duration_ms', 0):>10}{str(p95):>9}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
