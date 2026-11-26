"""全局可调参数（演示用，全部为模拟耗时）。

测试中会直接修改本模块的属性以缩短耗时，因此 agent 侧必须通过
``config.XXX`` 的方式在运行时读取，而不是 ``from config import XXX``。
"""

from __future__ import annotations

import os
from pathlib import Path

# 模拟工具耗时（秒）
SEARCH_DELAY: tuple[float, float] = (1.0, 2.0)
GENERATE_DELAY: tuple[float, float] = (3.0, 5.0)

# 生图最多尝试次数：首次 + 重试 1 次
MAX_GENERATE_ATTEMPTS = 2

# 取消/失败标记的轮询间隔，越小越灵敏
CANCEL_POLL_INTERVAL = 0.1

# SSE 心跳间隔（秒）
SSE_KEEPALIVE_SECONDS = 15

# 文本增量切块大小
TEXT_CHUNK_SIZE = 14
TEXT_CHUNK_DELAY = 0.02

# 日志目录
LOG_DIR = Path(os.getenv("AGENT_LOG_DIR", Path(__file__).resolve().parent / "logs"))
LOG_FILE = LOG_DIR / "agent.log"
