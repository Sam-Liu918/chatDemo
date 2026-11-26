/**
 * 与后端 backend/models.py 严格对齐的类型定义（字段名保持 camelCase）。
 */

export type EventType =
  | 'tool_start' // 工具开始
  | 'tool_result' // 工具结果
  | 'text_delta' // 文本增量
  | 'card' // 确认卡片
  | 'image' // 生成的图片
  | 'status' // loop 整体状态变更
  | 'error' // 失败

export type LoopStatus =
  | 'idle'
  | 'running'
  | 'waiting_confirm'
  | 'finished'
  | 'cancelled'
  | 'rejected'
  | 'failed'

export type ToolName = 'search' | 'confirm' | 'generate_image'

export interface AgentEvent {
  loopId: string
  messageId: string
  /** 会话内全局递增序号：用于去重与断线补发 */
  seq: number
  type: EventType
  tool?: ToolName
  status?: LoopStatus
  payload: Record<string, unknown>
  timestamp: number
}

export type Decision =
  | { action: 'approve' }
  | { action: 'modify'; prompt: string }
  | { action: 'reject' }

export interface MessageResponse {
  loopId: string
  messageId: string
  traceId: string
  status: LoopStatus
  createdAt: number
}

export interface ActionResponse {
  ok: boolean
  loopId: string
  status: LoopStatus
  detail?: string | null
}

export interface SearchItem {
  title: string
  source: string
  snippet: string
}

export interface LoopHistoryItem {
  loopId: string
  messageId: string
  traceId: string
  content: string
  status: LoopStatus
  createdAt: number
  events: AgentEvent[]
}

export interface SessionHistory {
  sessionId: string
  activeLoopId: string | null
  loops: LoopHistoryItem[]
}
