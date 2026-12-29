<script setup lang="ts">
import Choice from '../components/Choice.vue'
import { suggestions } from '../choices'
import { computed, ref, shallowRef, watch } from 'vue'
import {
  Activity,
  ArrowDownToLine,
  ArrowUpFromLine,
  Sparkles,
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
import { bounds, calendar, bytes, chartDays, duration, inputDate, numberText, percent } from '../format'
import { taskLabels, type Routes, type TokenUsage } from '../types'
import { changed, refreshing, go, personaName, personaOptions } from '../workspace'
import MetricCard from '../ui/MetricCard.vue'
import State from '../components/State.vue'
import TrendChart from '../components/TrendChart.vue'

const periods = [1, 7, 14, 30]
const today = ref(inputDate())
function firstDay(n: number) {
  const date = new Date(today.value + 'T12:00:00')
  date.setDate(date.getDate() - n + 1)
  return inputDate(date.getTime() / 1000)
}
const start = ref(firstDay(14))
const end = ref(today.value)
const dateReset = ref(0)
const invalidDates = ref({ start: false, end: false })
const activePeriod = computed(() =>
  end.value === today.value ? periods.find((n) => start.value === firstDay(n)) : undefined,
)
function choosePeriod(n: number) {
  dateReset.value++
  invalidDates.value = { start: false, end: false }
  today.value = inputDate()
  start.value = firstDay(n)
  end.value = today.value
  search()
}
const persona = ref('')
const model = ref('')
const task = ref('')
const selected = shallowRef<Routes['usage'][0]>(bounds(start.value, end.value))
const usage = useLoad(async (signal) => {
  const query = selected.value
  return { query, stats: await post('usage', query, signal) }
})
const data = computed(() => usage.value!.stats)
const modelList = computed(() => usage.value?.stats.models ?? [])
const tasks = computed(() => usage.value?.stats.tasks ?? [])
const displayed = computed(() => {
  const query = usage.value?.query
  if (!query) return null
  const from = query.start == null ? '' : inputDate(query.start)
  const to = query.end == null ? '' : inputDate(query.end - 1)
  const pending =
    invalidDates.value.start ||
    invalidDates.value.end ||
    start.value !== from ||
    end.value !== to ||
    persona.value !== (query.persona_id || '') ||
    model.value !== (query.model || '') ||
    task.value !== (query.task || '')
  const label = [
    (from || '最早') + ' 至 ' + (to || '最新'),
    query.persona_id ? personaName(query.persona_id) : '全部角色',
    query.model || '全部模型',
    query.task ? taskLabels[query.task] || query.task : '全部任务',
  ].join(' · ')
  return { label, pending, filtered: !!(query.persona_id || query.model || query.task) }
})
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
const sourceLabels: Record<string, string> = { extract: '记忆提取', deep: '深度校验' }
function tokenValue(n: number | null) {
  return n == null ? '未报告' : numberText(n)
}
const latencyKeys = ['p50', 'p95', 'p99'] as const
function search() {
  selected.value = {
    ...bounds(start.value, end.value),
    persona_id: persona.value,
    model: model.value,
    task: task.value,
  }
  void usage.run(true)
}
function reset() {
  persona.value = ''
  task.value = ''
  model.value = ''
  choosePeriod(14)
}
watch([changed, refreshing], () => void usage.run(true))
</script>
<template>
  <div class="page">
    <header class="page-head">
      <div>
        <h1>用量与性能</h1>
        <p>仅统计云笺发起的模型请求。记忆注入单独估算，不计入模型输入，主聊天和其他插件的用量不在此列</p>
      </div>
      <UiButton class="btn" @click="go('settings', { setting: 'daily_calls' })"
        ><Layers3 />调整模型预算</UiButton
      >
    </header>
    <form class="panel usage-filter" @submit.prevent="search">
      <header class="row wrap between">
        <h2 class="row"><Filter class="accent" />统计范围</h2>
        <div class="segment" v-rail aria-label="用量日期" role="group">
          <UiButton
            v-for="n of periods"
            :key="n"
            :aria-pressed="n === activePeriod"
            @click="choosePeriod(n)"
            >{{ n === 1 ? '今天' : '近 ' + n + ' 天' }}</UiButton
          >
        </div>
      </header>
      <div class="filter-row">
        <label class="field"
          >从<UiDate
            :key="dateReset"
            type="date"
            v-model="start"
            :min="calendar.firstDay"
            :max="end || calendar.lastDay"
            @invalid="invalidDates.start = $event"
        /></label>
        <label class="field"
          >至<UiDate
            :key="dateReset"
            type="date"
            v-model="end"
            :min="start || calendar.firstDay"
            :max="calendar.lastDay"
            @invalid="invalidDates.end = $event"
        /></label>
        <label class="field"
          >人格<Choice aria-label="人格" v-model="persona" free :options="personaOptions()" />
        </label>
        <label class="field"
          >模型<Choice
            aria-label="模型"
            v-model="model"
            free
            :options="suggestions(modelList, '全部模型')"
          />
        </label>
        <label class="field"
          >任务类型<Choice
            v-model="task"
            :options="[
              { value: '', label: '全部任务' },
              ...tasks.map((t) => ({ value: t, label: taskLabels[t] || t })),
            ]"
        /></label>
        <div class="row tight">
          <UiButton class="btn primary" type="submit" :disabled="usage.busy">筛选</UiButton>
          <UiButton class="icon-btn" type="button" aria-label="清除用量筛选" @click="reset">
            <RotateCcw />
          </UiButton>
        </div>
      </div>
      <p
        v-if="displayed && (displayed.pending || usage.busy || displayed.filtered)"
        role="status"
        class="hint usage-scope"
      >
        <span v-if="usage.busy">正在更新，</span>
        <span v-else-if="displayed.pending">筛选条件尚未应用，</span>
        下方数据来自 {{ displayed.label }}
      </p>
    </form>
    <State v-if="!usage.value" :busy="usage.busy" :error="usage.error" @retry="usage.run()" />
    <template v-else>
      <section class="usage-totals" aria-label="筛选范围用量">
        <MetricCard label="实际输入" :icon="ArrowDownToLine" color="berry" :value="data.input">
          <span>估算 {{ numberText(data.estimated_input) }} Token</span>
        </MetricCard>
        <MetricCard label="实际输出" :icon="ArrowUpFromLine" color="mint" :value="data.output">
          <span>估算 {{ numberText(data.estimated_output) }} Token</span>
        </MetricCard>
        <MetricCard label="记忆注入估算" :icon="Sparkles" color="lilac" :value="data.injected">
          <span>{{ data.estimate_source }} · Token</span>
        </MetricCard>
        <MetricCard label="调用次数" :icon="Activity" color="peach" :value="data.calls" unit="次">
          <span>失败 {{ numberText(data.failures) }} 次 · 降级 {{ numberText(data.degraded) }} 次</span>
        </MetricCard>
      </section>
      <div class="grid top">
        <section class="panel stack">
          <header class="panel-head">
            <h2><ChartNoAxesCombined />Token 趋势</h2>
            <div v-rail class="segment">
              <UiButton
                v-for="(label, k) in groups"
                type="button"
                :key="k"
                :aria-pressed="group === k"
                @click="group = k"
              >
                {{ label }}
              </UiButton>
            </div>
          </header>
          <TrendChart
            v-if="data.trend.length"
            title="Token 用量趋势"
            :series="series"
            :labels="chartDays(data.trend)"
            :height="219"
          />
          <State v-else compact title="暂无用量数据" hint="尝试扩大时间范围，或等待消息处理完成" />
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
            只统计插件请求，优先使用模型实际返回的用量。缺少用量时采用
            {{ data.estimate_source }} 估算，费用以供应商账单为准
          </p>
        </section>
      </div>
      <section class="panel stack provider-cache">
        <header class="panel-head">
          <h2 class="row"><Gauge class="accent" />供应商输入缓存</h2>
          <small class="muted">按已报告缓存明细的输入 Token 加权</small>
        </header>
        <div class="provider-metrics">
          <div class="inset stack tight">
            <span class="hint">输入命中率</span>
            <strong class="accent cache">{{
              data.provider_cache_rate == null ? '未报告' : percent(data.provider_cache_rate, 2)
            }}</strong>
            <div v-if="data.provider_cache_rate != null" class="progress">
              <span :style="{ width: percent(data.provider_cache_rate, 2) }"></span>
            </div>
          </div>
          <dl class="kv">
            <dt>命中</dt>
            <dd>{{ tokenValue(data.cache_read) }}<span v-if="data.cache_read != null"> Token</span></dd>
            <dt>未命中</dt>
            <dd>{{ tokenValue(data.cache_miss) }}<span v-if="data.cache_miss != null"> Token</span></dd>
            <dt>其中写入缓存</dt>
            <dd>{{ tokenValue(data.cache_write) }}<span v-if="data.cache_write != null"> Token</span></dd>
          </dl>
        </div>
        <div v-if="data.sources.length" class="sources">
          <div v-for="s in data.sources" :key="s.task" class="source">
            <strong>{{ sourceLabels[s.task] || s.task }}</strong>
            <span><small>实际输入</small>{{ numberText(s.input) }}</span>
            <span><small>实际输出</small>{{ numberText(s.output) }}</span>
            <span><small>命中</small>{{ tokenValue(s.cache_read) }}</span>
            <span><small>未命中</small>{{ tokenValue(s.cache_miss) }}</span>
            <span
              ><small>输入命中率</small
              >{{ s.provider_cache_rate == null ? '未报告' : percent(s.provider_cache_rate, 2) }}</span
            >
            <span
              ><small>报告明细 / 记录</small>{{ numberText(s.reported) }} /
              {{ numberText(s.samples) }}</span
            >
          </div>
        </div>
        <p class="hint">
          命中率 = 命中 ÷（命中 +
          未命中）。只计云笺请求中供应商已报告的缓存明细。未报告或只有估算值的记录不参与计算
        </p>
      </section>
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
          <h2 class="row"><Gauge class="accent" />本地检索缓存</h2>
          <div class="inset stack tight">
            <span class="hint">按缓存检查次数统计</span>
            <strong class="accent cache">{{
              data.cache_rate == null ? '暂无样本' : percent(data.cache_rate, 2)
            }}</strong>
            <div v-if="data.cache_rate != null" class="progress">
              <span :style="{ width: percent(data.cache_rate, 2) }"></span>
            </div>
          </div>
          <dl class="kv">
            <dt>命中 / 检查</dt>
            <dd>{{ numberText(data.hits) }} / {{ numberText(data.checks) }} 次</dd>
          </dl>
          <p class="hint">
            包含本地候选、关系、查询向量和重排结果的复用。一次召回可能检查多项，也可能不检查。与供应商缓存和
            Token 估算复用分别统计
          </p>
        </section>
        <section class="panel stack">
          <h2 class="row"><Database class="accent" />当前资源</h2>
          <p class="hint">当前全库状态，不随历史用量筛选变化</p>
          <dl class="kv">
            <dt>数据库体积</dt>
            <dd>{{ bytes(data.db_bytes) }}</dd>
            <dt>向量索引</dt>
            <dd>{{ bytes(data.index_bytes) }}</dd>
            <dt>排队任务</dt>
            <dd>{{ numberText(data.queue) }}</dd>
          </dl>
          <div class="stack tight shortcuts">
            <UiButton class="link" @click="go('lifecycle')"
              ><Activity />查看生命周期<ChevronRight
            /></UiButton>
            <UiButton type="button" class="btn" @click="go('settings', { setting: 'maintenance' })">
              查看任务与诊断
            </UiButton>
          </div>
        </section>
      </div>
    </template>
  </div>
</template>
<style scoped>
.page {
  container: usage / inline-size;
}
.usage-totals {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: clamp(12px, 1.45cqi, 20px);
}
.usage-totals span {
  display: block;
  color: var(--muted);
  font-weight: 480;
  font-size: 12px;
  overflow-wrap: anywhere;
}
.usage-filter {
  display: grid;
  gap: 16px;
  padding-block: 18px 20px;
}
.usage-filter h2 {
  gap: 8px;
  font-size: 16px;
}
.usage-scope {
  overflow-wrap: anywhere;
}
.usage-scope span {
  color: var(--brand);
  font-weight: 600;
}
.usage-filter .btn {
  padding: 8px 18px;
}
.usage-filter .segment button {
  font-size: 13px;
}
.filter-row label {
  font-weight: 520;
  font-size: 13px;
}
@container usage (width < 875px) {
  .usage-totals {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
@container usage (width < 455px) {
  .usage-filter .segment {
    display: grid;
    grid-template-columns: repeat(4, minmax(0, 1fr));
    width: 100%;
  }
  .usage-filter .segment button {
    font-size: 12px;
    padding-inline: 2px;
    letter-spacing: 0;
  }
  .usage-filter .row.tight .btn {
    flex: 1;
  }
  .usage-filter {
    gap: 12px;
    padding: 14px;
  }
  .usage-totals span {
    font-size: 11px;
  }
}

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
.provider-metrics {
  display: grid;
  grid-template-columns: 1fr 1fr;
  align-items: center;
  gap: clamp(20px, 4vw, 70px);
}
.source {
  display: grid;
  grid-template-columns: 1.1fr repeat(6, minmax(0, 1fr));
  align-items: center;
  gap: 12px;
  padding: 12px 0;
  border-top: 1px solid var(--line);
  font-size: 14px;
}
.source span {
  text-align: right;
  overflow-wrap: anywhere;
}
.source small {
  display: block;
  color: var(--muted);
  font-size: 12px;
}
@media (max-width: 910px) {
  .source {
    grid-template-columns: repeat(3, minmax(0, 1fr));
    gap: 10px;
  }
  .source strong {
    grid-column: 1/-1;
  }
  .source span {
    text-align: left;
  }
}
@media (max-width: 580px) {
  .provider-metrics {
    grid-template-columns: 1fr;
    gap: 12px;
  }
  .source {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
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
