"""SSE 连接管理：订阅、广播、按 seq 断线补发。

补发策略：
1. 新连接先订阅队列，再按游标回放历史，避免回放期间漏事件；
2. 回放与实时队列共用同一个 ``cursor``，seq <= cursor 的事件直接丢弃，
   保证“不丢不重”；
3. 15s 无事件时发注释帧做心跳，防止代理断开。
"""

from __future__ import annotations

import asyncio
import json
from typing import AsyncIterator

from . import config
from .models import AgentEvent
from .state import InMemoryStore

# 单会话最多缓存的待发事件；客户端极慢时丢弃最旧的，靠 Last-Event-ID 补
QUEUE_MAXSIZE = 2000


class SSEHub:
    def __init__(self) -> None:
        self._queues: dict[str, set[asyncio.Queue[AgentEvent]]] = {}

    # ---------- 订阅管理 ----------

    def subscribe(self, session_id: str) -> asyncio.Queue[AgentEvent]:
        queue: asyncio.Queue[AgentEvent] = asyncio.Queue(maxsize=QUEUE_MAXSIZE)
        self._queues.setdefault(session_id, set()).add(queue)
        return queue

    def unsubscribe(self, session_id: str, queue: asyncio.Queue[AgentEvent]) -> None:
        subscribers = self._queues.get(session_id)
        if not subscribers:
            return
        subscribers.discard(queue)
        if not subscribers:
            self._queues.pop(session_id, None)

    async def broadcast(self, session_id: str, event: AgentEvent) -> None:
        """由 store.publish 调用，把事件推给该会话的所有在线连接。"""
        for queue in list(self._queues.get(session_id, ())):
            self._offer(queue, event)

    @staticmethod
    def _offer(queue: asyncio.Queue[AgentEvent], event: AgentEvent) -> None:
        try:
            queue.put_nowait(event)
        except asyncio.QueueFull:
            try:
                queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                pass

    # ---------- 帧格式 ----------

    @staticmethod
    def format_event(event: AgentEvent) -> str:
        data = json.dumps(event.model_dump(mode="json"), ensure_ascii=False)
        return f"id: {event.seq}\ndata: {data}\n\n"

    # ---------- 流 ----------

    async def stream(
        self, store: InMemoryStore, session_id: str, cursor: int = 0
    ) -> AsyncIterator[str]:
        """生成 SSE 帧：先补发缺口，再持续接收广播。"""
        queue = self.subscribe(session_id)
        try:
            yield ": connected\n\n"
            for event in store.replay(session_id, cursor):
                cursor = event.seq
                yield self.format_event(event)
            while True:
                try:
                    event = await asyncio.wait_for(
                        queue.get(), timeout=config.SSE_KEEPALIVE_SECONDS
                    )
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
                    continue
                if event.seq <= cursor:
                    continue
                cursor = event.seq
                yield self.format_event(event)
        finally:
            self.unsubscribe(session_id, queue)
