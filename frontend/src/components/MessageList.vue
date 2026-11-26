<script setup lang="ts">
import AgentTurn from './AgentTurn.vue'
import { sendMessage, state } from '../store'

const examples = [
  '画一只在赛博城市霓虹街头奔跑的猫',
  '生成一张雨夜东京街头的插画',
  '一只戴墨镜的橘猫，蒸汽波风格',
]

function useExample(text: string): void {
  void sendMessage(text)
}
</script>

<template>
  <div class="stream-inner">
    <section v-if="!state.turns.length" class="empty">
      <h1>Agent 流程演示</h1>
      <p>
        发送一句话，Agent 会按固定顺序执行：<strong>search</strong> 查资料 →
        <strong>confirm</strong> 等待你确认卡片 → <strong>generate_image</strong> 生图 →
        最终回复。所有工具结果均为模拟数据。
      </p>
      <div class="examples">
        <button
          v-for="example in examples"
          :key="example"
          class="chip"
          type="button"
          @click="useExample(example)"
        >
          {{ example }}
        </button>
      </div>
      <p v-if="state.loadingHistory" class="loading">正在恢复历史对话…</p>
    </section>

    <template v-for="turn in state.turns" :key="turn.loopId">
      <div class="msg user">
        <div class="bubble user-bubble">{{ turn.userContent }}</div>
      </div>
      <div class="msg agent">
        <AgentTurn :turn="turn" />
      </div>
    </template>
  </div>
</template>
