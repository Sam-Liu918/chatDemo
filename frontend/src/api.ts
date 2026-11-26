/** REST 调用封装：发消息、决策、取消、模拟失败、历史。SSE 走 sse.ts。 */

import type {
  ActionResponse,
  Decision,
  MessageResponse,
  SessionHistory,
} from './types'

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message)
    this.name = 'ApiError'
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, {
    headers: { 'Content-Type': 'application/json' },
    ...init,
  })

  if (!response.ok) {
    let detail = `${response.status} ${response.statusText}`
    try {
      const data = (await response.json()) as { detail?: unknown }
      if (typeof data?.detail === 'string') detail = data.detail
      else if (data?.detail) detail = JSON.stringify(data.detail)
    } catch {
      /* 响应体不是 JSON 时保留状态码文案 */
    }
    throw new ApiError(response.status, detail)
  }

  return (await response.json()) as T
}

export const api = {
  sendMessage(sessionId: string, content: string): Promise<MessageResponse> {
    return request<MessageResponse>(`/api/session/${encodeURIComponent(sessionId)}/message`, {
      method: 'POST',
      body: JSON.stringify({ content }),
    })
  },

  decide(loopId: string, decision: Decision): Promise<ActionResponse> {
    return request<ActionResponse>(`/api/loop/${loopId}/decision`, {
      method: 'POST',
      body: JSON.stringify(decision),
    })
  },

  cancel(loopId: string): Promise<ActionResponse> {
    return request<ActionResponse>(`/api/loop/${loopId}/cancel`, { method: 'POST' })
  },

  fail(loopId: string): Promise<ActionResponse> {
    return request<ActionResponse>(`/api/loop/${loopId}/fail`, { method: 'POST' })
  },

  history(sessionId: string): Promise<SessionHistory> {
    return request<SessionHistory>(`/api/session/${encodeURIComponent(sessionId)}/history`)
  },
}
