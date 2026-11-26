"""内存存储：会话表、loop 表、事件列表（不引入数据库）。

设计要点：
- 一个会话同一时刻最多一个活动 loop（running / waiting_confirm）；
- 事件序号 seq 为 **会话内全局递增**，既是去重键（loopId + seq），
  也是 SSE ``Last-Event-ID`` 的补发游标；
- 每个 loop 的事件在 ``loop.events`` 中完整留存一份，
  会话级 ``event_log`` 保留全量顺序，用于断线补发与历史接口。
"""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Optional

from .models import AgentEvent, Decision, EventType, LoopStatus, ToolName, now_ms

# 并发拒绝提示文案，前后端共用同一句
BUSY_MESSAGE = "当前有任务正在处理，请等待本轮结束或取消后再发送"

# 视为“活动”的状态：此时拒绝新消息
ACTIVE_STATUSES = frozenset({LoopStatus.RUNNING, LoopStatus.WAITING_CONFIRM})


class LoopBusyError(Exception):
    """会话已有活动 loop，新消息不排队，直接拒绝。"""

    def __init__(self, active_loop_id: str) -> None:
        super().__init__(BUSY_MESSAGE)
        self.active_loop_id = active_loop_id


class LoopNotFoundError(Exception):
    def __init__(self, loop_id: str) -> None:
        super().__init__(f"loop 不存在: {loop_id}")
        self.loop_id = loop_id


@dataclass
class Loop:
    """一轮 Agent 执行。"""

    loop_id: str
    session_id: str
    trace_id: str
    message_id: str
    content: str
    created_at: int
    status: LoopStatus = LoopStatus.IDLE
    stage: str = "created"
    events: list[AgentEvent] = field(default_factory=list)
    decision: Optional[Decision] = None
    image_svg: Optional[str] = None
    image_prompt: Optional[str] = None
    error: Optional[str] = None
    updated_at: int = field(default_factory=now_ms)
    cancel_event: asyncio.Event = field(default_factory=asyncio.Event)
    decision_event: asyncio.Event = field(default_factory=asyncio.Event)
    task: Optional[asyncio.Task] = None

    @property
    def is_active(self) -> bool:
        return self.status in ACTIVE_STATUSES


@dataclass
class Session:
    session_id: str
    loops: dict[str, Loop] = field(default_factory=dict)
    order: list[str] = field(default_factory=list)
    active_loop_id: Optional[str] = None
    event_log: list[AgentEvent] = field(default_factory=list)
    seq_counter: int = 0
    # 演示用：预先注入的生图失败次数（由 /fail 接口设置）
    fail_generate_attempts: int = 0


Broadcast = Callable[[str, AgentEvent], Awaitable[None]]


class InMemoryStore:
    def __init__(self) -> None:
        self.sessions: dict[str, Session] = {}
        self.loops: dict[str, Loop] = {}
        # 由 SSE 层在启动时注入，publish 时广播给在线连接
        self.broadcast: Optional[Broadcast] = None

    # ---------- 会话 / loop ----------

    def get_or_create_session(self, session_id: str) -> Session:
        session = self.sessions.get(session_id)
        if session is None:
            session = Session(session_id=session_id)
            self.sessions[session_id] = session
        return session

    def create_loop(self, session_id: str, content: str) -> Loop:
        """创建 loop；若已有活动 loop 抛 LoopBusyError（不排队）。"""
        session = self.get_or_create_session(session_id)
        if session.active_loop_id:
            active = self.loops.get(session.active_loop_id)
            if active is not None and active.is_active:
                raise LoopBusyError(active.loop_id)
            # 历史脏数据兜底：活动 loop 已终止则释放
            session.active_loop_id = None

        loop = Loop(
            loop_id=f"loop_{uuid.uuid4().hex[:12]}",
            session_id=session_id,
            trace_id=f"trace_{uuid.uuid4().hex[:16]}",
            message_id=f"msg_{uuid.uuid4().hex[:12]}",
            content=content,
            created_at=now_ms(),
            status=LoopStatus.IDLE,
            stage="created",
        )
        session.loops[loop.loop_id] = loop
        session.order.append(loop.loop_id)
        session.active_loop_id = loop.loop_id
        self.loops[loop.loop_id] = loop
        return loop

    def get_loop(self, loop_id: str) -> Loop:
        loop = self.loops.get(loop_id)
        if loop is None:
            raise LoopNotFoundError(loop_id)
        return loop

    def finish_loop(self, loop: Loop, status: LoopStatus) -> None:
        loop.status = status
        loop.updated_at = now_ms()
        session = self.sessions.get(loop.session_id)
        if session and session.active_loop_id == loop.loop_id:
            session.active_loop_id = None
        if status is LoopStatus.FAILED:
            # 终态失败后清空注入标记，避免影响后续轮次
            if session:
                session.fail_generate_attempts = 0

    # ---------- 事件 ----------

    async def publish(
        self,
        loop: Loop,
        event_type: EventType,
        payload: Optional[dict[str, Any]] = None,
        *,
        tool: Optional[ToolName] = None,
        status: Optional[LoopStatus] = None,
    ) -> AgentEvent:
        """落盘 + 广播一条事件；status 传入时同步更新 loop 状态。"""
        session = self.sessions[loop.session_id]
        session.seq_counter += 1
        event = AgentEvent(
            loopId=loop.loop_id,
            messageId=loop.message_id,
            seq=session.seq_counter,
            type=event_type,
            tool=tool,
            status=status,
            payload=payload or {},
            timestamp=now_ms(),
        )
        loop.events.append(event)
        session.event_log.append(event)
        if status is not None:
            loop.status = status
            loop.updated_at = event.timestamp
        if self.broadcast is not None:
            await self.broadcast(loop.session_id, event)
        return event

    def replay(self, session_id: str, since_seq: int = 0) -> list[AgentEvent]:
        """取出 seq > since_seq 的全部事件（补发缺口事件）。"""
        session = self.sessions.get(session_id)
        if session is None:
            return []
        return [event for event in session.event_log if event.seq > since_seq]

    def history(self, session_id: str) -> dict[str, Any]:
        """完整历史：已结束的 loop 也能拿到全量事件。"""
        session = self.sessions.get(session_id)
        if session is None:
            return {"sessionId": session_id, "activeLoopId": None, "loops": []}
        return {
            "sessionId": session_id,
            "activeLoopId": session.active_loop_id,
            "loops": [
                {
                    "loopId": loop.loop_id,
                    "messageId": loop.message_id,
                    "traceId": loop.trace_id,
                    "content": loop.content,
                    "status": loop.status.value,
                    "createdAt": loop.created_at,
                    "events": [event.model_dump(mode="json") for event in loop.events],
                }
                for loop in (session.loops[loop_id] for loop_id in session.order)
            ],
        }

    # ---------- 演示用失败注入 ----------

    def arm_generate_failure(self, loop: Loop, attempts: int) -> int:
        """为所属会话注入 N 次生图失败；对已结束的 loop 调用则作用于下一轮。"""
        session = self.get_or_create_session(loop.session_id)
        session.fail_generate_attempts = max(session.fail_generate_attempts, attempts)
        return session.fail_generate_attempts

    def take_generate_failure(self, session_id: str) -> bool:
        """消费一次注入失败。"""
        session = self.sessions.get(session_id)
        if session and session.fail_generate_attempts > 0:
            session.fail_generate_attempts -= 1
            return True
        return False

    def has_generate_failure(self, session_id: str) -> bool:
        """只探测不消费，用于生图耗时中途被打断的场景。"""
        session = self.sessions.get(session_id)
        return bool(session and session.fail_generate_attempts > 0)
