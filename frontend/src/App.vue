<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import Composer from './components/Composer.vue'
import MessageList from './components/MessageList.vue'
import {
  activeTurn,
  cancelLoop,
  dismissNotice,
  disconnectSSE,
  failGenerate,
  initStore,
  lastTurn,
  sendMessage,
  state,
} from './store'

const streamRef = ref<HTMLElement | null>(null)

const connectionText = computed(
  () =>
    ({
      open: 'SSE 已连接',
      connecting: '连接中',
      reconnecting: '重连中…',
      closed: '已断开',
    })[state.connection],
)

const active = computed(() => activeTurn())

onMounted(() => {
  void initStore()
})

// 有新事件时滚动到底部
watch(
  () => state.turns.reduce((total, turn) => total + turn.lastSeq, 0) + state.turns.length,
  async () => {
    await nextTick()
    const element = streamRef.value
    if (element) element.scrollTop = element.scrollHeight
  },
)

async function onSend(content: string): Promise<void> {
  await sendMessage(content)
}

async function onResend(): Promise<void> {
  const turn = lastTurn()
  await sendMessage(turn?.userContent ?? '再发一次：查一下 MCP 协议的资料')
}

async function onCancel(): Promise<void> {
  const turn = active.value
  if (turn) await cancelLoop(turn.loopId)
}
</script>

<template>
  <div class="app">
    <header class="topbar">
      <div class="brand">
        <span class="logo">A</span>
        <div class="brand-text">
          <strong>Agent 流程演示</strong>
          <small>search → confirm → generate_image</small>
        </div>
      </div>

      <div class="session">
        <span class="conn-dot" :class="state.connection" />
        <span class="conn-text">{{ connectionText }}</span>
        <code class="session-id" :title="state.sessionId">session · {{ state.sessionId.slice(-8) }}</code>
      </div>

      <div class="actions">
        <button class="btn ghost" type="button" @click="disconnectSSE">断开连接</button>
        <button class="btn ghost" type="button" @click="failGenerate">生图失败</button>
        <button class="btn ghost" type="button" @click="onResend">再发一次</button>
        <button class="btn danger" type="button" :disabled="!active" @click="onCancel">取消本轮</button>
      </div>
    </header>

    <transition name="notice">
      <div v-if="state.notice" class="notice" :class="state.noticeKind" @click="dismissNotice">
        <span>{{ state.notice }}</span>
        <span class="notice-close">✕</span>
      </div>
    </transition>

    <main ref="streamRef" class="stream">
      <MessageList />
    </main>

    <Composer :disabled="state.sending" @send="onSend" />
  </div>
</template>
