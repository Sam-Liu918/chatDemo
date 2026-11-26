<script setup lang="ts">
import { computed } from 'vue'
import ConfirmCard from './ConfirmCard.vue'
import ImageCard from './ImageCard.vue'
import ToolTimeline from './ToolTimeline.vue'
import { cancelLoop, decide, type ToolRun, type Turn } from '../store'
import type { Decision, LoopStatus, ToolName } from '../types'

const props = defineProps<{ turn: Turn }>()

const STATUS_LABEL: Record<LoopStatus, string> = {
  idle: '待开始',
  running: '执行中',
  waiting_confirm: '等待确认',
  finished: '已完成',
  cancelled: '已取消',
  rejected: '已拒绝',
  failed: '失败',
}

const PHASE_LABEL: Record<string, string> = {
  search: '查资料',
  confirm: '确认卡片',
  generate_image: '生图',
  reply: '最终回复',
}

type PhaseState = 'pending' | 'active' | 'done' | 'failed' | 'cancelled'

interface Phase {
  key: string
  label: string
  state: PhaseState
}

function toolPhase(runs: ToolRun[]): PhaseState {
  if (runs.some((run) => run.status === 'running')) return 'active'
  if (runs.some((run) => run.status === 'failed')) return 'failed'
  if (runs.some((run) => run.status === 'cancelled')) return 'cancelled'
  if (runs.length && runs.every((run) => run.status === 'done')) return 'done'
  return 'pending'
}

const phases = computed<Phase[]>(() => {
  const turn = props.turn
  const runsOf = (tool: ToolName) => turn.tools.filter((run) => run.tool === tool)

  const replyState: PhaseState =
    turn.status === 'finished'
      ? 'done'
      : turn.status === 'failed'
        ? 'failed'
        : turn.status === 'cancelled' || turn.status === 'rejected'
          ? 'cancelled'
          : turn.image
            ? 'active'
            : 'pending'

  return [
    { key: 'search', label: PHASE_LABEL.search, state: toolPhase(runsOf('search')) },
    { key: 'confirm', label: PHASE_LABEL.confirm, state: toolPhase(runsOf('confirm')) },
    {
      key: 'generate_image',
      label: PHASE_LABEL.generate_image,
      state: turn.image ? 'done' : toolPhase(runsOf('generate_image')),
    },
    { key: 'reply', label: PHASE_LABEL.reply, state: replyState },
  ]
})

const isStreaming = computed(() => props.turn.status === 'running' && !props.turn.image)
const isActive = computed(
  () => props.turn.status === 'running' || props.turn.status === 'waiting_confirm',
)

async function onCardDecide(decision: Decision): Promise<void> {
  await decide(props.turn.loopId, decision)
}

async function onCancel(): Promise<void> {
  await cancelLoop(props.turn.loopId)
}
</script>

<template>
  <article class="turn" :class="turn.status">
    <header class="turn-head">
      <span class="status-chip" :class="turn.status">{{ STATUS_LABEL[turn.status] }}</span>
      <span class="turn-id" :title="`loopId=${turn.loopId}`">
        {{ turn.loopId }} · {{ turn.traceId }}
      </span>
      <button v-if="isActive" class="btn tiny ghost" type="button" @click="onCancel">取消本轮</button>
    </header>

    <ol class="phases">
      <li v-for="(phase, index) in phases" :key="phase.key" class="phase" :class="phase.state">
        <span class="phase-index">{{ index + 1 }}</span>
        <span class="phase-label">{{ phase.label }}</span>
      </li>
    </ol>

    <ToolTimeline :runs="turn.tools" />

    <p v-if="turn.text" class="agent-text">{{ turn.text }}<span v-if="isStreaming" class="caret" /></p>

    <ConfirmCard
      v-if="turn.card"
      :card="turn.card"
      :status="turn.status"
      @decide="onCardDecide"
    />

    <ImageCard v-if="turn.image" :image="turn.image" />

    <ul v-if="turn.errors.length" class="error-list">
      <li v-for="(error, index) in turn.errors" :key="index">
        <strong>生图失败</strong>
        <span v-if="error.attempt">（第 {{ error.attempt }} 次尝试）</span>
        {{ error.message }}
      </li>
    </ul>
  </article>
</template>
