<script setup lang="ts">
import { computed } from 'vue'
import { Sparkles } from '@lucide/vue'
import type { Field, Value } from '../types'

const props = defineProps<{
  name: string
  input: string
  field: Field
  limits?: [number, number]
  issue?: string
  paused?: boolean
}>()
const value = defineModel<Value>({ required: true })
const min = computed(() => props.limits?.[0] ?? props.field.slider?.min ?? 0)
const max = computed(() => props.limits?.[1] ?? props.field.slider?.max)
const step = computed(() => props.field.slider?.step ?? (props.field.type === 'int' ? 1 : 0.05))
const initial = computed(() => Number(props.field.default))
const current = computed(() => Number(value.value))
const half = computed(() => props.name.startsWith('half_'))
const unit = computed(() => {
  const key = props.name
  if (key.endsWith('_ms')) return '毫秒'
  if (key.endsWith('_seconds') || key.endsWith('timeout') || key === 'cache_ttl') return '秒'
  if (key.endsWith('_days') || half.value) return '天'
  if (key.endsWith('_hours')) return '小时'
  if (key.endsWith('_mb')) return 'MiB'
  if (key.endsWith('_tokens')) return 'Token'
  if (key.endsWith('_calls') || key === 'extract_retries') return '次'
  if (key === 'batch_chars') return '字'
  if (key === 'max_stability') return '倍'
  if (key === 'model_min_confidence' || key.endsWith('concurrency')) return ''
  return '条'
})
function label(n: number) {
  if (n === 0) {
    if (props.name === 'daily_calls') return '不限'
    if (props.name === 'max_tokens' || props.name === 'backup_hours') return '关闭'
    if (props.name === 'max_window_seconds') return '跟随空闲'
  }
  if (unit.value === '秒') {
    if (n % 3600 === 0) return n / 3600 + ' 小时'
    if (n % 60 === 0) return n / 60 + ' 分钟'
  }
  if (unit.value === '毫秒' && n % 1000 === 0) return n / 1000 + ' 秒'
  if (props.name === 'model_min_confidence') return +(100 * n).toFixed(2) + '%'
  return n + (unit.value && unit.value !== 'Token' ? ' ' + unit.value : '')
}
const snap = (n: number) => {
  const rounded = min.value + Math.round((n - min.value) / step.value) * step.value
  return +Math.max(min.value, Math.min(max.value ?? Infinity, rounded)).toFixed(6)
}
// Keep both short durations and multi-year limits reachable on a narrow screen.
const scale = computed(() => {
  const extent = (max.value ?? min.value) - min.value
  const unit = Math.max(step.value, (initial.value - min.value) / 3, props.name === 'daily_calls' ? 10 : 0)
  return extent > 30 * unit ? { unit, factor: Math.log1p(extent / unit) } : null
})
const position = computed({
  get() {
    const s = scale.value
    const n = Number.isFinite(current.value) ? Math.max(min.value, current.value) : initial.value
    return s ? Math.round((1000 * Math.log1p((n - min.value) / s.unit)) / s.factor) : n
  },
  set(n: number) {
    const s = scale.value
    value.value = snap(s ? min.value + s.unit * Math.expm1((s.factor * n) / 1000) : n)
  },
})
function stepBy(event: KeyboardEvent) {
  if (!scale.value || !['ArrowDown', 'ArrowLeft', 'ArrowUp', 'ArrowRight'].includes(event.key)) return
  event.preventDefault()
  value.value = snap(current.value + (['ArrowDown', 'ArrowLeft'].includes(event.key) ? -1 : 1) * step.value)
}
const levels = computed(() => {
  const d = initial.value
  const points: Record<string, number[]> = {
    model_min_confidence: [0.5, 0.65, 0.8, 0.95],
    batch_messages: [12, 30, 50, 100],
    idle_seconds: [300, 900, 3600, 7200],
    max_window_seconds: [0, 1800, 3600, 10800],
    max_tokens: [0, 1024, 2048, 4096],
    daily_calls: [0, 50, 200, 500],
    backup_hours: [0, 6, 12, 24],
    extract_retries: [0, 1, 2, 4],
    chat_recall_ms: [500, 1000, 2000, 4000],
    retrieval_ms: [100, 250, 500, 1000],
    storage_mb: [256, 512, 1024],
    backup_mb: [256, 512, 1024],
  }
  const choices =
    points[props.name] ??
    (max.value && max.value <= 8 ? [min.value, d, d + 1, max.value] : [d / 2, d, d * 2])
  return [...new Set(choices.map(snap))].sort((a, b) => a - b)
})
const effect = computed(() => {
  if (typeof value.value !== 'number' || props.issue) return ''
  const n = current.value
  if (half.value) return '基础强度减半约需 ' + (n < 1 ? +(n * 24).toFixed(2) + ' 小时' : n + ' 天')
  switch (props.name) {
    case 'model_min_confidence':
      return '低于 ' + +(n * 100).toFixed(2) + '% 的候选会被过滤'
    case 'batch_messages':
      if (props.paused) return '恢复窗口整理后，最多累积 ' + n + ' 条消息'
      return '同一窗口最多积累 ' + n + ' 条消息'
    case 'batch_chars':
      return '累计约 ' + n + ' 字时整理'
    case 'extract_limit':
      return '单窗最多保留 ' + n + ' 条新记忆'
    case 'daily_calls':
      return n ? '每天最多额外调用 ' + n + ' 次' : '不限制每日调用次数'
    case 'max_tokens':
      return n ? '每轮最多注入 ' + n + ' Token' : '关闭自动注入'
    case 'max_stability':
      return '半衰期最多延长至基础值的 ' + n + ' 倍'
    case 'backup_hours':
      return n ? '每 ' + n + ' 小时自动备份一次' : '自动备份已关闭'
    case 'max_window_seconds':
      if (!n) return '沿用空闲等待时长'
      break
    case 'extract_retries':
      return n ? '最多尝试 ' + (n + 1) + ' 次，含首次请求' : '只尝试一次'
    case 'extract_interval_ms':
      if (!n) return '提取请求不额外等待'
      break
    case 'extract_max_tokens':
      return '整理结果最多输出 ' + n + ' Token'
    case 'tool_tokens':
      return '每轮记忆工具最多返回 ' + n + ' Token'
    case 'cache_size':
      return '每级最多缓存 ' + n + ' 个结果'
    case 'evidence_limit':
      return '最多保留 ' + n + ' 条消息标识'
    case 'vector_batch':
      return '每次向量请求最多处理 ' + n + ' 条记忆'
    case 'queue_limit':
      return '后台最多暂存 ' + n + ' 条待处理消息'
    case 'tool_calls':
      return n ? '单轮最多调用 ' + n + ' 次记忆工具' : '停用本轮记忆工具'
    case 'maintenance_hours':
      return '每 ' + n + ' 小时维护一次'
  }
  if (props.name.endsWith('_ms')) return '约 ' + n / 1000 + ' 秒'
  if (props.name.endsWith('_seconds') || props.name.endsWith('timeout') || props.name === 'cache_ttl')
    return [
      Math.floor(n / 3600) && Math.floor(n / 3600) + ' 小时',
      Math.floor(n / 60) % 60 && (Math.floor(n / 60) % 60) + ' 分',
      n % 60 && (n % 60) + ' 秒',
    ]
      .filter(Boolean)
      .join(' ')
  if (props.name.endsWith('_mb'))
    return (
      (props.name === 'backup_mb' ? '全部备份' : '数据库') +
      '最多 ' +
      (n >= 1024 ? +(n / 1024).toFixed(2) + ' GiB' : n + ' MiB')
    )
  if (props.name.endsWith('_days')) return '保留最近 ' + n + ' 天'
  if (props.name.endsWith('concurrency')) return '同时最多处理 ' + n + ' 个任务'
  return ''
})
</script>

<template>
  <div class="number-tuner">
    <div class="dial">
      <UiInput
        v-if="max != null"
        v-model.number="position"
        type="range"
        :min="scale ? 0 : min"
        :max="scale ? 1000 : max"
        :step="scale ? 1 : step"
        :aria-label="'拖动调节' + field.description"
        :aria-valuetext="typeof value === 'number' ? label(value) : String(value)"
        @keydown="stepBy"
      />
      <UiInput
        :id="input"
        v-model.number="value"
        type="number"
        :min="min"
        :max="max"
        :step="field.type === 'int' ? 1 : 'any'"
        :aria-invalid="!!issue"
        :aria-describedby="field.hint ? input + '-hint' : undefined"
      />
      <small v-if="unit" class="unit">{{ unit }}</small>
    </div>
    <div v-if="max != null" class="levels" role="group" :aria-label="field.description + '快捷档位'">
      <UiButton
        v-for="n in levels"
        :key="n"
        :aria-pressed="value === n"
        :aria-label="field.description + '设为 ' + n"
        @click="value = n"
        >{{ label(n) }}</UiButton
      >
    </div>
    <p v-if="effect" class="effect"><Sparkles />{{ effect }}</p>
  </div>
</template>

<style scoped>
.number-tuner {
  width: 100%;
  min-width: 0;
  display: grid;
  gap: 7px;
}
.dial,
.levels,
.effect {
  display: flex;
  align-items: center;
  gap: 9px;
  min-width: 0;
}
.dial input[type='range'] {
  min-width: 42px;
  flex: 1;
  margin-inline: 2px 6px;
}
.dial input[type='number'] {
  width: 78px;
  flex: none;
  text-align: center;
  font-weight: 620;
  padding: 6px;
  min-height: 35px;
}
.unit {
  color: var(--muted);
  font-size: 12px;
  flex: none;
}
.levels {
  gap: 5px;
  flex-wrap: wrap;
}
.levels button {
  background: var(--subtle);
  padding: 4px 11px;
  min-height: 28px;
  border-radius: 999px;
  font-size: 12px;
  font-weight: 570;
  color: var(--muted);
  border: 1px solid transparent;
}
.levels button[aria-pressed='true'],
.levels button:hover {
  color: var(--brand);
  background: var(--tint);
}
.levels button[aria-pressed='true'] {
  border-color: color-mix(in srgb, var(--berry) 40%, var(--tint));
}
.effect {
  font-size: 12px;
  gap: 6px;
  color: var(--muted);
  line-height: 1.55;
}
.effect svg {
  width: 14px;
  height: 14px;
  color: var(--primary);
  flex: none;
}
@media (max-width: 560px) {
  .dial input[type='number'] {
    min-height: 39px;
    padding-inline: 5px;
  }
  .levels button {
    min-height: 33px;
    padding-inline: 9px;
  }
}
</style>
