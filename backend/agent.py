"""Agent 状态机：search → confirm → generate_image → 最终回复。

一个 loop 只跑一次，状态流转见 README：

    idle → running(search) → waiting_confirm → running(generate) → finished
                                       │ reject → rejected
                                       └ cancel → cancelled
    生图失败 → error + 重试 1 次 → 仍失败 → failed

所有工具耗时均为 sleep 模拟，不调用外部模型或第三方生图服务。
"""

from __future__ import annotations

import asyncio
import logging
import random
import time

from . import config
from .image import render_placeholder_svg
from .logging_conf import log_event
from .models import Decision, EventType, LoopStatus, ToolName
from .state import InMemoryStore, Loop

# 模拟检索结果
SEARCH_ITEMS = [
    {
        "title": "MCP 协议概览",
        "source": "mock://docs/mcp",
        "snippet": "Model Context Protocol 定义了宿主与工具服务之间的标准通信方式，支持工具调用与资源读取。",
    },
    {
        "title": "Agent 工具调用最佳实践",
        "source": "mock://blog/agent-tools",
        "snippet": "把工具调用过程显式暴露给用户，并在破坏性操作前插入人工确认，是 Agent 产品的通用做法。",
    },
    {
        "title": "图像生成 Prompt 结构",
        "source": "mock://docs/prompt-guide",
        "snippet": "主体 + 风格 + 光影 + 构图 + 画质，是稳定产出图片的常见 prompt 结构。",
    },
]

TERMINAL_STATUSES = frozenset(
    {LoopStatus.FINISHED, LoopStatus.CANCELLED, LoopStatus.REJECTED, LoopStatus.FAILED}
)


class LoopCancelled(Exception):
    """用户取消：中断当前工具并结束本轮。"""


class LoopRejected(Exception):
    """用户在卡片上点了拒绝。"""


class LoopFailed(Exception):
    """生图重试后仍失败。"""


class SimulatedToolError(Exception):
    """模拟生图服务异常（演示失败分支）。"""


def build_prompt(content: str) -> str:
    """把用户输入转成一个“拟生成图片”的 prompt（已含风格词时不重复拼接）。"""
    keyword = content.strip().rstrip("。.！!?？")
    lower = keyword.lower()
    style = "" if any(word in lower for word in ("赛博朋克", "cyberpunk")) else "赛博朋克风格，"
    return f"{keyword}，{style}霓虹光影，电影级构图，高细节，8K"


class AgentRunner:
    """负责启动并驱动一轮 loop。每次启动都新建 asyncio.Task，便于取消/观测。"""

    def __init__(self, store: InMemoryStore) -> None:
        self.store = store

    def start(self, loop: Loop) -> asyncio.Task:
        loop.task = asyncio.create_task(self.run(loop), name=f"agent-{loop.loop_id}")
        return loop.task

    # ---------- 主流程 ----------

    async def run(self, loop: Loop) -> None:
        started = time.perf_counter()
        log_event(
            "loop_start",
            "loop 创建并开始执行",
            loop=loop,
            status=LoopStatus.RUNNING.value,
            data={"content": loop.content, "traceId": loop.trace_id},
        )
        try:
            await self._set_status(loop, LoopStatus.RUNNING, "search")
            search_result = await self._tool_search(loop)
            prompt = await self._tool_confirm(loop, build_prompt(loop.content))
            generate_result = await self._tool_generate(loop, prompt)
            await self._final_reply(loop, prompt, search_result, generate_result)
        except LoopCancelled:
            await self._finalize(loop, LoopStatus.CANCELLED, "本轮已取消，未继续推送后续结果。")
        except LoopRejected:
            await self._finalize(loop, LoopStatus.REJECTED, "已按你的选择拒绝本次生图，本轮结束。")
        except LoopFailed as exc:
            await self._finalize(
                loop,
                LoopStatus.FAILED,
                f"生图失败（已重试 {config.MAX_GENERATE_ATTEMPTS - 1} 次仍失败：{exc}），本轮结束。",
            )
        except Exception as exc:  # 兜底：任何未预期异常都收敛为 failed 终态
            log_event(
                "loop_error",
                "loop 出现未预期异常",
                level=logging.ERROR,
                loop=loop,
                status=LoopStatus.FAILED.value,
                error=repr(exc),
                exc_info=True,
            )
            await self.store.publish(loop, EventType.ERROR, {"reason": str(exc), "fatal": True})
            await self._finalize(loop, LoopStatus.FAILED, "本轮因未知异常结束。")
        finally:
            duration_ms = (time.perf_counter() - started) * 1000
            if loop.status not in TERMINAL_STATUSES:
                self.store.finish_loop(loop, LoopStatus.FAILED)
            else:
                self.store.finish_loop(loop, loop.status)
            log_event(
                "loop_end",
                f"loop 结束：{loop.status.value}",
                loop=loop,
                status=loop.status.value,
                duration_ms=duration_ms,
                data={"stage": loop.stage, "events": len(loop.events)},
            )

    # ---------- 工具实现 ----------

    async def _tool_search(self, loop: Loop) -> dict:
        started = await self._tool_start(
            loop, ToolName.SEARCH, {"label": "检索资料", "query": loop.content}
        )
        try:
            await self._sleep(loop, random.uniform(*config.SEARCH_DELAY))
            items = [dict(item) for item in SEARCH_ITEMS]
            result = {"count": len(items), "items": items, "summary": f"命中 {len(items)} 条模拟资料"}
            await self._tool_result(loop, ToolName.SEARCH, result, started)
            await self._emit_text(
                loop,
                f"我先查了一下资料，找到 {len(items)} 条参考：\n"
                + "".join(f"· {item['title']}（{item['source']}）\n" for item in items)
                + "\n接下来生成图片前，需要你确认 prompt。\n\n",
            )
            log_event(
                "search_done",
                "资料检索完成",
                loop=loop,
                tool=ToolName.SEARCH.value,
                duration_ms=(time.perf_counter() - started) * 1000,
                data={"count": len(items)},
            )
            return result
        except LoopCancelled:
            await self._cancel_tool(loop, ToolName.SEARCH, started)
            raise

    async def _tool_confirm(self, loop: Loop, base_prompt: str) -> str:
        """推送确认卡片并阻塞等待决策；返回最终使用的 prompt。"""
        started = await self._tool_start(
            loop, ToolName.CONFIRM, {"label": "等待用户确认", "prompt": base_prompt}
        )
        try:
            await self._set_status(loop, LoopStatus.WAITING_CONFIRM, "confirm")
            await self.store.publish(
                loop,
                EventType.CARD,
                {
                    "cardId": f"{loop.loop_id}:confirm",
                    "title": "确认要生成的图片",
                    "prompt": base_prompt,
                    "description": "可以确认、修改 prompt 后通过，或直接拒绝。",
                },
                tool=ToolName.CONFIRM,
            )
            log_event(
                "card_waiting",
                "确认卡片已推送，挂起等待用户决策",
                loop=loop,
                tool=ToolName.CONFIRM.value,
                status=LoopStatus.WAITING_CONFIRM.value,
                data={"prompt": base_prompt},
            )

            await self._wait_decision(loop)
            decision: Decision = loop.decision  # type: ignore[assignment]

            log_event(
                "decision_received",
                f"收到卡片决策：{decision.action}",
                loop=loop,
                tool=ToolName.CONFIRM.value,
                status=loop.status.value,
                data={
                    "action": decision.action,
                    "prompt": decision.prompt,
                    "waitMs": int((time.perf_counter() - started) * 1000),
                },
            )

            if decision.action == "reject":
                await self._tool_result(
                    loop,
                    ToolName.CONFIRM,
                    {"decision": "reject", "summary": "用户拒绝生图"},
                    started,
                )
                raise LoopRejected()

            prompt = base_prompt
            if decision.action == "modify" and decision.prompt:
                prompt = decision.prompt
            await self._tool_result(
                loop,
                ToolName.CONFIRM,
                {
                    "decision": decision.action,
                    "prompt": prompt,
                    "summary": "用户确认" if decision.action == "approve" else "用户修改 prompt 后通过",
                },
                started,
            )
            await self._set_status(loop, LoopStatus.RUNNING, "generate_image")
            await self._emit_text(
                loop,
                "已收到你的决策，开始生成图片。\n\n" if prompt == base_prompt
                else f"已收到修改后的 prompt，开始生成图片：\n{prompt}\n\n",
            )
            return prompt
        except LoopCancelled:
            await self._cancel_tool(loop, ToolName.CONFIRM, started)
            raise

    async def _wait_decision(self, loop: Loop) -> None:
        """asyncio.Event 挂起等待 decision；取消信号也能唤醒。"""
        decision_waiter = asyncio.create_task(loop.decision_event.wait())
        cancel_waiter = asyncio.create_task(loop.cancel_event.wait())
        try:
            await asyncio.wait(
                {decision_waiter, cancel_waiter}, return_when=asyncio.FIRST_COMPLETED
            )
        finally:
            for waiter in (decision_waiter, cancel_waiter):
                if not waiter.done():
                    waiter.cancel()
            await asyncio.gather(decision_waiter, cancel_waiter, return_exceptions=True)
        if loop.cancel_event.is_set():
            raise LoopCancelled()
        if loop.decision is None:
            raise LoopCancelled()

    async def _tool_generate(self, loop: Loop, prompt: str) -> dict:
        """生图：最多尝试 MAX_GENERATE_ATTEMPTS 次（首次 + 重试 1 次）。"""
        for attempt in range(1, config.MAX_GENERATE_ATTEMPTS + 1):
            started = await self._tool_start(
                loop,
                ToolName.GENERATE_IMAGE,
                {"label": "生成图片", "prompt": prompt, "attempt": attempt},
            )
            try:
                if self.store.take_generate_failure(loop.session_id):
                    raise SimulatedToolError("模拟生图服务异常（注入失败）")
                await self._sleep(
                    loop, random.uniform(*config.GENERATE_DELAY), interrupt_on_fail=True
                )
                svg = render_placeholder_svg(prompt, loop.loop_id, loop.trace_id)
            except LoopCancelled:
                await self._cancel_tool(loop, ToolName.GENERATE_IMAGE, started)
                raise
            except SimulatedToolError as exc:
                retryable = attempt < config.MAX_GENERATE_ATTEMPTS
                log_event(
                    "generate_failed",
                    f"生图第 {attempt} 次尝试失败",
                    level=logging.WARNING,
                    loop=loop,
                    tool=ToolName.GENERATE_IMAGE.value,
                    status=loop.status.value,
                    duration_ms=(time.perf_counter() - started) * 1000,
                    data={"attempt": attempt, "retryable": retryable, "prompt": prompt},
                    error=str(exc),
                )
                await self.store.publish(
                    loop,
                    EventType.ERROR,
                    {
                        "reason": str(exc),
                        "tool": ToolName.GENERATE_IMAGE.value,
                        "attempt": attempt,
                        "retryable": retryable,
                    },
                    tool=ToolName.GENERATE_IMAGE,
                )
                await self._tool_result(
                    loop,
                    ToolName.GENERATE_IMAGE,
                    {"failed": True, "error": str(exc), "attempt": attempt, "summary": "生图失败"},
                    started,
                )
                if not retryable:
                    raise LoopFailed(str(exc)) from exc
                await self._emit_text(loop, f"生图失败（第 {attempt} 次）：{exc}，正在重试一次…\n\n")
                continue

            # 成功分支
            loop.image_svg = svg
            loop.image_prompt = prompt
            elapsed = time.perf_counter() - started
            url = f"/api/loop/{loop.loop_id}/image.svg?attempt={attempt}"
            await self._tool_result(
                loop,
                ToolName.GENERATE_IMAGE,
                {
                    "url": url,
                    "prompt": prompt,
                    "attempt": attempt,
                    "summary": f"占位图已生成（{elapsed:.1f}s）",
                },
                started,
            )
            await self.store.publish(
                loop,
                EventType.IMAGE,
                {
                    "url": url,
                    "prompt": prompt,
                    "mime": "image/svg+xml",
                    "width": 800,
                    "height": 450,
                    "attempt": attempt,
                },
                tool=ToolName.GENERATE_IMAGE,
            )
            log_event(
                "image_ready",
                "占位图生成成功",
                loop=loop,
                tool=ToolName.GENERATE_IMAGE.value,
                duration_ms=elapsed * 1000,
                data={"attempt": attempt, "prompt": prompt, "url": url},
            )
            return {"attempt": attempt, "elapsed": elapsed, "url": url, "prompt": prompt}

        raise LoopFailed("生图未产出结果")

    # ---------- 收尾 / 工具函数 ----------

    async def _final_reply(self, loop: Loop, prompt: str, search_result: dict, generate: dict) -> None:
        summary = (
            "本轮已完成：\n"
            f"• 资料检索：{search_result['count']} 条\n"
            f"• 最终 prompt：{prompt}\n"
            f"• 生图：第 {generate['attempt']} 次尝试成功，模拟耗时 {generate['elapsed']:.1f}s\n"
            f"• 链路：loopId={loop.loop_id} / traceId={loop.trace_id}"
        )
        await self._emit_text(loop, summary)
        await self._finalize(loop, LoopStatus.FINISHED, None)

    async def _finalize(
        self, loop: Loop, status: LoopStatus, message: str | None
    ) -> None:
        """推进到终态：先补一句文本，再推 status 事件。"""
        if message:
            await self._emit_text(loop, message)
        await self._set_status(loop, status, status.value)
        self.store.finish_loop(loop, status)
        log_event(
            "loop_terminal",
            f"loop 进入终态 {status.value}",
            loop=loop,
            status=status.value,
            data={"stage": loop.stage, "decision": loop.decision.action if loop.decision else None},
        )

    async def _set_status(self, loop: Loop, status: LoopStatus, stage: str) -> None:
        loop.stage = stage
        await self.store.publish(loop, EventType.STATUS, {"stage": stage}, status=status)
        log_event(
            "status_change",
            f"loop 状态 -> {status.value}",
            loop=loop,
            status=status.value,
            data={"stage": stage},
        )

    async def _emit_text(self, loop: Loop, text: str) -> None:
        """按块推送 text_delta，模拟流式输出。"""
        for index in range(0, len(text), config.TEXT_CHUNK_SIZE):
            await self.store.publish(
                loop, EventType.TEXT_DELTA, {"text": text[index : index + config.TEXT_CHUNK_SIZE]}
            )
            await asyncio.sleep(config.TEXT_CHUNK_DELAY)

    async def _sleep(self, loop: Loop, seconds: float, *, interrupt_on_fail: bool = False) -> None:
        """可中断的 sleep：轮询取消标记与（生图阶段的）失败注入标记。"""
        remaining = seconds
        while remaining > 0:
            if loop.cancel_event.is_set():
                raise LoopCancelled()
            if interrupt_on_fail and self.store.has_generate_failure(loop.session_id):
                raise SimulatedToolError("模拟生图服务异常（运行中注入）")
            step = min(config.CANCEL_POLL_INTERVAL, remaining)
            await asyncio.sleep(step)
            remaining -= step

    async def _tool_start(self, loop: Loop, tool: ToolName, payload: dict) -> float:
        await self.store.publish(loop, EventType.TOOL_START, payload, tool=tool)
        log_event(
            "tool_start",
            f"工具 {tool.value} 开始",
            loop=loop,
            tool=tool.value,
            status=loop.status.value,
            data=payload,
        )
        return time.perf_counter()

    async def _tool_result(self, loop: Loop, tool: ToolName, payload: dict, started: float) -> None:
        await self.store.publish(loop, EventType.TOOL_RESULT, payload, tool=tool)
        log_event(
            "tool_result",
            f"工具 {tool.value} 结束",
            loop=loop,
            tool=tool.value,
            status=loop.status.value,
            duration_ms=(time.perf_counter() - started) * 1000,
            data=payload,
        )

    async def _cancel_tool(self, loop: Loop, tool: ToolName, started: float) -> None:
        await self._tool_result(
            loop,
            tool,
            {"cancelled": True, "summary": "已取消"},
            started,
        )
        log_event(
            "tool_cancelled",
            f"工具 {tool.value} 被取消",
            loop=loop,
            tool=tool.value,
            status=LoopStatus.CANCELLED.value,
            duration_ms=(time.perf_counter() - started) * 1000,
        )
