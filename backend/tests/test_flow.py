"""后端单测：loop 状态流转、并发拒绝、取消、失败、断线补发。"""

from __future__ import annotations

import asyncio
import time
import uuid

import httpx
import pytest

from backend import config, main
from backend.models import EventType, LoopStatus
from backend.state import BUSY_MESSAGE


@pytest.fixture(autouse=True)
def fast_timings(monkeypatch: pytest.MonkeyPatch):
    """把模拟耗时压缩到毫秒级，保持流程语义不变。"""
    monkeypatch.setattr(config, "SEARCH_DELAY", (0.01, 0.02))
    monkeypatch.setattr(config, "GENERATE_DELAY", (0.05, 0.08))
    monkeypatch.setattr(config, "CANCEL_POLL_INTERVAL", 0.01)
    monkeypatch.setattr(config, "TEXT_CHUNK_DELAY", 0.0)
    yield


@pytest.fixture
async def client():
    transport = httpx.ASGITransport(app=main.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
        yield http


def new_session() -> str:
    return f"test-{uuid.uuid4().hex[:10]}"


async def wait_for_status(loop_id: str, statuses: set[LoopStatus], timeout: float = 5.0):
    loop = main.store.get_loop(loop_id)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if loop.status in statuses:
            return loop
        await asyncio.sleep(0.01)
    raise AssertionError(f"等待状态 {statuses} 超时，当前 {loop.status}")


async def start_loop(client: httpx.AsyncClient, session_id: str, content: str = "画一只赛博朋克风格的猫"):
    response = await client.post(f"/api/session/{session_id}/message", json={"content": content})
    assert response.status_code == 201, response.text
    data = response.json()
    loop = main.store.get_loop(data["loopId"])
    await wait_for_status(loop.loop_id, {LoopStatus.WAITING_CONFIRM})
    return loop


def events_of(loop, event_type: EventType | None = None, tool: str | None = None):
    result = [event for event in loop.events if event_type is None or event.type is event_type]
    if tool is not None:
        result = [event for event in result if event.tool is not None and event.tool.value == tool]
    return result


# ------------------------------------------------------------------ 正常流程


async def test_full_flow_approve(client: httpx.AsyncClient):
    session_id = new_session()
    loop = await start_loop(client, session_id)

    card = events_of(loop, EventType.CARD)
    assert len(card) == 1 and card[0].payload["prompt"]
    assert events_of(loop, EventType.TOOL_START, "search")
    assert events_of(loop, EventType.TOOL_RESULT, "search")[0].payload["count"] == 3

    response = await client.post(f"/api/loop/{loop.loop_id}/decision", json={"action": "approve"})
    assert response.status_code == 200

    loop = await wait_for_status(loop.loop_id, {LoopStatus.FINISHED})
    seqs = [event.seq for event in loop.events]
    assert seqs == sorted(seqs) and len(set(seqs)) == len(seqs)

    assert events_of(loop, EventType.IMAGE), "应推送 image 事件"
    assert loop.image_prompt and "赛博朋克" in loop.image_prompt
    assert main.store.sessions[session_id].active_loop_id is None

    image = await client.get(f"/api/loop/{loop.loop_id}/image.svg")
    assert image.status_code == 200
    assert "<svg" in image.text and loop.image_prompt[:6] in image.text


async def test_modify_decision_uses_new_prompt(client: httpx.AsyncClient):
    session_id = new_session()
    loop = await start_loop(client, session_id, "一只在霓虹街头散步的猫")

    new_prompt = "一只戴墨镜的橘猫，蒸汽波风格，粉紫色渐变天空"
    response = await client.post(
        f"/api/loop/{loop.loop_id}/decision", json={"action": "modify", "prompt": new_prompt}
    )
    assert response.status_code == 200

    loop = await wait_for_status(loop.loop_id, {LoopStatus.FINISHED})
    image_event = events_of(loop, EventType.IMAGE)[0]
    assert image_event.payload["prompt"] == new_prompt

    confirm_result = [
        event
        for event in events_of(loop, EventType.TOOL_RESULT, "confirm")
        if event.payload.get("decision") == "modify"
    ]
    assert confirm_result and confirm_result[0].payload["prompt"] == new_prompt

    image = await client.get(f"/api/loop/{loop.loop_id}/image.svg")
    assert "蒸汽波" in image.text


async def test_reject_ends_loop(client: httpx.AsyncClient):
    session_id = new_session()
    loop = await start_loop(client, session_id)

    response = await client.post(f"/api/loop/{loop.loop_id}/decision", json={"action": "reject"})
    assert response.status_code == 200

    loop = await wait_for_status(loop.loop_id, {LoopStatus.REJECTED})
    assert not events_of(loop, EventType.IMAGE)
    assert not events_of(loop, EventType.TOOL_START, "generate_image")


async def test_duplicate_decision_rejected(client: httpx.AsyncClient):
    session_id = new_session()
    loop = await start_loop(client, session_id)
    assert (await client.post(f"/api/loop/{loop.loop_id}/decision", json={"action": "approve"})).status_code == 200
    again = await client.post(f"/api/loop/{loop.loop_id}/decision", json={"action": "reject"})
    assert again.status_code == 409
    await wait_for_status(loop.loop_id, {LoopStatus.FINISHED})


# ------------------------------------------------------------------ 取消


async def test_cancel_during_generate(client: httpx.AsyncClient):
    session_id = new_session()
    loop = await start_loop(client, session_id)
    await client.post(f"/api/loop/{loop.loop_id}/decision", json={"action": "approve"})

    deadline = time.monotonic() + 3
    while time.monotonic() < deadline and not events_of(loop, EventType.TOOL_START, "generate_image"):
        await asyncio.sleep(0.01)

    response = await client.post(f"/api/loop/{loop.loop_id}/cancel")
    assert response.status_code == 200

    loop = await wait_for_status(loop.loop_id, {LoopStatus.CANCELLED})
    assert not events_of(loop, EventType.IMAGE)
    cancelled = [
        event
        for event in events_of(loop, EventType.TOOL_RESULT, "generate_image")
        if event.payload.get("cancelled")
    ]
    assert cancelled, "被中断的工具应收到 cancelled 的 tool_result"
    assert main.store.sessions[session_id].active_loop_id is None


async def test_cancel_while_waiting_confirm(client: httpx.AsyncClient):
    session_id = new_session()
    loop = await start_loop(client, session_id)

    response = await client.post(f"/api/loop/{loop.loop_id}/cancel")
    assert response.status_code == 200

    loop = await wait_for_status(loop.loop_id, {LoopStatus.CANCELLED})
    assert events_of(loop, EventType.TOOL_RESULT, "confirm")[-1].payload["cancelled"] is True


# ------------------------------------------------------------------ 失败分支


async def test_generate_failure_retries_once_then_failed(client: httpx.AsyncClient):
    session_id = new_session()
    loop = await start_loop(client, session_id)

    response = await client.post(f"/api/loop/{loop.loop_id}/fail")
    assert response.status_code == 200

    await client.post(f"/api/loop/{loop.loop_id}/decision", json={"action": "approve"})
    loop = await wait_for_status(loop.loop_id, {LoopStatus.FAILED})

    assert len(events_of(loop, EventType.TOOL_START, "generate_image")) == config.MAX_GENERATE_ATTEMPTS
    assert len(events_of(loop, EventType.ERROR)) == config.MAX_GENERATE_ATTEMPTS
    assert not events_of(loop, EventType.IMAGE)
    # 终态后释放活动 loop，且注入标记被清空
    session = main.store.sessions[session_id]
    assert session.active_loop_id is None and session.fail_generate_attempts == 0


async def test_fail_armed_before_loop_affects_next_round(client: httpx.AsyncClient):
    session_id = new_session()
    first = await start_loop(client, session_id)
    await client.post(f"/api/loop/{first.loop_id}/decision", json={"action": "reject"})
    await wait_for_status(first.loop_id, {LoopStatus.REJECTED})

    # 对已结束的 loop 注入失败 → 作用于下一轮
    assert (await client.post(f"/api/loop/{first.loop_id}/fail")).status_code == 200

    second = await start_loop(client, session_id)
    await client.post(f"/api/loop/{second.loop_id}/decision", json={"action": "approve"})
    second = await wait_for_status(second.loop_id, {LoopStatus.FAILED})
    assert len(events_of(second, EventType.ERROR)) == config.MAX_GENERATE_ATTEMPTS


# ------------------------------------------------------------------ 并发拒绝


async def test_concurrent_message_rejected_while_running(client: httpx.AsyncClient):
    session_id = new_session()
    loop = await start_loop(client, session_id)

    # waiting_confirm 阶段再发一条
    second = await client.post(f"/api/session/{session_id}/message", json={"content": "再发一次"})
    assert second.status_code == 409
    assert second.json()["detail"] == BUSY_MESSAGE

    # 确认后（running / generating）再发一条
    await client.post(f"/api/loop/{loop.loop_id}/decision", json={"action": "approve"})
    third = await client.post(f"/api/session/{session_id}/message", json={"content": "再发一次"})
    assert third.status_code == 409
    assert third.json()["detail"] == BUSY_MESSAGE

    await client.post(f"/api/loop/{loop.loop_id}/cancel")
    await wait_for_status(loop.loop_id, {LoopStatus.CANCELLED})

    # 本轮结束后可正常发起新一轮
    fourth = await client.post(f"/api/session/{session_id}/message", json={"content": "新一轮"})
    assert fourth.status_code == 201
    new_loop = main.store.get_loop(fourth.json()["loopId"])
    await wait_for_status(new_loop.loop_id, {LoopStatus.WAITING_CONFIRM})
    await client.post(f"/api/loop/{new_loop.loop_id}/cancel")
    await wait_for_status(new_loop.loop_id, {LoopStatus.CANCELLED})


# ------------------------------------------------------------------ 断线补发 / 历史


async def test_replay_by_seq_and_history(client: httpx.AsyncClient):
    session_id = new_session()
    loop = await start_loop(client, session_id)
    await client.post(f"/api/loop/{loop.loop_id}/decision", json={"action": "approve"})
    loop = await wait_for_status(loop.loop_id, {LoopStatus.FINISHED})

    all_events = main.store.replay(session_id, 0)
    assert len(all_events) == len(loop.events)

    cursor = all_events[len(all_events) // 2].seq
    tail = main.store.replay(session_id, cursor)
    assert [event.seq for event in tail] == [event.seq for event in all_events if event.seq > cursor]
    assert main.store.replay(session_id, tail[-1].seq) == []

    history = (await client.get(f"/api/session/{session_id}/history")).json()
    assert history["sessionId"] == session_id
    assert len(history["loops"]) == 1
    assert len(history["loops"][0]["events"]) == len(loop.events)
    assert history["loops"][0]["traceId"] == loop.trace_id


async def test_sse_stream_replays_from_cursor_without_duplicates(client: httpx.AsyncClient):
    session_id = new_session()
    loop = await start_loop(client, session_id)
    await client.post(f"/api/loop/{loop.loop_id}/decision", json={"action": "approve"})
    loop = await wait_for_status(loop.loop_id, {LoopStatus.FINISHED})

    stream = main.hub.stream(main.store, session_id, 0)
    try:
        assert (await anext(stream)).startswith(": connected")
        ids = []
        for _ in loop.events:
            frame = await anext(stream)
            assert frame.startswith("id: ")
            ids.append(int(frame.splitlines()[0].removeprefix("id: ")))
        assert ids == [event.seq for event in loop.events]
    finally:
        await stream.aclose()

    # 从游标补发：只拿缺口事件
    cursor = loop.events[2].seq
    tail_stream = main.hub.stream(main.store, session_id, cursor)
    try:
        await anext(tail_stream)
        frames = []
        for _ in range(len(loop.events) - 3):
            frames.append(await anext(tail_stream))
        assert len(frames) == len(loop.events) - 3
    finally:
        await tail_stream.aclose()
