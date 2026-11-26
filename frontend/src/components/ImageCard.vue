<script setup lang="ts">
defineProps<{ image: { url: string; prompt: string } }>()
</script>

<template>
  <figure class="image-card">
    <img :src="image.url" :alt="image.prompt" loading="lazy" />
    <figcaption>
      <span class="image-label">生成结果 · 后端 SVG 占位图</span>
      <p class="image-prompt">{{ image.prompt }}</p>
      <a :href="image.url" target="_blank" rel="noreferrer">在新窗口打开原图</a>
    </figcaption>
  </figure>
</template>
