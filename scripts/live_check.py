"""联调脚本：通过 Vite 代理（默认 http://127.0.0.1:5173）验证 REST + SSE 全链路。

用法（前后端都启动后）：
    .\\.venv\\Scripts\\python.exe scripts\\live_check.py
可选：python scripts/live_check.py http://127.0.0.1:8000  （直连后端）
"""

import asyncio
import json
import sys
import time

import httpx

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:5173"


async def wait_for(predicate, timeout, label=""):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        await asyncio.sleep(0.05)
    print(f"!! timeout waiting {label}")
    return False


def of(events, loop_id, type_, **extra):
    out = [e for e in events if e["loopId"] == loop_id and e["type"] == type_]
    for key, value in extra.items():
        out = [e for e in out if e.get(key) == value]
    return out


async def listen(client, session_id, bucket, cursor=0):
    async with client.stream(
        "GET", f"/api/sse?sessionId={session_id}&lastEventId={cursor}"
    ) as resp:
        async for line in resp.aiter_lines():
            if line.startswith("data: "):
                bucket.append(json.loads(line[6:]))


async def main():
    async with httpx.AsyncClient(base_url=BASE, timeout=60, trust_env=False) as client:
        session = f"e2e-{int(time.time())}"
        events = []
        task = asyncio.create_task(listen(client, session, events))
        await asyncio.sleep(0.4)

        resp = await client.post(
            f"/api/session/{session}/message", json={"content": "画一只赛博朋克风格的猫"}
        )
        print("1) message:", resp.status_code, resp.json()["loopId"])
        loop_id = resp.json()["loopId"]

        busy = await client.post(f"/api/session/{session}/message", json={"content": "再发一次"})
        print("2) busy(409):", busy.status_code, busy.json()["detail"])

        assert await wait_for(lambda: of(events, loop_id, "card"), 12, "card")
        print("3) card prompt:", of(events, loop_id, "card")[0]["payload"]["prompt"][:26], "...")

        again = await client.post(f"/api/session/{session}/message", json={"content": "卡片挂起时再发"})
        print("4) busy while waiting_confirm:", again.status_code)

        decision = await client.post(f"/api/loop/{loop_id}/decision", json={"action": "approve"})
        print("5) decision:", decision.status_code, decision.json()["detail"])

        ok = await wait_for(lambda: of(events, loop_id, "status", status="finished"), 20, "finished")
        print("6) finished:", ok, "| events:", len([e for e in events if e["loopId"] == loop_id]))

        seqs = [e["seq"] for e in events if e["loopId"] == loop_id]
        print("7) seq monotonic:", seqs == sorted(seqs), "| first/last:", seqs[0], seqs[-1])

        image = await client.get(f"/api/loop/{loop_id}/image.svg")
        print(
            "8) svg:",
            image.status_code,
            "| bytes:",
            len(image.text),
            "| prompt in svg:",
            "赛博朋克" in image.text,
        )

        # ---------- 修改后通过 ----------
        session2 = session + "-modify"
        events2 = []
        task2 = asyncio.create_task(listen(client, session2, events2))
        await asyncio.sleep(0.3)
        resp = await client.post(f"/api/session/{session2}/message", json={"content": "一只橘猫"})
        loop2 = resp.json()["loopId"]
        assert await wait_for(lambda: of(events2, loop2, "card"), 12, "card2")
        modified = "一只戴墨镜的橘猫，蒸汽波风格，粉紫天空"
        await client.post(f"/api/loop/{loop2}/decision", json={"action": "modify", "prompt": modified})
        assert await wait_for(lambda: of(events2, loop2, "status", status="finished"), 20, "finished2")
        img_event = of(events2, loop2, "image")[0]
        svg2 = await client.get(f"/api/loop/{loop2}/image.svg")
        print(
            "9) modify -> image prompt:",
            img_event["payload"]["prompt"] == modified,
            "| svg:",
            "蒸汽波" in svg2.text,
        )

        # ---------- 生图中取消 ----------
        session3 = session + "-cancel"
        events3 = []
        task3 = asyncio.create_task(listen(client, session3, events3))
        await asyncio.sleep(0.3)
        resp = await client.post(f"/api/session/{session3}/message", json={"content": "雨夜东京街头"})
        loop3 = resp.json()["loopId"]
        assert await wait_for(lambda: of(events3, loop3, "card"), 12, "card3")
        await client.post(f"/api/loop/{loop3}/decision", json={"action": "approve"})
        assert await wait_for(
            lambda: of(events3, loop3, "tool_start", tool="generate_image"), 10, "gen3"
        )
        await asyncio.sleep(0.3)
        cancel = await client.post(f"/api/loop/{loop3}/cancel")
        print("10) cancel:", cancel.status_code, cancel.json()["detail"])
        cancelled = await wait_for(
            lambda: of(events3, loop3, "status", status="cancelled"), 10, "cancelled"
        )
        cancelled_tool = [
            e
            for e in of(events3, loop3, "tool_result", tool="generate_image")
            if e["payload"].get("cancelled")
        ]
        print(
            "11) cancelled:",
            cancelled,
            "| tool cancelled:",
            bool(cancelled_tool),
            "| image events:",
            len(of(events3, loop3, "image")),
        )

        # ---------- 生图失败（重试 1 次后 failed） ----------
        session4 = session + "-fail"
        events4 = []
        task4 = asyncio.create_task(listen(client, session4, events4))
        await asyncio.sleep(0.3)
        resp = await client.post(f"/api/session/{session4}/message", json={"content": "失败分支测试"})
        loop4 = resp.json()["loopId"]
        assert await wait_for(lambda: of(events4, loop4, "card"), 12, "card4")
        armed = await client.post(f"/api/loop/{loop4}/fail")
        print("12) fail armed:", armed.status_code, armed.json()["detail"])
        await client.post(f"/api/loop/{loop4}/decision", json={"action": "approve"})
        failed = await wait_for(lambda: of(events4, loop4, "status", status="failed"), 20, "failed")
        print(
            "13) failed:",
            failed,
            "| errors:",
            len(of(events4, loop4, "error")),
            "| gen attempts:",
            len(of(events4, loop4, "tool_start", tool="generate_image")),
            "| image events:",
            len(of(events4, loop4, "image")),
        )

        # ---------- 拒绝 ----------
        session5 = session + "-reject"
        events5 = []
        task5 = asyncio.create_task(listen(client, session5, events5))
        await asyncio.sleep(0.3)
        resp = await client.post(f"/api/session/{session5}/message", json={"content": "拒绝分支"})
        loop5 = resp.json()["loopId"]
        assert await wait_for(lambda: of(events5, loop5, "card"), 12, "card5")
        await client.post(f"/api/loop/{loop5}/decision", json={"action": "reject"})
        rejected = await wait_for(lambda: of(events5, loop5, "status", status="rejected"), 10, "rejected")
        print("14) rejected:", rejected, "| image events:", len(of(events5, loop5, "image")))

        # ---------- 断线补发（mid-way 游标） + 历史 ----------
        history = (await client.get(f"/api/session/{session}/history")).json()
        all_events = history["loops"][0]["events"]
        cursor = all_events[len(all_events) // 2]["seq"]
        expected = [e for e in all_events if e["seq"] > cursor]
        replay = []

        async def replay_stream():
            async with client.stream(
                "GET", f"/api/sse?sessionId={session}&lastEventId={cursor}"
            ) as resp:
                async for line in resp.aiter_lines():
                    if line.startswith("data: "):
                        replay.append(json.loads(line[6:]))
                        if len(replay) >= len(expected):
                            return

        try:
            await asyncio.wait_for(replay_stream(), timeout=5)
        except asyncio.TimeoutError:
            pass
        print(
            "15) replay from cursor:",
            [e["seq"] for e in replay] == [e["seq"] for e in expected],
            "| count:",
            len(replay),
            "/",
            len(expected),
            "| history events:",
            len(all_events),
        )

        keys = [(e["loopId"], e["seq"]) for e in all_events]
        print("16) dedup keys unique:", len(keys) == len(set(keys)))

        for t in (task, task2, task3, task4, task5):
            t.cancel()

        print("\n全部检查脚本执行完毕")


if __name__ == "__main__":
    asyncio.run(main())
