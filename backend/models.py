"""Pydantic 模型：事件、决策、状态。

字段命名与前端 ``src/types.ts`` 严格保持一致（camelCase），
接口路径与事件字段以需求文档为准，不做改名。
"""

from __future__ import annotations

import time
from enum import Enum
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field, model_validator


def now_ms() -> int:
    """当前毫秒时间戳，事件与日志统一使用。"""
    return int(time.time() * 1000)


class EventType(str, Enum):
    TOOL_START = "tool_start"  # 工具开始
    TOOL_RESULT = "tool_result"  # 工具结果
    TEXT_DELTA = "text_delta"  # 文本增量
    CARD = "card"  # 确认卡片
    IMAGE = "image"  # 生成的图片
    STATUS = "status"  # loop 整体状态变更
    ERROR = "error"  # 失败


class LoopStatus(str, Enum):
    IDLE = "idle"
    RUNNING = "running"
    WAITING_CONFIRM = "waiting_confirm"
    FINISHED = "finished"
    CANCELLED = "cancelled"
    REJECTED = "rejected"
    FAILED = "failed"


class ToolName(str, Enum):
    SEARCH = "search"
    CONFIRM = "confirm"
    GENERATE_IMAGE = "generate_image"


class AgentEvent(BaseModel):
    """一条推送事件；每个 loop 的事件在后端完整留存，支持按 seq 补发。"""

    loopId: str
    messageId: str
    seq: int  # 会话内全局递增序号：用于去重与断线补发
    type: EventType
    tool: Optional[ToolName] = None
    status: Optional[LoopStatus] = None
    payload: dict[str, Any] = Field(default_factory=dict)
    timestamp: int = Field(default_factory=now_ms)


class Decision(BaseModel):
    """卡片决策：确认 / 修改后通过（可编辑 prompt）/ 拒绝。"""

    action: Literal["approve", "modify", "reject"]
    prompt: Optional[str] = None

    @model_validator(mode="after")
    def _validate_modify(self) -> "Decision":
        if self.action == "modify" and not (self.prompt or "").strip():
            raise ValueError("modify 决策必须携带非空 prompt")
        if self.prompt is not None:
            # 统一去除首尾空白，避免 SVG 里出现奇怪换行
            object.__setattr__(self, "prompt", self.prompt.strip())
        return self


class MessageRequest(BaseModel):
    content: str = Field(min_length=1, max_length=2000)


class MessageResponse(BaseModel):
    loopId: str
    messageId: str
    traceId: str
    status: LoopStatus
    createdAt: int


class ActionResponse(BaseModel):
    ok: bool
    loopId: str
    status: LoopStatus
    detail: Optional[str] = None
