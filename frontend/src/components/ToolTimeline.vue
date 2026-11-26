<script setup lang="ts">
import type { ToolRun } from '../store'
import type { ToolName } from '../types'

defineProps<{ runs: ToolRun[] }>()

const TOOL_LABEL: Record<ToolName, string> = {
  search: 'search · 查资料',
  confirm: 'confirm · 确认卡片',
  generate_image: 'generate_image · 生图',
}

const RUN_LABEL: Record<ToolRun['status'], string> = {
  running: '进行中',
  done: '完成',
  cancelled: '已取消',
  failed: '失败',
}

function duration(run: ToolRun): string {
  if (!run.endedAt || run.endedAt < run.startedAt) return ''
  const ms = run.endedAt - run.startedAt
  return ms >= 1000 ? `${(ms / 1000).toFixed(1)}s` : `${ms}ms`
}
</script>

<template>
  <ul v-if="runs.length" class="timeline">
    <li v-for="run in runs" :key="run.key" class="tool" :class="run.status">
      <span class="tool-dot" />
      <div class="tool-body">
        <div class="tool-head">
          <span class="tool-name">{{ TOOL_LABEL[run.tool] }}</span>
          <span v-if="run.attempt" class="tag">第 {{ run.attempt }} 次</span>
          <span class="tool-status" :class="run.status">{{ RUN_LABEL[run.status] }}</span>
          <span v-if="duration(run)" class="tool-duration">{{ duration(run) }}</span>
        </div>

        <p v-if="run.summary" class="tool-summary">{{ run.summary }}</p>

        <ul v-if="run.items?.length" class="search-results">
          <li v-for="item in run.items" :key="item.title">
            <div class="search-title">
              <strong>{{ item.title }}</strong>
              <code>{{ item.source }}</code>
            </div>
            <p>{{ item.snippet }}</p>
          </li>
        </ul>

        <p v-if="run.error" class="tool-error">{{ run.error }}</p>
      </div>
    </li>
  </ul>
</template>
