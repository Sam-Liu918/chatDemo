# Agent 对话流程演示原型

一个**极小**的 Agent 对话演示：用户发一句话，Agent 按固定顺序执行
`search（查资料）→ confirm（确认卡片）→ generate_image（生图）→ 最终回复`，
并通过 **SSE** 把每一步的过程与结果实时推给前端。

> 笔试演示原型：**不接入真实大模型与真实生图服务**，所有工具结果均为模拟数据；
> 占位图由后端拼接 SVG 生成（SVG 内写入当前 prompt）。

技术栈：Python 3.12 + FastAPI + asyncio + SSE / Vue 3 + TypeScript + Vite（原生 EventSource）/ 纯内存 dict 存储。

---

## 1. 目录结构

```
chatDemo/
├── backend/
│   ├── main.py           # FastAPI 入口：路由、SSE 端点、决策/取消/失败接口
│   ├── models.py         # Pydantic 模型：事件、决策、状态、请求/响应
│   ├── state.py          # 内存存储：会话表、loop 表、事件列表、并发规则
│   ├── agent.py          # Agent 状态机：search → confirm → generate_image
│   ├── sse.py            # SSE 连接管理、广播、按 seq 断线补发
│   ├── image.py          # 占位图 SVG 拼接（写入 prompt 文字）
│   ├── logging_conf.py   # 结构化链路日志（JSON 行）
│   ├── trace.py          # 按 traceId 检索链路：python -m backend.trace <traceId>
│   ├── config.py         # 模拟耗时等可调参数
│   ├── requirements.txt
│   ├── tests/test_flow.py
│   └── README.md         # 后端接口/事件/日志细节
└── frontend/
    ├── src/
    │   ├── types.ts      # 与后端对齐的 TS 类型（字段完全一致）
    │   ├── api.ts        # REST 调用封装
    │   ├── sse.ts        # EventSource 封装、重连、游标补发
    │   ├── store.ts      # 前端状态：会话、loop、事件归并与去重
    │   ├── App.vue
    │   ├── components/   # 消息流、工具态、确认卡片、图片、输入区
    │   └── style.css
    ├── index.html
    └── vite.config.ts    # 开发代理 /api（含 /api/sse）→ 127.0.0.1:8000
```

---

## 2. 本地启动

### 2.1 后端（端口 8000）

```powershell
cd d:\MyProjects\chatDemo
.\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt   # 首次
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --reload --port 8000
```

- 服务地址：<http://127.0.0.1:8000>
- 接口文档：<http://127.0.0.1:8000/docs>
- 健康检查：`GET /api/health`

### 2.2 前端（端口 5173）

```powershell
cd d:\MyProjects\chatDemo\frontend
npm.cmd install        # 首次
npm.cmd run dev
```

- 访问地址：<http://localhost:5173>
  （Vite 默认只监听 localhost，用 `localhost` 而不是 `127.0.0.1` 打开；本机若设了 HTTP 代理，
  用 Python 脚本直连时需 `trust_env=False`，`scripts/live_check.py` 已处理）
- Vite 已把 `/api`（含 `/api/sse`）代理到 `http://127.0.0.1:8000`，无需处理跨域。

### 2.3 后端单元测试

```powershell
cd d:\MyProjects\chatDemo
.\.venv\Scripts\python.exe -m pytest -q
```

覆盖：正常流转、修改 prompt、拒绝、等待确认/生成中取消、生图失败重试与终态、
运行中/等待确认时并发拒绝、按 seq 补发与历史接口、SSE 补发不重复。

### 2.4 联调脚本（可选）

前后端都启动后，可一键跑一遍真实 HTTP/SSE 链路（通过 Vite 代理）：

```powershell
cd d:\MyProjects\chatDemo
.\.venv\Scripts\python.exe scripts\live_check.py
```

---

## 3. 事件清单

所有事件都是 `AgentEvent`，经 SSE 以 `data:` 帧下发，同时带 `id: {seq}` 供断线补发：

```
id: 42
data: {"loopId":"loop_xxx","messageId":"msg_xxx","seq":42,"type":"tool_start", ...}
```

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `loopId` | string | 本轮 loop ID，前端据此把事件挂回对应消息卡片 |
| `messageId` | string | 本轮消息 ID |
| `seq` | number | **会话内全局递增**的事件序号，既是去重键（`loopId + seq`），也是 `Last-Event-ID` 补发游标 |
| `type` | `tool_start \| tool_result \| text_delta \| card \| image \| status \| error` | 事件类型 |
| `tool` | `search \| confirm \| generate_image`（可选） | 所属工具 |
| `status` | `LoopStatus`（可选） | 状态类事件携带 loop 新状态 |
| `payload` | object | 业务负载，见下表 |
| `timestamp` | number | 毫秒时间戳 |

### 事件明细

| 事件 `type` | `tool` | `payload` | 触发时机 |
| --- | --- | --- | --- |
| `status` | – | `{ stage }` | loop 状态变更：`running(search)`、`waiting_confirm`、`running(generate_image)`、`finished / cancelled / rejected / failed` |
| `tool_start` | `search` | `{ label, query }` | 开始查资料（模拟耗时 1~2s） |
| `tool_result` | `search` | `{ count, items[{title,source,snippet}], summary }` | 资料检索完成 |
| `tool_start` | `confirm` | `{ label, prompt }` | 进入确认阶段 |
| `card` | `confirm` | `{ cardId, title, prompt, description }` | 生成确认卡片，**流程在此挂起等待决策** |
| `tool_result` | `confirm` | `{ decision, prompt, summary }` 或 `{ cancelled: true, summary }` | 收到决策 / 被取消 |
| `tool_start` | `generate_image` | `{ label, prompt, attempt }` | 开始生图（模拟耗时 3~5s，重试时 `attempt=2`） |
| `tool_result` | `generate_image` | `{ url, prompt, attempt, summary }`（成功）<br>`{ failed: true, error, attempt, summary }`（失败）<br>`{ cancelled: true, summary }`（取消） | 生图结束 |
| `image` | `generate_image` | `{ url, prompt, mime, width, height, attempt }` | 占位图生成成功，`url` 指向 `/api/loop/{loopId}/image.svg` |
| `error` | `generate_image` | `{ reason, tool, attempt, retryable }` | 生图单次尝试失败（可能随后重试） |
| `text_delta` | – | `{ text }` | 流式文本增量（按 14 字切块），含过程说明与最终汇总 |

---

## 4. 接口清单

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `POST` | `/api/session/{sessionId}/message` | 发消息并创建 loop；body `{ "content": "..." }`；成功返回 `201 { loopId, messageId, traceId, status, createdAt }`；已有活动 loop 时返回 **409** `{"detail": "当前有任务正在处理，请等待本轮结束或取消后再发送"}` |
| `GET` | `/api/sse?sessionId=...&lastEventId=...` | SSE 长连接（`text/event-stream`），同时支持 `Last-Event-ID` 请求头；先补发缺口事件再持续推送 |
| `POST` | `/api/loop/{loopId}/decision` | 卡片决策：`{"action":"approve"}` / `{"action":"modify","prompt":"..."}` / `{"action":"reject"}`；重复提交或非等待阶段返回 409 |
| `POST` | `/api/loop/{loopId}/cancel` | 取消当前 loop；置取消标记，工具在下一个轮询点终止 |
| `POST` | `/api/loop/{loopId}/fail` | 演示用：注入生图失败（默认 2 次尝试都失败）；对已结束 loop 调用则作用于该会话下一轮 |
| `GET` | `/api/loop/{loopId}/image.svg` | 返回占位图 SVG（SVG 内写入 prompt 文字） |
| `GET` | `/api/session/{sessionId}/history` | 选做：拉取完整历史（每个 loop 的全量事件），刷新页面后恢复对话 |

---

## 5. 状态流转图

```
idle ──发消息──▶ running(searching)
                    │ 资料完成
                    ▼
              waiting_confirm ──reject──▶ rejected
                    │  ▲
              approve/modify  │ cancel
                    ▼  └────────────────┐
              running(generating)       │
              ├─成功─▶ finished          │
              ├─失败─▶ failed            │
              └─cancel─▶ cancelled ◀─────┘
```

- `waiting_confirm` 阶段后端用 `asyncio.Event` 挂起等待 decision 接口唤醒
  （同时等待取消事件，二者先到先得）。
- **取消**：loop 上置取消标记（`asyncio.Event`），模拟耗时按 100ms 轮询检查标记，
  置位后终止当前工具、推送 `tool_result{cancelled:true}` + `status(cancelled)`，不再推送后续结果。
- **生图失败**：推送 `error` + `tool_result{failed:true}`，最多重试 1 次；仍失败推
  `status(failed)` 结束本轮，释放活动 loop，会话回到空闲（`idle`）。
- 事件序号 `seq` 在**会话内全局递增**（跨 loop 连续），这样单个游标就能同时完成
  “按 loopId 去重”和“按 seq 补发”，无需两套游标。

---

## 6. 三条关键规则

### 规则一：卡片挂起时收到新消息 → 拒绝并提示，不排队

会话同一时刻只允许一个活动 loop（`running` / `waiting_confirm`）。
此时 `POST /message` 直接返回 **409 Conflict**，文案固定为
「当前有任务正在处理，请等待本轮结束或取消后再发送」。
前端收到 409 只弹提示，**不创建新消息卡片**，消息不进队列、不自动重放。

### 规则二：生图失败 → 重试 1 次，仍失败则结束本轮回到 idle

`generate_image` 最多尝试 `MAX_GENERATE_ATTEMPTS = 2` 次（首次 + 重试 1 次）：

1. 第 1 次失败：推 `error`（`retryable: true`）与 `tool_result{failed}`，再推一句
   “生图失败，正在重试…”文本，进入第 2 次；
2. 第 2 次失败：推 `error`（`retryable: false`）与 `tool_result{failed}`，
   再推 `status(failed)`，本轮结束、活动 loop 释放，会话回到 `idle`。

演示接口 `/fail` 默认注入 **2 次**失败，因此点一次即可看到完整失败分支与最终 `failed` 终态。

### 规则三：断线重连后页面如何恢复（不丢不重）

- **loop 状态不依赖客户端连接**：Agent 跑在服务端 `asyncio.Task` 里，SSE 只是观察者，
  断线期间事件照常写入 `loop.events` 与会话 `event_log`；
- **前端本地缓存**：已渲染的 `Turn`（含 `seen` 集合、`lastSeq`）留在内存，
  断开只影响接收，不清空页面；
- **后端按 seq 补发**：重连时 `EventSource` 携带 `lastEventId` 查询参数（或
  `Last-Event-ID` 头），后端只回放 `seq > cursor` 的事件；未结束的 loop 继续推送剩余事件，
  已结束的 loop 可直接补发全量历史；
- **对齐方式**：前端对每条事件执行 `loopId + seq` 去重，因此“补发 + 实时”重叠、
  或“历史接口 + SSE 首连”重叠都不会重复渲染；
- **刷新页面**：会话 ID 存在 localStorage，先 `GET /history` 回放全量事件重建页面，
  再从当前最大 `seq` 连 SSE 只收新事件。

---

## 7. 链路日志（traceId / loopId）

- 每个 loop 生成唯一 `traceId`，**与 `loopId` 一一对应**，贯穿 search / confirm /
  generate_image 全阶段；前端在每条 Agent 卡片右上角展示 `loopId · traceId`。
- 使用 Python 标准 `logging` 输出 **JSON 行**，同时写控制台与
  `backend/logs/agent.log`（2MB 轮转，可用 `AGENT_LOG_DIR` 改目录）。
- 固定字段：`ts / level / event / msg / traceId / loopId / sessionId / tool / status /
  durationMs / data / error`。

埋点节点（`event` 字段）：

| event | 埋点位置 |
| --- | --- |
| `message_created` / `message_rejected` | 消息创建成功 / 因并发被拒绝（409） |
| `loop_start` / `loop_end` | loop 启动 / 结束（含总耗时、事件数） |
| `status_change` | 任意状态变更（running / waiting_confirm / 终态） |
| `tool_start` / `tool_result` | 每次工具开始与结束（含 `durationMs`、输入输出摘要） |
| `search_done` | 资料检索完成（命中条数） |
| `card_waiting` | 卡片推送并挂起等待决策 |
| `decision_received` | 决策回传（action、prompt、等待时长） |
| `generate_failed` / `image_ready` | 生图失败一次（含 attempt、retryable）/ 占位图生成成功 |
| `cancel_requested` / `tool_cancelled` | 收到取消请求 / 工具被取消 |
| `fail_armed` | 演示接口注入生图失败 |
| `loop_terminal` | loop 终态：finished / cancelled / rejected / failed |
| `sse_connected` / `sse_disconnected` | SSE 建连（含补发游标）/ 断连 |

按 traceId 还原一次完整链路：

```powershell
cd d:\MyProjects\chatDemo
.\.venv\Scripts\python.exe -m backend.trace trace_xxxxxxxxxxxxxxxx
# 或直接搜日志文件
Select-String -Path backend\logs\agent.log -Pattern "trace_xxxxxxxxxxxxxxxx"
```

`sse_connected` / `message_rejected` 这类事件没有 loop 上下文，只带 `sessionId`，
可用 `sessionId` 反查后拿到所属 traceId。

---

## 8. 前端行为说明

- **消息流**：用户气泡 + Agent 卡片；Agent 卡片含状态徽章、四阶段进度条
  （查资料 / 确认卡片 / 生图 / 最终回复）、工具时间线（进行中 / 完成 / 已取消 / 失败 + 耗时）、
  流式文本、确认卡片、图片。
- **确认卡片**：prompt 可直接编辑；三个按钮「确认 / 修改后通过 / 拒绝」，
  决策提交成功后按钮立即置灰（后端也会对重复提交返回 409）。
- **顶部操作区**：
  - **断开连接**：主动关闭 EventSource，3 秒后自动重连；页面内容保留，重连按 seq 补发、不重复；
  - **生图失败**：调用 `/fail` 注入失败（作用于当前或下一轮生图）；
  - **再发一次**：在 loop 运行中重复发送上一条消息，用于验证 409 并发拒绝提示；
  - **取消本轮**：对活动 loop 调用 `/cancel`。
- **去重**：`store.ts` 的 `applyToTurn` 以 `loopId + seq` 判重，重连/历史回放均不会重复渲染。

---

## 9. 演示脚本（逐条自测）

| # | 操作 | 预期 |
| --- | --- | --- |
| 1 | 正常走一轮：发消息 → 卡片点「确认」 | 检索结果 → 卡片 → 生图占位图 → 最终回复；状态依次 running → waiting_confirm → running → finished |
| 2 | 卡片上修改 prompt 后点「修改后通过」 | 图片 SVG 与 `image.prompt` 显示修改后的 prompt |
| 3 | 生图过程中点「取消本轮」 | 生图工具显示「已取消」，状态 `cancelled`，不再出图、不再有后续事件 |
| 4 | 点「生图失败」再走一轮并确认 | 两次尝试均失败：两条 error、两次 generate_image 工具记录，状态 `failed` |
| 5 | loop 运行中点「再发一次」 | 后端 409，前端红色提示，桌面不新增卡片 |
| 6 | 卡片挂起时直接输入新消息发送 | 同上：409 提示，不排队、不新建卡片 |

---

## 10. 选做项完成情况

- **历史记录**：`GET /api/session/{sessionId}/history` + 前端 `loadHistory()`；
  刷新页面后先回放历史（含已结束轮次），再连 SSE 只收增量。
  实时推送中出现的是“事件增量”，历史接口提供的是“全量事件快照”，两者按 `loopId + seq` 对齐。
- **后端单元测试**：`backend/tests/test_flow.py`（11 个用例，全部通过）。
- **链路日志追踪**：见第 7 节（标准 logging + JSON 行 + `python -m backend.trace` 检索），
  未引入 Docker / Langfuse / OpenTelemetry。
