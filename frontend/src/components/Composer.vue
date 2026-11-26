<script setup lang="ts">
import { ref } from 'vue'

const props = defineProps<{ disabled?: boolean }>()
const emit = defineEmits<{ (event: 'send', text: string): void }>()

const draft = ref('')

function submit(): void {
  const text = draft.value.trim()
  if (!text || props.disabled) return
  emit('send', text)
  draft.value = ''
}

function onKeydown(event: KeyboardEvent): void {
  if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
    event.preventDefault()
    submit()
  }
}
</script>

<template>
  <footer class="composer">
    <div class="composer-inner">
      <textarea
        v-model="draft"
        rows="1"
        placeholder="描述你想生成的图片，Enter 发送，Shift + Enter 换行"
        @keydown="onKeydown"
      />
      <button class="btn primary" type="button" :disabled="disabled || !draft.trim()" @click="submit">
        {{ disabled ? '发送中…' : '发送' }}
      </button>
    </div>
    <p class="composer-hint">
      运行中或等待确认时再发消息，后端会返回 409 并提示，不排队、不新建卡片。
    </p>
  </footer>
</template>
