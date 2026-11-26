# 后端说明（FastAPI + asyncio + SSE）

完整需求/演示说明见仓库根目录 [README.md](../README.md)，这里只记录后端实现细节。

## 模块职责

| 文件 | 职责 |
| --- | --- |
| `main.py` | FastAPI 入口、路由、SSE 端点、依赖装配（`store` / `hub` / `runner`） |
| `models.py` | Pydantic 模型：`AgentEvent` / `Decision` / `LoopStatus` / `EventType` 与请求响应体 |
| `state.py` | 内存存储：`Session` / `Loop` / 事件列表；并发规则 `LoopBusyError`；失败注入计数 |
| `agent.py` | 状态机：search → confirm（挂起等待决策）→ generate_image（最多 2 次）→ 最终回复 |
| `sse.py` | `SSEHub`：订阅、广播、按 seq 补发、心跳 |
| `image.py` | 占位图 SVG 拼接（prompt 折行写入 SVG） |
| `logging_conf.py` | JSON 结构化链路日志（控制台 + `logs/agent.log`） |
| `trace.py` | 按 traceId 查看一次 loop 的完整链路 |
| `config.py` | 模拟耗时、重试次数、轮询间隔等参数 |

## 关键实现

### 事件序号与补发

`seq` 是**会话内全局递增**的事件序号（不是每个 loop 从 1 开始），因此单一游标即可完成两件事：

- 补发：`seq > cursor` 的事件按顺序重放（cursor 来自 `Last-Event-ID` 头或 `lastEventId` 查询参数）；
- 去重：前端以 `loopId + seq` 为键。

SSE 帧：

```
id: 42
data: {"loopId":"loop_xxx","messageId":"msg_xxx","seq":42,"type":"card", ...}
```

`SSEHub.stream()` 的流程：**先订阅队列 → 再回放历史 → 再消费队列**，回放与实时共用同一个 `cursor`，
`seq <= cursor` 直接丢弃，所以不会漏事件也不会重复推送。

### 并发规则

`InMemoryStore.create_loop()` 检查 `session.active_loop_id` 指向的 loop 是否处于
`running / waiting_confirm`，是则抛 `LoopBusyError` → 接口返回 **409**，文案固定为
`当前有任务正在处理，请等待本轮结束或取消后再发送`。**没有队列**，消息直接丢弃。

### 取消

- `POST /cancel` 置 `loop.cancel_event`；
- 模拟耗时由 `AgentRunner._sleep()` 每 `CANCEL_POLL_INTERVAL`（100ms）检查一次标记；
- 检查到后抛 `LoopCancelled`，当前工具补一条 `tool_result{cancelled:true}`，
  再推文本与 `status(cancelled)`，流程终止，不再推送后续事件；
- 卡片挂起阶段同时等待 `decision_event` 与 `cancel_event`，取消能立即唤醒。

### 生图失败

- `POST /fail` 给会话注入 `MAX_GENERATE_ATTEMPTS`（2）次失败（`session.fail_generate_attempts`）；
  对已结束的 loop 调用时同样作用于该会话下一轮；
- `generate_image` 每次尝试开始消费一次注入；模拟耗时中途检测到注入则立即中断；
- 单次失败推 `error{retryable}` + `tool_result{failed}`，最多尝试 2 次，仍失败抛 `LoopFailed`，
  推 `status(failed)`，`finish_loop()` 释放活动 loop 并清空注入标记。

### 断线重连

loop 跑在服务端 `asyncio.Task` 中，SSE 只是观察者：断线期间事件仍写入
`loop.events` / `session.event_log`；重连后按游标补发。已结束的 loop 的全量事件也可通过
`GET /api/session/{id}/history` 获取。

## 接口速查

```
POST /api/session/{sessionId}/message     发消息（409 = 有活动 loop）
GET  /api/sse?sessionId=..&lastEventId=.. SSE 长连接（也支持 Last-Event-ID 头）
POST /api/loop/{loopId}/decision          approve / modify(prompt) / reject
POST /api/loop/{loopId}/cancel            取消本轮
POST /api/loop/{loopId}/fail              注入生图失败（演示用）
GET  /api/loop/{loopId}/image.svg         占位图
GET  /api/session/{sessionId}/history     完整历史
GET  /api/health                          健康检查
```

## 链路日志

每个 loop 生成唯一 `traceId`（与 `loopId` 一一对应），一行一条 JSON，默认写入
`backend/logs/agent.log`（2MB × 3 轮转，`AGENT_LOG_DIR` 可改目录）。

```powershell
.\.venv\Scripts\python.exe -m backend.trace trace_xxxxxxxx
Select-String -Path backend\logs\agent.log -Pattern "trace_xxxxxxxx"
```

## 测试

```powershell
cd d:\MyProjects\chatDemo
.\.venv\Scripts\python.exe -m pytest -q          # 11 个用例
.\.venv\Scripts\python.exe scripts\live_check.py # 前后端都启动后跑真实 HTTP/SSE 链路
```
