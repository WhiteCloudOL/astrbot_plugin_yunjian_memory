<script setup lang="ts">
import { RotateCcw, X } from '@lucide/vue'
import { stamp } from '../format'
import { jobErrors, taskLabels, type Job } from '../types'
import { mutation } from '../workspace'
defineProps<{ items: Job[]; retryable?: boolean }>()
defineEmits<{ retry: [id: number]; ignore: [id: number] }>()
const status = { pending: '等待', running: '运行中', done: '完成', failed: '失败' }
const reviewLabels: Record<string, string> = {
  source: '来源不明',
  identity: '人物或角色不符',
  number: '数字或标识不符',
  time: '时间不符',
  state: '状态不符',
  topic: '主题不符',
  overlap: '引用冲突',
  format: '格式不完整',
  content: '事实依据不足',
}
function outcome(job: Job) {
  if (job.state !== 'done' || job.kind !== 'summarize' || job.total == null) return status[job.state]
  if (job.remaining) return '整理中'
  if (job.failed) return '有失败'
  return job.processed === job.total ? '完成' : '已结束'
}
function report(job: Job) {
  if (job.total == null) return ''
  const details = [`已处理 ${job.processed}/${job.total} 条`]
  if (job.remaining) details.push(`待处理 ${job.remaining}`)
  if (job.failed) details.push(`失败 ${job.failed}`)
  const removed = job.total - (job.processed || 0) - (job.remaining || 0) - (job.failed || 0)
  if (removed > 0) details.push(`已移除 ${removed}`)
  if (job.submitted) {
    if (job.selected) details.push(`关联消息 ${job.selected} 条`)
    else if (!job.filtered && !job.invalid && !job.added && !job.revised && !job.merged)
      details.push('模型未选中')
  }
  if (job.limited) details.push(`超出每窗上限 ${job.limited} 项`)
  if (job.covered) details.push(`来源重叠 ${job.covered} 项`)
  if (job.filtered) details.push(`低于采信分 ${job.filtered} 项`)
  if (job.added) details.push(`新增 ${job.added}`)
  if (job.revised) details.push(`修订 ${job.revised}`)
  if (job.merged) details.push(`合并 ${job.merged}`)
  if (job.summaries) details.push(`其中摘要 ${job.summaries}`)
  if (job.invalid || (job.error && job.review_counts)) {
    const reasons = Object.entries(job.review_counts || {})
    const skipped = reasons.reduce((total, [, n]) => total + n, 0)
    if (skipped) {
      const counts = reasons.map(([key, n]) => `${reviewLabels[key] || '其他'} ${n}`).join('、')
      details.push(`${job.error ? '本次核验未通过' : '核验跳过'} ${skipped} 项候选（${counts}）`)
    }
    if ((job.invalid ?? 0) > skipped) details.push(`历史核验计数 ${(job.invalid ?? 0) - skipped}`)
  }
  return details.join(' · ')
}
</script>
<template>
  <div class="job-list">
    <div v-for="j of items" :key="j.id" class="job">
      <div class="row">
        <span class="grow"
          >{{ taskLabels[j.kind] || j.kind }} <span class="hint">#{{ j.id }}</span></span
        >
        <time class="hint">{{ stamp(j.updated_at, 'short') }}</time>
        <span
          class="badge"
          :class="
            j.kind === 'summarize' && j.failed
              ? 'failed'
              : j.kind === 'summarize' && j.remaining
                ? 'running'
                : j.state
          "
          >{{ outcome(j) }}</span
        >
        <UiButton
          type="button"
          v-if="j.state === 'failed' && retryable"
          class="icon-btn"
          :disabled="mutation"
          title="重试"
          :aria-label="'重试任务 ' + j.id"
          @click="$emit('retry', j.id)"
        >
          <RotateCcw />
        </UiButton>
        <UiButton
          type="button"
          v-if="j.state === 'failed' && retryable"
          class="icon-btn ghost"
          :disabled="mutation"
          title="忽略"
          :aria-label="'忽略任务 ' + j.id"
          @click="$emit('ignore', j.id)"
        >
          <X />
        </UiButton>
      </div>
      <small v-if="j.first_at && j.last_at" class="hint">
        {{ j.kind === 'summarize' ? '整理时段' : '消息时段' }} · {{ stamp(j.first_at, 'short')
        }}<template
          v-if="j.last_at > j.first_at && stamp(j.first_at, 'short') !== stamp(j.last_at, 'short')"
        >
          至 {{ stamp(j.last_at, 'short') }}</template
        >
      </small>
      <small v-if="j.total != null" class="hint">{{ report(j) }}</small>
      <small v-if="j.error" class="warning">
        已尝试 {{ j.attempts }} 次 · {{ jobErrors[j.error] || j.error }}
        <template v-if="j.state === 'pending' && j.ready_at">
          · 预计重试 {{ stamp(j.ready_at, 'short') }}
        </template>
      </small>
    </div>
    <p v-if="!items.length" class="hint">暂无任务记录</p>
  </div>
</template>
<style scoped>
.job-list {
  max-height: 32rem;
  overflow-y: auto;
}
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
