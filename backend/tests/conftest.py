"""把仓库根目录加入 sys.path，保证 `pytest` 从仓库根执行时可直接 import backend。"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# 单测日志写到临时目录，避免污染 backend/logs/agent.log 里的演示链路
os.environ.setdefault(
    "AGENT_LOG_DIR", str(Path(tempfile.gettempdir()) / "agent-demo-tests")
)
