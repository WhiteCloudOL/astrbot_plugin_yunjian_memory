<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ChevronLeft, ChevronRight } from '@lucide/vue'
import { numberText } from '../format'
const props = defineProps<{ total: number; page: number; size: number; busy?: boolean }>()
const emit = defineEmits<{ change: [page: number] }>()
const count = computed(() => Math.max(1, Math.ceil(props.total / props.size)))
const value = ref(props.page)
watch(
  () => props.page,
  (n) => (value.value = n),
)
function jump(n: number) {
  value.value = Number.isSafeInteger(n) ? Math.min(count.value, Math.max(1, n)) : props.page
  if (value.value !== props.page) emit('change', value.value)
}
</script>
<template>
  <div class="pagination row between wrap">
    <span>共 {{ numberText(total) }} 条</span>
    <div class="row">
      <UiButton
        type="button"
        class="icon-btn"
        aria-label="上一页"
        :disabled="busy || page <= 1"
        @click="jump(page - 1)"
      >
        <ChevronLeft />
      </UiButton>
      <UiInput
        v-model.number="value"
        type="number"
        aria-label="跳转页码"
        :min="1"
        :max="count"
        :disabled="busy"
        @change="jump(value)"
        @keydown.enter.prevent="jump(value)"
      />
      <span>/ {{ numberText(count) }}</span>
      <UiButton
        type="button"
        class="icon-btn"
        aria-label="下一页"
        :disabled="busy || page >= count"
        @click="jump(page + 1)"
      >
        <ChevronRight />
      </UiButton>
    </div>
  </div>
</template>
