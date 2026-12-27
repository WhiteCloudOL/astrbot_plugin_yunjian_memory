<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { LoaderCircle, Square } from '@lucide/vue'

defineEmits<{ stop: [] }>()
const elapsed = ref(0)
let timer: ReturnType<typeof setInterval> | undefined
onMounted(() => {
  const start = performance.now()
  timer = setInterval(() => (elapsed.value = Math.floor((performance.now() - start) / 1000)), 1000)
})
onBeforeUnmount(() => clearInterval(timer))
</script>
<template>
  <div class="wait inset stack tight">
    <div class="row between wrap">
      <span class="row accent"><LoaderCircle class="spin" />已等待 {{ elapsed }} 秒</span>
      <UiButton type="button" class="btn small" @click="$emit('stop')"><Square />停止等待</UiButton>
    </div>
    <p class="hint">每次模型调用单独计时。停止等待后，已发出的请求仍可能执行和计费</p>
  </div>
</template>
<style scoped>
.wait {
  font-size: 13px;
}
</style>
