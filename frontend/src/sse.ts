/**
 * EventSource 封装：连接、自动重连、断线后按 Last-Event-ID/lastEventId 补发。
 *
 * 注意：浏览器的 EventSource 只能 GET 且不能自定义请求头，所以补发游标
 * 通过查询参数 lastEventId 传给后端；浏览器自身的自动重连仍会带
 * Last-Event-ID 头，后端两处都支持。
 */

import type { AgentEvent } from './types'

export type ConnectionState = 'connecting' | 'open' | 'reconnecting' | 'closed'

export interface SSEClientOptions {
  sessionId: string
  /** 当前已收到的最大 seq，重连时作为补发游标 */
  getCursor: () => number
  onEvent: (event: AgentEvent) => void
  onState: (state: ConnectionState) => void
}

const RETRY_MS = 2000

export class SSEClient {
  private source: EventSource | null = null
  private retryTimer: number | null = null
  private disposed = false

  constructor(private readonly options: SSEClientOptions) {}

  connect(): void {
    if (this.disposed) return
    this.clearTimer()
    this.closeSource()
    this.options.onState('connecting')

    const cursor = this.options.getCursor()
    const url = `/api/sse?sessionId=${encodeURIComponent(this.options.sessionId)}&lastEventId=${cursor}`
    const source = new EventSource(url)
    this.source = source

    source.onopen = () => {
      if (this.source === source) this.options.onState('open')
    }

    source.onmessage = (message: MessageEvent<string>) => {
      try {
        this.options.onEvent(JSON.parse(message.data) as AgentEvent)
      } catch (error) {
        console.warn('[sse] 无法解析事件', message.data, error)
      }
    }

    source.onerror = () => {
      if (this.source !== source) return
      // 连接异常：关闭并交给统一的退避重连，避免 EventSource 自己盲重连
      this.closeSource()
      this.scheduleRetry(RETRY_MS)
    }
  }

  /** 主动断开，delayMs 后自动重连（演示“断开连接”按钮） */
  disconnect(delayMs = 3000): void {
    if (this.disposed) return
    this.closeSource()
    this.scheduleRetry(delayMs)
  }

  dispose(): void {
    this.disposed = true
    this.clearTimer()
    this.closeSource()
    this.options.onState('closed')
  }

  private scheduleRetry(delayMs: number): void {
    if (this.disposed) return
    this.clearTimer()
    this.options.onState('reconnecting')
    this.retryTimer = window.setTimeout(() => this.connect(), delayMs)
  }

  private closeSource(): void {
    if (this.source) {
      this.source.close()
      this.source = null
    }
  }

  private clearTimer(): void {
    if (this.retryTimer !== null) {
      window.clearTimeout(this.retryTimer)
      this.retryTimer = null
    }
  }
}
