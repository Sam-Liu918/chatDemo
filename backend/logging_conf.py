"""结构化链路日志（标准 logging，不接外部追踪平台）。

每条日志都是一行 JSON，固定字段：
  ts / level / event / traceId / loopId / sessionId / tool / status / durationMs / data / error

traceId 与 loopId 一一对应，`python -m backend.trace <traceId>` 可按 traceId
还原一次完整链路。
"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from logging.handlers import RotatingFileHandler
from typing import Any, Optional

from . import config

LOGGER_NAME = "agent.trace"
FIXED_FIELDS = ("traceId", "loopId", "sessionId", "tool", "status", "durationMs", "data", "error")


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created).astimezone().isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "event": getattr(record, "event", "-"),
            "msg": record.getMessage(),
        }
        for key in FIXED_FIELDS:
            value = getattr(record, key, None)
            if value is not None:
                payload[key] = value
        if record.exc_info:
            payload["error"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False, default=str)


def setup_logging(level: int = logging.INFO) -> logging.Logger:
    """幂等初始化：控制台 + 滚动日志文件。"""
    logger = logging.getLogger(LOGGER_NAME)
    if logger.handlers:
        return logger
    logger.setLevel(level)
    logger.propagate = False
    formatter = JsonFormatter()

    console = logging.StreamHandler()
    console.setFormatter(formatter)
    logger.addHandler(console)

    config.LOG_DIR.mkdir(parents=True, exist_ok=True)
    file_handler = RotatingFileHandler(
        config.LOG_FILE, maxBytes=2 * 1024 * 1024, backupCount=3, encoding="utf-8"
    )
    file_handler.setFormatter(formatter)
    logger.addHandler(file_handler)
    return logger


def log_event(
    event: str,
    message: str,
    *,
    level: int = logging.INFO,
    loop: Any = None,
    session_id: Optional[str] = None,
    tool: Optional[str] = None,
    status: Optional[str] = None,
    duration_ms: Optional[float] = None,
    data: Optional[dict[str, Any]] = None,
    error: Optional[str] = None,
    exc_info: bool = False,
) -> None:
    """写一条结构化日志；传入 loop 时自动带上 traceId / loopId / sessionId。"""
    logger = logging.getLogger(LOGGER_NAME)
    extra: dict[str, Any] = {"event": event}
    if loop is not None:
        extra.update(traceId=loop.trace_id, loopId=loop.loop_id, sessionId=loop.session_id)
    elif session_id is not None:
        extra["sessionId"] = session_id
    if tool is not None:
        extra["tool"] = tool
    if status is not None:
        extra["status"] = status
    if duration_ms is not None:
        extra["durationMs"] = round(duration_ms, 1)
    if data is not None:
        extra["data"] = data
    if error is not None:
        extra["error"] = error
    logger.log(level, message, extra=extra, exc_info=exc_info)
