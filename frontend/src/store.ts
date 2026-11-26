/**
 * 前端状态：会话、loop、消息渲染数据。
 *
 * 核心约定：
 * - 所有“服务端事实”都通过事件（SSE 或历史接口）落到 Turn 上，只有用户消息
 *   由 POST /message 的响应创建卡片；
 * - 事件按 `loopId + seq` 去重，因此“断线重连补发 + 历史全量回放”都不会重复渲染；
 * - 连接断开不影响后端 loop，重连时用 `lastEventSeq` 作为游标补齐缺口。
 */

import { reactive } from 'vue'
import { api, ApiError } from './api'
import { SSEClient, type ConnectionState } from './sse'
import type { AgentEvent, Decision, LoopStatus, SearchItem, ToolName } from './types'

export interface ToolRun {
  key: string
  tool: ToolName
  attempt?: number
  status: 'running' | 'done' | 'cancelled' | 'failed'
  startedAt: number
  endedAt?: number
  summary?: string
  items?: SearchItem[]
  cancelled?: boolean
  error?: string
}

export interface CardState {
  prompt: string
  title: string
  description?: string
  decided: boolean
  decision?: Decision['action']
}

export interface Turn {
  loopId: string
  messageId: string
  traceId: string
  userContent: string
  createdAt: number
  status: LoopStatus
  stage: string
  text: string
  tools: ToolRun[]
  card?: CardState
  image?: { url: string; prompt: string }
  errors: { message: string; attempt?: number }[]
  /** 已应用的 seq，用于去重 */
  seen: Set<number>
  lastSeq: number
}

interface TurnSeed {
  loopId: string
  messageId: string
  traceId: string
  userContent: string
  createdAt: number
}

const SESSION_KEY = 'agent-demo.sessionId'

function createSessionId(): string {
  return `sess_${Math.random().toString(36).slice(2, 10)}${Date.now().toString(36)}`
}

function loadSessionId(): string {
  try {
    const stored = window.localStorage.getItem(SESSION_KEY)
    if (stored) return stored
    const created = createSessionId()
    window.localStorage.setItem(SESSION_KEY, created)
    return created
  } catch {
    return createSessionId()
  }
}

export const state = reactive({
  sessionId: loadSessionId(),
  connection: 'connecting' as ConnectionState,
  turns: [] as Turn[],
  notice: '',
  noticeKind: 'info' as 'info' | 'error',
  sending: false,
  loadingHistory: false,
  /** 已收到的最大 seq：重连时作为补发游标 */
  lastEventSeq: 0,
})

/** 事件先于 POST 响应到达时的暂存区（按 loopId 归集） */
const pending = new Map<string, AgentEvent[]>()

let client: SSEClient | null = null
let noticeTimer: number | undefined

// ------------------------------------------------------------------ 通知

export function notify(kind: 'info' | 'error', message: string): void {
  state.notice = message
  state.noticeKind = kind
  window.clearTimeout(noticeTimer)
  noticeTimer = window.setTimeout(() => {
    state.notice = ''
  }, 6000)
}

export function dismissNotice(): void {
  state.notice = ''
}

// ------------------------------------------------------------------ 事件归并

export function applyEvent(event: AgentEvent): void {
  const turn = state.turns.find((item) => item.loopId === event.loopId)
  if (!turn) {
    const queue = pending.get(event.loopId) ?? []
    queue.push(event)
    pending.set(event.loopId, queue)
    if (event.seq > state.lastEventSeq) state.lastEventSeq = event.seq
    return
  }
  applyToTurn(turn, event)
}

function applyToTurn(turn: Turn, event: AgentEvent): void {
  if (turn.seen.has(event.seq)) return
  turn.seen.add(event.seq)
  turn.lastSeq = Math.max(turn.lastSeq, event.seq)
  if (event.seq > state.lastEventSeq) state.lastEventSeq = event.seq

  const payload = event.payload ?? {}

  switch (event.type) {
    case 'status': {
      if (event.status) turn.status = event.status
      turn.stage = String(payload.stage ?? turn.stage)
      break
    }
    case 'tool_start': {
      turn.tools.push({
        key: `${event.tool}-${event.seq}`,
        tool: event.tool ?? 'search',
        attempt: typeof payload.attempt === 'number' ? payload.attempt : undefined,
        status: 'running',
        startedAt: event.timestamp,
        summary: typeof payload.label === 'string' ? payload.label : undefined,
      })
      break
    }
    case 'tool_result': {
      // 匹配同一工具最近的“进行中”记录（重试时会有多条 generate_image）
      const run = [...turn.tools]
        .reverse()
        .find((item) => item.tool === event.tool && item.status === 'running')
      if (run) {
        run.endedAt = event.timestamp
        if (payload.cancelled === true) {
          run.status = 'cancelled'
          run.cancelled = true
          run.summary = typeof payload.summary === 'string' ? payload.summary : '已取消'
        } else if (payload.failed === true || typeof payload.error === 'string') {
          run.status = 'failed'
          run.error = typeof payload.error === 'string' ? payload.error : '失败'
          run.summary = typeof payload.summary === 'string' ? payload.summary : '失败'
        } else {
          run.status = 'done'
          if (typeof payload.summary === 'string') run.summary = payload.summary
        }
        if (Array.isArray(payload.items)) run.items = payload.items as SearchItem[]
        // 历史回放时用于恢复卡片决策状态
        if (turn.card && typeof payload.decision === 'string') {
          turn.card.decided = true
          turn.card.decision = payload.decision as Decision['action']
        }
      }
      break
    }
    case 'text_delta': {
      turn.text += String(payload.text ?? '')
      break
    }
    case 'card': {
      turn.card = {
        prompt: String(payload.prompt ?? ''),
        title: String(payload.title ?? '确认'),
        description: typeof payload.description === 'string' ? payload.description : undefined,
        decided: false,
      }
      break
    }
    case 'image': {
      turn.image = {
        url: String(payload.url ?? ''),
        prompt: String(payload.prompt ?? ''),
      }
      break
    }
    case 'error': {
      turn.errors.push({
        message: String(payload.reason ?? '未知错误'),
        attempt: typeof payload.attempt === 'number' ? payload.attempt : undefined,
      })
      break
    }
  }
}

function ensureTurn(seed: TurnSeed): Turn {
  const existing = state.turns.find((item) => item.loopId === seed.loopId)
  if (existing) return existing

  const turn: Turn = reactive({
    ...seed,
    status: 'running' as LoopStatus,
    stage: 'created',
    text: '',
    tools: [],
    errors: [],
    seen: new Set<number>(),
    lastSeq: 0,
  }) as Turn

  state.turns.push(turn)
  state.turns.sort((a, b) => a.createdAt - b.createdAt)

  const queued = pending.get(seed.loopId)
  if (queued) {
    pending.delete(seed.loopId)
    queued.forEach((event) => applyToTurn(turn, event))
  }
  return turn
}

// ------------------------------------------------------------------ 查询

export function findTurn(loopId: string): Turn | undefined {
  return state.turns.find((item) => item.loopId === loopId)
}

export function activeTurn(): Turn | undefined {
  return [...state.turns]
    .reverse()
    .find((item) => item.status === 'running' || item.status === 'waiting_confirm')
}

export function lastTurn(): Turn | undefined {
  return state.turns[state.turns.length - 1]
}

// ------------------------------------------------------------------ 操作

export async function sendMessage(content: string): Promise<boolean> {
  const text = content.trim()
  if (!text || state.sending) return false

  state.sending = true
  try {
    const result = await api.sendMessage(state.sessionId, text)
    ensureTurn({
      loopId: result.loopId,
      messageId: result.messageId,
      traceId: result.traceId,
      userContent: text,
      createdAt: result.createdAt,
    })
    return true
  } catch (error) {
    if (error instanceof ApiError && error.status === 409) {
      // 并发规则：不排队，不新建卡片，只提示
      notify('error', error.message)
    } else {
      notify('error', `发送失败：${(error as Error).message}`)
    }
    return false
  } finally {
    state.sending = false
  }
}

export async function decide(loopId: string, decision: Decision): Promise<void> {
  const turn = findTurn(loopId)
  try {
    await api.decide(loopId, decision)
    if (turn?.card) {
      turn.card.decided = true
      turn.card.decision = decision.action
      if (decision.action === 'modify') turn.card.prompt = decision.prompt
    }
  } catch (error) {
    notify('error', `决策提交失败：${(error as Error).message}`)
  }
}

export async function cancelLoop(loopId: string): Promise<void> {
  try {
    const result = await api.cancel(loopId)
    notify('info', result.detail ?? '已发送取消请求')
  } catch (error) {
    notify('error', `取消失败：${(error as Error).message}`)
  }
}

export async function failGenerate(): Promise<void> {
  const target = activeTurn() ?? lastTurn()
  if (!target) {
    notify('error', '还没有任何 loop，请先发送一条消息再触发失败分支')
    return
  }
  try {
    const result = await api.fail(target.loopId)
    notify('info', result.detail ?? '已注入生图失败')
  } catch (error) {
    notify('error', `注入失败：${(error as Error).message}`)
  }
}

export function disconnectSSE(): void {
  if (!client) return
  client.disconnect(3000)
  notify('info', 'SSE 连接已断开，3 秒后自动重连；页面内容保留，重连按 seq 补发')
}

// ------------------------------------------------------------------ 初始化

async function loadHistory(): Promise<void> {
  state.loadingHistory = true
  try {
    const history = await api.history(state.sessionId)
    for (const item of history.loops) {
      const turn = ensureTurn({
        loopId: item.loopId,
        messageId: item.messageId,
        traceId: item.traceId,
        userContent: item.content,
        createdAt: item.createdAt,
      })
      item.events.forEach((event) => applyToTurn(turn, event))
      // 后端快照优先，避免个别状态事件缺失
      turn.status = item.status
    }
    state.turns.sort((a, b) => a.createdAt - b.createdAt)
  } catch (error) {
    console.warn('[store] 加载历史失败', error)
  } finally {
    state.loadingHistory = false
  }
}

export async function initStore(): Promise<void> {
  // 先拉历史恢复页面（含已结束轮次），再连 SSE 从游标处补发
  await loadHistory()
  client = new SSEClient({
    sessionId: state.sessionId,
    getCursor: () => state.lastEventSeq,
    onEvent: applyEvent,
    onState: (next) => {
      state.connection = next
    },
  })
  client.connect()
}
