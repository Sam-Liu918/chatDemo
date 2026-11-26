"""按 traceId 检索链路日志。

用法：
    python -m backend.trace trace_xxxxxxxx
    python -m backend.trace trace_xxxxxxxx --file backend/logs/agent.log
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from . import config


def _format(record: dict) -> str:
    parts = [
        record.get("ts", "-"),
        record.get("level", "-").ljust(5),
        (record.get("event") or "-").ljust(18),
        (record.get("status") or "-").ljust(15),
    ]
    duration = record.get("durationMs")
    parts.append(f"{duration:>8.1f}ms" if isinstance(duration, (int, float)) else " " * 10)
    parts.append(record.get("msg", ""))
    line = "  ".join(parts)
    details = {
        key: record[key]
        for key in ("tool", "data", "error")
        if record.get(key) not in (None, "", {})
    }
    if details:
        line += "  " + json.dumps(details, ensure_ascii=False, default=str)
    return line


def main() -> int:
    parser = argparse.ArgumentParser(description="按 traceId 查看一次 loop 的完整链路")
    parser.add_argument("trace_id", help="traceId，例如 trace_1a2b3c4d")
    parser.add_argument("--file", default=str(config.LOG_FILE), help="日志文件路径")
    args = parser.parse_args()

    path = Path(args.file)
    if not path.exists():
        print(f"日志文件不存在：{path}（先跑一轮对话再试）")
        return 1

    hits = 0
    with path.open(encoding="utf-8") as handle:
        for raw in handle:
            if args.trace_id not in raw:
                continue
            hits += 1
            try:
                print(_format(json.loads(raw)))
            except json.JSONDecodeError:
                print(raw.rstrip())
    print(f"\n共 {hits} 条日志（traceId={args.trace_id}）")
    return 0 if hits else 2


if __name__ == "__main__":
    raise SystemExit(main())
