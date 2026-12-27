<script setup lang="ts">
import { onMounted, onBeforeUnmount, ref, useId } from 'vue'
import { X } from '@lucide/vue'
defineProps<{ title: string; side?: boolean; busy?: boolean; wide?: boolean }>()
const emit = defineEmits<{ close: [] }>()
const label = useId()
const dialog = ref<HTMLDialogElement>()
const backdrop = ref(false)
onMounted(() => dialog.value?.showModal())
onBeforeUnmount(() => dialog.value?.close())
</script>
<template>
  <dialog
    ref="dialog"
    :class="{ drawer: side, wide }"
    :aria-labelledby="label"
    @cancel.prevent="!busy && emit('close')"
    @pointerdown="backdrop = $event.target === dialog"
    @click.self="backdrop && !busy && emit('close')"
  >
    <div class="dialog-shell">
      <header class="row between">
        <h2 :id="label">{{ title }}</h2>
        <UiButton
          type="button"
          class="icon-btn ghost"
          aria-label="关闭"
          :disabled="busy"
          @click="emit('close')"
        >
          <X />
        </UiButton>
      </header>
      <div class="dialog-content stack" tabindex="0"><slot /></div>
      <footer v-if="$slots.footer" class="row wrap"><slot name="footer" /></footer>
    </div>
  </dialog>
</template>
