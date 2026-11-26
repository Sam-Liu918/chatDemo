"""FastAPI 入口：路由挂载、SSE 推送、取消/决策/失败接口。"""

from __future__ import annotations

import logging
from typing import Any, Optional

from fastapi import FastAPI, Header, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import RedirectResponse, Response, StreamingResponse

from . import config
from .agent import AgentRunner
from .logging_conf import log_event, setup_logging
from .models import (
    ActionResponse,
    Decision,
    LoopStatus,
    MessageRequest,
    MessageResponse,
    now_ms,
)
from .sse import SSEHub
from .state import BUSY_MESSAGE, InMemoryStore, Loop, LoopBusyError, LoopNotFoundError

setup_logging()
logger = logging.getLogger(__name__)

store = InMemoryStore()
hub = SSEHub()
store.broadcast = hub.broadcast  # SSE 层接管广播
runner = AgentRunner(store)

app = FastAPI(title="Agent 流程演示", version="1.0.0", description="笔试演示原型：search → confirm → generate_image")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_methods=["*"],
    allow_headers=["*"],
)


def _get_loop(loop_id: str) -> Loop:
    try:
        return store.get_loop(loop_id)
    except LoopNotFoundError as exc:
        raise HTTPException(status_code=404, detail=f"loop 不存在：{loop_id}") from exc


def _parse_cursor(raw: Any) -> int:
    try:
        value = int(str(raw))
    except (TypeError, ValueError):
        return 0
    return max(value, 0)


# ---------------------------------------------------------------- 消息 / loop


@app.post("/api/session/{session_id}/message", response_model=MessageResponse, status_code=201)
async def post_message(session_id: str, body: MessageRequest) -> MessageResponse:
    """用户发消息 → 创建 loop。已有活动 loop 时返回 409，不排队。"""
    content = body.content.strip()
    if not content:
        raise HTTPException(status_code=400, detail="消息内容不能为空")

    try:
        loop = store.create_loop(session_id, content)
    except LoopBusyError as exc:
        log_event(
            "message_rejected",
            "会话已有活动 loop，拒绝新消息（不排队）",
            level=logging.WARNING,
            session_id=session_id,
            status="busy",
            data={"activeLoopId": exc.active_loop_id, "content": content},
        )
        raise HTTPException(status_code=409, detail=BUSY_MESSAGE) from exc

    log_event(
        "message_created",
        "用户消息已创建 loop",
        loop=loop,
        status=loop.status.value,
        data={"content": content, "messageId": loop.message_id},
    )
    runner.start(loop)
    return MessageResponse(
        loopId=loop.loop_id,
        messageId=loop.message_id,
        traceId=loop.trace_id,
        status=loop.status,
        createdAt=loop.created_at,
    )


@app.post("/api/loop/{loop_id}/decision", response_model=ActionResponse)
async def post_decision(loop_id: str, body: Decision) -> ActionResponse:
    """卡片决策：approve / modify(prompt) / reject。"""
    loop = _get_loop(loop_id)
    if loop.decision_event.is_set():
        raise HTTPException(status_code=409, detail="本轮卡片已决策，请勿重复提交")
    if loop.status is not LoopStatus.WAITING_CONFIRM:
        raise HTTPException(
            status_code=409,
            detail=f"当前 loop 不在等待确认阶段（status={loop.status.value}）",
        )

    loop.decision = body
    loop.decision_event.set()
    log_event(
        "decision_received",
        f"决策接口收到：{body.action}",
        loop=loop,
        tool="confirm",
        status=loop.status.value,
        data={"action": body.action, "prompt": body.prompt},
    )
    return ActionResponse(ok=True, loopId=loop.loop_id, status=loop.status, detail="决策已提交")


@app.post("/api/loop/{loop_id}/cancel", response_model=ActionResponse)
async def post_cancel(loop_id: str) -> ActionResponse:
    """取消当前 loop：置取消标记，工具在下一个轮询点终止。"""
    loop = _get_loop(loop_id)
    if not loop.is_active:
        raise HTTPException(status_code=409, detail=f"loop 已结束（{loop.status.value}），无法取消")

    loop.cancel_event.set()
    log_event(
        "cancel_requested",
        "收到取消请求",
        loop=loop,
        status=loop.status.value,
        data={"stage": loop.stage},
    )
    return ActionResponse(
        ok=True, loopId=loop.loop_id, status=loop.status, detail="取消请求已受理，正在终止"
    )


@app.post("/api/loop/{loop_id}/fail", response_model=ActionResponse)
async def post_fail(loop_id: str) -> ActionResponse:
    """演示用：注入生图失败。对已结束的 loop 调用时，作用于该会话下一轮。"""
    loop = _get_loop(loop_id)
    attempts = store.arm_generate_failure(loop, config.MAX_GENERATE_ATTEMPTS)
    log_event(
        "fail_armed",
        "已注入生图失败（演示用）",
        loop=loop,
        tool="generate_image",
        status=loop.status.value,
        data={"attempts": attempts, "stage": loop.stage},
    )
    return ActionResponse(
        ok=True,
        loopId=loop.loop_id,
        status=loop.status,
        detail=f"已注入 {attempts} 次生图失败，将作用于当前/下一轮生图",
    )


@app.get("/api/loop/{loop_id}/image.svg")
async def get_image(loop_id: str) -> Response:
    """返回占位图 SVG（后端拼字符串生成，不调用任何生图服务）。"""
    loop = _get_loop(loop_id)
    if not loop.image_svg:
        raise HTTPException(status_code=404, detail="本轮图片尚未生成")
    return Response(
        content=loop.image_svg,
        media_type="image/svg+xml; charset=utf-8",
        headers={"Cache-Control": "no-store"},
    )


# ---------------------------------------------------------------- 历史 / SSE


@app.get("/api/session/{session_id}/history")
async def get_history(session_id: str) -> dict[str, Any]:
    """完整历史：含已结束 loop 的全量事件，刷新页面后可直接恢复。"""
    return store.history(session_id)


@app.get("/api/sse")
async def sse_endpoint(
    session_id: str = Query(..., alias="sessionId"),
    last_event_id_query: Optional[str] = Query(None, alias="lastEventId"),
    last_event_id_header: Optional[str] = Header(None, alias="Last-Event-ID"),
) -> StreamingResponse:
    """SSE 长连接：支持 Last-Event-ID / lastEventId 补发缺口事件。"""
    store.get_or_create_session(session_id)
    cursor = _parse_cursor(last_event_id_header) or _parse_cursor(last_event_id_query)

    log_event(
        "sse_connected",
        "SSE 连接建立",
        session_id=session_id,
        data={"cursor": cursor, "replay": len(store.replay(session_id, cursor))},
    )

    async def event_generator():
        try:
            async for chunk in hub.stream(store, session_id, cursor):
                yield chunk
        finally:
            log_event("sse_disconnected", "SSE 连接关闭", session_id=session_id)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@app.get("/api/health")
async def health() -> dict[str, Any]:
    return {"ok": True, "ts": now_ms(), "sessions": len(store.sessions)}


@app.get("/", include_in_schema=False)
async def index() -> RedirectResponse:
    return RedirectResponse(url="/docs")

if __name__ == "__main__":
    import uvicorn

    uvicorn.run("backend.main:app", host="127.0.0.1", port=8000, reload=True)
