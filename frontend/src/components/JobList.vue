<script setup lang="ts">
import { RotateCcw } from '@lucide/vue'
import { stamp } from '../format'
import { taskLabels, type Job } from '../types'
import { mutation } from '../workspace'
defineProps<{ items: Job[]; retryable?: boolean }>()
defineEmits<{ retry: [id: number] }>()
const status = { pending: '等待', running: '运行中', done: '完成', failed: '失败' }
</script>
<template>
  <div class="job-list">
    <div v-for="j of items" :key="j.id" class="job">
      <div class="row">
        <span class="grow">{{ taskLabels[j.kind] || j.kind }}</span>
        <time class="hint">{{ stamp(j.updated_at, 'short') }}</time>
        <span class="badge" :class="j.state">{{ status[j.state] || j.state }}</span>
        <button
          type="button"
          v-if="j.state === 'failed' && retryable"
          class="icon-btn"
          :disabled="mutation"
          title="重试"
          :aria-label="'重试任务 ' + j.id"
          @click="$emit('retry', j.id)"
        >
          <RotateCcw />
        </button>
      </div>
      <small v-if="j.error" class="warning">已尝试 {{ j.attempts }} 次 · {{ j.error }}</small>
    </div>
    <p v-if="!items.length" class="hint">暂无任务记录</p>
  </div>
</template>
<style scoped>
.job {
  padding: 10px 0;
  font-size: 13px;
}
.job + .job {
  border-top: 1px solid var(--line);
}
.job small {
  display: block;
  margin-top: 6px;
}
.job time {
  white-space: nowrap;
}
</style>
