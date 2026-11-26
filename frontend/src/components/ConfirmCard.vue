<script setup lang="ts">
import { computed, ref, useId, watch } from 'vue'
import type { CardState } from '../store'
import type { Decision, LoopStatus } from '../types'

const props = defineProps<{ card: CardState; status: LoopStatus }>()
const emit = defineEmits<{ (event: 'decide', decision: Decision): void }>()

// 多轮卡片同屏，label/for 必须唯一
const fieldId = `prompt-draft-${useId()}`

const draft = ref(props.card.prompt)

watch(
  () => props.card.prompt,
  (value) => {
    draft.value = value
  },
)

// 决策后按钮置灰，防止重复提交；loop 不在等待确认时同样锁定
const locked = computed(() => props.card.decided || props.status !== 'waiting_confirm')
const canModify = computed(() => draft.value.trim().length > 0 && draft.value.trim() !== props.card.prompt)

const DECISION_LABEL: Record<Decision['action'], string> = {
  approve: '已确认',
  modify: '已修改后通过',
  reject: '已拒绝',
}

function approve(): void {
  if (locked.value) return
  emit('decide', { action: 'approve' })
}

function approveWithModify(): void {
  if (locked.value) return
  emit('decide', { action: 'modify', prompt: draft.value.trim() })
}

function reject(): void {
  if (locked.value) return
  emit('decide', { action: 'reject' })
}
</script>

<template>
  <section class="confirm-card" :class="{ locked }">
    <header class="card-head">
      <span class="card-badge">需要确认</span>
      <strong>{{ card.title }}</strong>
      <span v-if="card.decided && card.decision" class="card-decision">
        {{ DECISION_LABEL[card.decision] }}
      </span>
      <span v-else-if="!locked" class="card-waiting">等待你的决策</span>
    </header>

    <p v-if="card.description" class="card-desc">{{ card.description }}</p>

    <label class="card-label" :for="fieldId">Prompt（可直接编辑，再点“修改后通过”）</label>
    <textarea :id="fieldId" v-model="draft" rows="3" :disabled="locked" />

    <div class="card-actions">
      <button class="btn primary" type="button" :disabled="locked" @click="approve">确认</button>
      <button class="btn" type="button" :disabled="locked || !canModify" @click="approveWithModify">
        修改后通过
      </button>
      <button class="btn danger" type="button" :disabled="locked" @click="reject">拒绝</button>
    </div>
  </section>
</template>
