<script setup lang="ts">
import { computed, ref, shallowRef, watch } from 'vue'
import {
  Activity,
  ChartNoAxesCombined,
  ChevronRight,
  Cpu,
  Database,
  Filter,
  Gauge,
  Layers3,
  RotateCcw,
  Timer,
} from '@lucide/vue'
import { post, useLoad } from '../api'
import { bounds, bytes, chartDays, duration, inputDate, numberText, percent } from '../format'
import { taskLabels, type Routes, type TokenUsage } from '../types'
import { changed, go, overview } from '../workspace'
import State from '../components/State.vue'
import TrendChart from '../components/TrendChart.vue'

const today = inputDate()
function firstDay(n: number) {
  const date = new Date()
  date.setDate(date.getDate() - n + 1)
  return inputDate(date.getTime() / 1000)
}
const start = ref(firstDay(14))
const end = ref(today)
const persona = ref('')
const model = ref('')
const task = ref('')
const selected = shallowRef<Routes['usage'][0]>(bounds(start.value, end.value))
const usage = useLoad(() => post('usage', selected.value))
const data = computed(() => usage.value!)
const modelList = computed(() => [
  ...new Set([...(usage.value?.models ?? []), ...(overview.value?.models ?? []).map((m) => m.id)]),
])
const tasks = ['recall', 'chat', 'extract', 'embedding', 'rerank', 'deep', 'tool']
const breakdown: { key: keyof TokenUsage; name: string; color: string }[] = [
  { key: 'extract', name: '记忆提取', color: 'var(--plot-blue)' },
  { key: 'embedding', name: '向量化', color: 'var(--plot-teal)' },
  { key: 'rerank', name: '重排序', color: 'var(--plot-purple)' },
  { key: 'deep', name: '深度回忆', color: 'var(--plot-gold)' },
]
const seriesGroups = {
  actual: [
    { key: 'input', name: '实际输入', color: 'var(--plot-blue)' },
    { key: 'output', name: '实际输出', color: 'var(--plot-teal)' },
  ],
  estimated: [
    { key: 'estimated_input', name: '估算输入', color: 'var(--plot-purple)' },
    { key: 'estimated_output', name: '估算输出', color: 'var(--plot-gold)' },
  ],
  injection: [{ key: 'injected', name: '记忆注入', color: 'var(--plot-blue)' }],
  model: breakdown,
} satisfies Record<string, { key: keyof TokenUsage; name: string; color: string }[]>
const group = ref<keyof typeof seriesGroups>('actual')
const groups = { actual: '实际', estimated: '估算', injection: '注入', model: '模型' }
const series = computed(() =>
  seriesGroups[group.value].map((b) => ({ ...b, values: data.value.trend.map((row) => row[b.key]) })),
)
const maxUsage = computed(() => Math.max(1, ...breakdown.map((b) => data.value[b.key])))
const latencyKeys = ['p50', 'p95', 'p99'] as const
function search() {
  selected.value = {
    ...bounds(start.value, end.value),
    persona_id: persona.value,
    model: model.value,
    task: task.value,
  }
  void usage.run()
}
function reset() {
  persona.value = ''
  task.value = ''
  model.value = ''
  start.value = firstDay(14)
  end.value = today
  search()
}
watch(changed, () => void usage.run())
</script>
<template>
  <div class="page">
    <header class="page-head">
      <div>
        <h1>用量与性能</h1>
        <p>查看模型返回的实际用量、插件估算和本地资源开销。</p>
      </div>
    </header>
    <form class="filter-row" @submit.prevent="search">
      <label class="field">从<input type="date" v-model="start" :max="end" /></label>
      <label class="field">至<input type="date" v-model="end" :min="start" /></label>
      <label class="field"
        >人格<input
          v-model.trim="persona"
          type="text"
          list="usage-personas"
          maxlength="256"
          placeholder="全部人格"
        />
        <datalist id="usage-personas">
          <option v-for="p in overview?.personas" :key="p" :value="p" />
        </datalist>
      </label>
      <label class="field"
        >模型<input
          v-model.trim="model"
          type="text"
          list="usage-models"
          maxlength="256"
          placeholder="全部模型"
        />
        <datalist id="usage-models"><option v-for="m in modelList" :key="m" :value="m" /></datalist>
      </label>
      <label class="field"
        >任务类型<select v-model="task">
          <option value="">全部任务</option>
          <option v-for="t in tasks" :key="t" :value="t">{{ taskLabels[t] || t }}</option>
        </select></label
      >
      <div class="row tight">
        <button class="btn primary" type="submit" :disabled="usage.busy"><Filter />筛选</button>
        <button class="icon-btn" type="button" aria-label="清除用量筛选" @click="reset">
          <RotateCcw />
        </button>
      </div>
    </form>
    <State v-if="!usage.value" :busy="usage.busy" :error="usage.error" @retry="usage.run()" />
    <template v-else>
      <div class="grid top">
        <section class="panel stack">
          <header class="panel-head">
            <h2><ChartNoAxesCombined />Token 趋势</h2>
            <div class="segment">
              <button
                v-for="(label, k) in groups"
                type="button"
                :key="k"
                :aria-pressed="group === k"
                @click="group = k"
              >
                {{ label }}
              </button>
            </div>
          </header>
          <dl class="metric-grid">
            <div>
              <dt>实际输入</dt>
              <dd>
                {{ numberText(data.input) }}<small>估算 {{ numberText(data.estimated_input) }}</small>
              </dd>
            </div>
            <div>
              <dt>实际输出</dt>
              <dd>
                {{ numberText(data.output) }}<small>估算 {{ numberText(data.estimated_output) }}</small>
              </dd>
            </div>
            <div>
              <dt>额外记忆注入</dt>
              <dd>{{ numberText(data.injected) }}<small>Token</small></dd>
            </div>
          </dl>
          <TrendChart
            v-if="data.trend.length"
            title="Token 用量趋势"
            :series="series"
            :labels="chartDays(data.trend)"
            :height="219"
          />
          <State v-else compact title="暂无用量数据" hint="尝试扩大时间范围，或等待消息处理完成。" />
        </section>
        <section class="panel stack model-panel">
          <h2 class="row"><Cpu class="accent" />模型用量</h2>
          <div class="stack tight" v-for="b in breakdown" :key="b.key">
            <p class="row between">
              <span>{{ b.name }}</span><span
                ><b>{{ numberText(data[b.key]) }}</b> <small class="muted">Token</small></span
              >
            </p>
            <div class="progress">
              <span :style="{ width: percent(data[b.key] / maxUsage), background: b.color }"></span>
            </div>
          </div>
          <hr class="divider" />
          <p class="hint">
            模型未返回完整用量时，插件会单独记录估算。统计用于排查开销，最终费用请以提供商账单为准。
          </p>
        </section>
      </div>
      <div class="grid lower">
        <section class="panel stack">
          <h2 class="row"><Timer class="accent" />检索延迟</h2>
          <dl class="kv">
            <template v-for="key in latencyKeys" :key="key">
              <dt>{{ key.toUpperCase() }}</dt>
              <dd>{{ duration(data[key]) }}</dd>
            </template>
          </dl>
          <hr class="divider" />
          <h3 class="row"><Activity class="accent" />调用与降级</h3>
          <dl class="kv">
            <dt>调用次数</dt>
            <dd>{{ numberText(data.calls) }}</dd>
            <dt>失败</dt>
            <dd>
              {{ numberText(data.failures) }} 次 ·
              {{ data.calls ? percent(data.failures / data.calls) : '暂无样本' }}
            </dd>
            <dt>降级次数</dt>
            <dd>{{ numberText(data.degraded) }}</dd>
          </dl>
        </section>
        <section class="panel stack">
          <h2 class="row"><Gauge class="accent" />缓存使用</h2>
          <div class="inset stack tight">
            <span class="hint">本地命中率</span>
            <strong class="accent cache">{{ percent(data.cache_rate) }}</strong>
            <div v-if="data.cache_rate !== null" class="progress">
              <span :style="{ width: percent(data.cache_rate) }"></span>
            </div>
          </div>
          <dl class="kv">
            <dt>提供商命中</dt>
            <dd>{{ data.cache_read == null ? '不可用' : numberText(data.cache_read) + ' Token' }}</dd>
            <dt>提供商未命中</dt>
            <dd>{{ data.cache_miss == null ? '不可用' : numberText(data.cache_miss) + ' Token' }}</dd>
          </dl>
          <p class="hint">提供商未返回的缓存指标显示为「不可用」。</p>
        </section>
        <section class="panel stack">
          <h2 class="row"><Database class="accent" />当前资源</h2>
          <p class="hint">当前全库状态，不随历史用量筛选变化。</p>
          <dl class="kv">
            <dt>数据库体积</dt>
            <dd>{{ bytes(data.db_bytes) }}</dd>
            <dt>向量索引</dt>
            <dd>{{ bytes(data.index_bytes) }}</dd>
            <dt>排队任务</dt>
            <dd>{{ numberText(data.queue) }}</dd>
          </dl>
          <div class="stack tight shortcuts">
            <button type="button" class="link" @click="go('settings', { setting: 'daily_calls' })">
              <Layers3 />调整模型预算<ChevronRight />
            </button>
            <button type="button" class="btn" @click="go('settings', { setting: 'maintenance' })">
              查看任务与诊断
            </button>
          </div>
        </section>
      </div>
    </template>
  </div>
</template>
<style scoped>
.filter-row {
  display: grid;
  grid-template-columns: repeat(2, minmax(156px, 1fr)) repeat(3, minmax(110px, 1fr)) auto;
  align-items: end;
  gap: 12px;
}
.filter-row .btn,
.filter-row .icon-btn {
  min-height: 39px;
}
.top {
  grid-template-columns: minmax(0, 1.8fr) minmax(290px, 1fr);
}
.lower {
  grid-template-columns: repeat(3, minmax(0, 1fr));
}
.panel.stack {
  gap: 20px;
}
.panel .panel-head + * {
  margin-top: 0;
}
.model-panel {
  justify-content: space-between;
}
.metric-grid dd small {
  display: block;
  letter-spacing: 0;
  font-size: 12px;
}
.metric-grid dd {
  font-size: clamp(21px, 1.9vw, 29px);
}
.cache {
  font-size: 29px;
  letter-spacing: -0.04em;
}
.shortcuts {
  margin-top: auto;
}
@media (max-width: 1000px) {
  .filter-row {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
  .lower {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .lower > :last-child {
    grid-column: 1/-1;
  }
}
@media (max-width: 830px) {
  .top {
    grid-template-columns: minmax(0, 1fr);
  }
}
@media (max-width: 680px) {
  .filter-row {
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 10px;
  }
  .lower {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
