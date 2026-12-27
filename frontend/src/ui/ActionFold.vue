<script setup lang="ts">
import { ref, useId, onMounted, onUnmounted } from 'vue'
import { Ellipsis } from '@lucide/vue'
defineProps<{ label: string }>()
const panel = ref<HTMLElement>()
const trigger = ref<HTMLButtonElement>()
const id = useId()
const open = ref(false)
function outside(event: Event) {
  if (open.value && !panel.value?.contains(event.target as Node)) open.value = false
}
function close() {
  if (!open.value) return
  open.value = false
  trigger.value?.focus({ preventScroll: true })
}
onMounted(() => {
  document.addEventListener('pointerdown', outside)
  document.addEventListener('focusin', outside)
})
onUnmounted(() => {
  document.removeEventListener('pointerdown', outside)
  document.removeEventListener('focusin', outside)
})
</script>
<template>
  <div class="action-fold" ref="panel" @keydown.esc="close">
    <UiButton
      type="button"
      class="fold-trigger"
      ref="trigger"
      :aria-label="label"
      :title="label"
      :aria-expanded="open"
      :aria-controls="id"
      @click="open = !open"
      ><Ellipsis
    /></UiButton>
    <div :id="id" :class="{ open }" class="action-options" @click="close"><slot /></div>
  </div>
</template>
<style scoped>
.action-fold {
  position: relative;
}
.fold-trigger {
  display: none;
}
.action-options {
  display: flex;
  gap: 5px;
  align-items: center;
}
@media (max-width: 760px) {
  .fold-trigger {
    display: grid;
    place-items: center;
    border: 1px solid var(--line);
    color: var(--muted);
    background: var(--surface);
    border-radius: 50%;
    width: 38px;
    height: 38px;
  }
  .action-options {
    display: none;
  }
  .action-options.open {
    display: grid;
    position: absolute;
    top: calc(100% + 7px);
    right: 0;
    gap: 2px;
    border: 1px solid var(--line);
    background: var(--surface);
    padding: 7px;
    border-radius: 18px;
    width: 179px;
    box-shadow: var(--raised);
    z-index: 14;
    animation: ui-arrive 0.23s var(--ease-smooth);
  }
  .action-options :deep(.ui-button) {
    justify-content: flex-start;
    gap: 10px;
    width: 100%;
    min-height: 43px;
    padding: 9px 12px;
  }
}
</style>
