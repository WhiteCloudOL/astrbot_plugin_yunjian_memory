<script setup lang="ts">
import Choice from '../components/Choice.vue'

import { computed, ref, watch } from 'vue'
import {
  CalendarMinus,
  CalendarClock,
  ChartSpline,
  Clock3,
  Info,
  Pin,
  SlidersHorizontal,
  TimerReset,
} from '@lucide/vue'
import { post, useLoad } from '../api'
import { dayText, numberText, percent } from '../format'
import { states, types, type MemoryKind } from '../types'
import { changed, refreshing, go } from '../workspace'
import KindIcon from '../components/KindIcon.vue'
import JobList from '../components/JobList.vue'
import MemoryLinks from '../components/MemoryLinks.vue'
import State from '../components/State.vue'
import TrendChart from '../components/TrendChart.vue'

const days = ref(30)
const lifecycle = useLoad((signal) => post('lifecycle', { days: days.value }, signal))
const kind = ref<MemoryKind>('episode')
const multiplier = ref(2)
const curve = computed(
  () => lifecycle.value?.curves.find((c) => c.kind === kind.value) ?? lifecycle.value?.curves[0],
)
const simulation = computed(() => {
  const half = curve.value?.half_life
  if (!half) return null
  const span = Math.min(days.value, curve.value?.retention_days ?? days.value)
  const t = Array.from({ length: 61 }, (_, i) => (span * i) / 60)
  const base = t.map((n) => 100 * 2 ** (-n / half))
  const boost = t.map((n) => 100 * 2 ** (-n / (half * multiplier.value)))
  return {
    labels: t.map((n) => numberText(n, 1) + ' 天'),
    series: [
      { name: '基础活跃度', color: 'var(--plot-blue)', values: base },
      {
        name: '强化后 · ' + numberText(multiplier.value, 2) + ' 倍',
        color: 'var(--plot-teal)',
        values: boost,
        dashed: true,
      },
    ],
    span,
    remaining: base[60] / 100,
    reinforced: boost[60] / 100,
  }
})
const total = computed(() =>
  Object.values(lifecycle.value?.forecast || {}).reduce(
    (a: number, b: number) => a + b,
    lifecycle.value?.historical ?? 0,
  ),
)
const milestones = computed(
  () =>
    [
      { state: 'active', time: 0 },
      { state: 'fading', time: curve.value?.fading_days ?? null },
      { state: 'dormant', time: curve.value?.dormant_days ?? null },
    ] as const,
)
const jobs = computed(() => lifecycle.value?.jobs ?? [])
function threshold(base: number | null, factor: number) {
  if (!base) return '现在'
  const ttl = curve.value?.retention_days
  return ttl && base * factor >= ttl ? '已到保留期' : dayText(base * factor)
}
function setDay(n: number) {
  if (n === days.value) return
  days.value = n
  void lifecycle.run(true)
}
watch([changed, refreshing], () => void lifecycle.run(true))
</script>
<template>
  <div class="page">
    <header class="page-head">
      <div>
        <h1>遗忘与生命周期</h1>
        <p>查看记忆如何随时间淡化，提前确认即将删除的内容</p>
      </div>
      <UiButton class="btn" type="button" @click="go('settings', { setting: 'half_' + kind })">
        <SlidersHorizontal />调整半衰期
      </UiButton>
    </header>
    <State
      v-if="!lifecycle.value"
      :busy="lifecycle.busy"
      :error="lifecycle.error"
      @retry="lifecycle.run()"
    />
    <template v-else>
      <section class="panel forecast">
        <header class="panel-head">
          <h2><CalendarClock />未来 {{ days }} 天</h2>
          <div v-rail class="segment" role="group" aria-label="预测天数">
            <UiButton
              v-for="n in [7, 30, 90, 180, 365]"
              :key="n"
              :aria-pressed="days === n"
              @click="setDay(n)"
              >{{ n }} 天</UiButton
            >
          </div>
        </header>
        <dl class="counts" :aria-busy="lifecycle.busy">
          <div v-for="(n, state) of lifecycle.value.forecast" :key="state" :class="state">
            <dt><i class="dot" />{{ state === 'deleting' ? '预计删除' : states[state] }}</dt>
            <dd>
              <b>{{ lifecycle.busy ? '…' : numberText(n) }}</b>
              <span v-if="total && !lifecycle.busy">{{ percent(n / total, 1) }}</span>
            </dd>
          </div>
        </dl>
        <p class="hint">
          按当前 {{ numberText(total) }} 条记忆推算第
          {{ days }} 天的状态。预计删除包括这段时间内到期的记忆。<template v-if="lifecycle.value.historical"
            >另有
            {{ numberText(lifecycle.value.historical) }} 条已失效或已替代的记忆仍在保留期内。</template
          >实际结果会随新增、强化和固定变化
        </p>
      </section>
      <div class="grid top">
        <section class="panel stack simulator">
          <header class="panel-head">
            <h2><ChartSpline />活跃度模拟</h2>
            <Choice
              v-model="kind"
              aria-label="模拟记忆类型"
              :options="
                lifecycle.value.curves.map((c) => ({ value: c.kind, label: types[c.kind] || c.kind }))
              "
            />
          </header>
          <template v-if="simulation">
            <TrendChart
              :title="types[kind] + '的模拟衰减'"
              :labels="simulation.labels"
              :series="simulation.series"
              :maximum="100"
              unit="%"
              :height="190"
            />
            <div class="adjustment">
              <div class="row between wrap">
                <label class="row tight" for="half-boost"
                  >模拟半衰期倍数 <b>{{ numberText(multiplier, 2) }} ×</b></label
                >
                <div class="snaps">
                  <UiButton
                    v-for="n of [1, 2, 4, 8]"
                    :key="n"
                    :aria-pressed="n === multiplier"
                    @click="multiplier = n"
                    >{{ n }}×</UiButton
                  >
                </div>
              </div>
              <UiInput
                type="range"
                id="half-boost"
                min="1"
                max="8"
                step=".25"
                v-model.number="multiplier"
                :aria-valuetext="numberText(multiplier, 2) + ' 倍'"
              />
              <p>
                {{
                  simulation.span >= (curve?.retention_days ?? Infinity)
                    ? '到期前'
                    : '第 ' + simulation.span + ' 天'
                }}的基础活跃度为
                <strong class="accent">{{ percent(simulation.remaining) }}</strong>，模拟强化后为
                <strong class="success">{{ percent(simulation.reinforced) }}</strong>
              </p>
            </div>
          </template>
          <p class="notice" v-else>固定记忆不随时间自然淡化</p>
        </section>
        <section class="panel stack phases">
          <header class="panel-head">
            <h2><Clock3 />{{ types[kind] }}的变化节点</h2>
            <span class="badge indigo">基础半衰期 {{ dayText(curve?.half_life ?? null) }}</span>
          </header>
          <div v-if="curve" class="stage-chart">
            <div class="stage-title"><span>记忆状态</span><span>基础时间</span><span>模拟强化后</span></div>
            <div class="stage-item" v-for="row in milestones" :key="row.state" :class="row.state">
              <b><i class="dot" />{{ states[row.state] }}</b>
              <span>{{ threshold(row.time, 1) }}</span>
              <strong>{{ threshold(row.time, multiplier) }}</strong>
            </div>
            <div class="stage-item deleting">
              <b><i class="dot" />到期删除</b>
              <span>{{ curve.retention_days ? dayText(curve.retention_days) : '持续保留' }}</span>
              <strong>{{ curve.retention_days ? dayText(curve.retention_days) : '持续保留' }}</strong>
            </div>
          </div>
          <p class="hint">
            半衰期倍数只影响淡化和休眠。摘要从入库时起算保留期，其他类型从入库或最近一次有效强化起算。固定记忆、待完成的约定、核心记忆与人物资料持续保留
          </p>
        </section>
      </div>
      <div class="grid two">
        <section class="panel">
          <header class="panel-head">
            <h2><CalendarMinus />即将删除</h2>
            <UiButton
              v-if="days === 30"
              class="link"
              type="button"
              @click="go('memories', { filters: { state: 'deleting' } })"
            >
              查看 30 天内全部
            </UiButton>
            <UiButton
              v-else
              class="link"
              type="button"
              @click="go('settings', { setting: 'summary_days' })"
            >
              调整保留期
            </UiButton>
          </header>
          <p v-if="lifecycle.value.upcoming.length" class="hint">
            按删除时间列出最早的 {{ lifecycle.value.upcoming.length }} 条，打开详情可固定需要保留的记忆
          </p>
          <MemoryLinks
            v-if="lifecycle.value.upcoming.length"
            :items="lifecycle.value.upcoming"
            status
            owner
            deadline
          />
          <State
            v-else
            compact
            title="暂无即将删除的记忆"
            :hint="'未来 ' + days + ' 天内没有记忆到达保留期限'"
          />
        </section>
        <section class="panel">
          <header class="panel-head">
            <h2><Pin />固定保护</h2>
            <UiButton class="link" type="button" @click="go('memories', { filters: { pinned: true } })">
              查看全部固定
            </UiButton>
          </header>
          <MemoryLinks v-if="lifecycle.value.protected.length" :items="lifecycle.value.protected" owner />
          <State v-else compact title="没有固定的记录" hint="可在记忆详情中固定需要长期保护的内容" />
        </section>
      </div>
      <div class="grid two">
        <section class="panel">
          <header class="panel-head">
            <h2><Clock3 />各类半衰期</h2>
          </header>
          <div class="rows">
            <UiButton
              type="button"
              v-for="c in lifecycle.value.curves"
              :key="c.kind"
              class="row between"
              @click="go('settings', { setting: 'half_' + c.kind })"
            >
              <span><KindIcon :kind="c.kind" />{{ types[c.kind] || c.kind }}</span
              ><b>{{ dayText(c.half_life) }}</b>
            </UiButton>
          </div>
          <p class="hint"><Info /> 选择类型可在设置中修改。固定的核心记忆不使用此处的半衰期</p>
        </section>
        <section class="panel">
          <header class="panel-head">
            <h2><TimerReset />维护记录</h2>
            <UiButton class="link" type="button" @click="go('settings', { setting: 'maintenance' })">
              前往维护
            </UiButton>
          </header>
          <JobList :items="jobs" />
        </section>
      </div>
    </template>
  </div>
</template>
<style scoped>
.page {
  container: life / inline-size;
}
.top {
  grid-template-columns: minmax(0, 1.6fr) minmax(355px, 1fr);
}
.panel-head :deep(.choice) {
  width: auto;
  max-width: 150px;
}
.panel-head + * {
  margin-top: 0;
}
.forecast .panel-head {
  gap: 12px;
}
.counts {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: clamp(10px, 1.3cqi, 18px);
  margin: 16px 0 12px;
}
.active {
  --ink: var(--teal);
  --paper: var(--teal-bg);
}
.fading {
  --ink: var(--amber);
  --paper: var(--amber-bg);
}
.dormant {
  --ink: var(--purple);
  --paper: var(--purple-bg);
}
.deleting {
  --ink: var(--red);
  --paper: var(--red-bg);
}
.counts > div {
  background: color-mix(in srgb, var(--paper) 82%, var(--surface));
  border-radius: 16px;
  padding: 13px 18px;
}
.counts dt,
.stage-item b {
  display: flex;
  gap: 8px;
  align-items: center;
  font-size: 13px;
  font-weight: 610;
  color: var(--ink);
}
.counts dd {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 3px 8px;
  line-height: 1.25;
  margin-top: 5px;
}
.counts dd b {
  font-size: clamp(22px, 2.15cqi, 28px);
  font-weight: 670;
  letter-spacing: -0.03em;
  overflow-wrap: anywhere;
}
.counts dd span {
  color: var(--ink);
  font-weight: 580;
  font-size: 13px;
}
.simulator,
.phases {
  gap: 17px;
  justify-content: space-between;
}
.stage-chart {
  display: grid;
  gap: 5px;
  font-size: 13px;
}
.stage-chart > div {
  display: grid;
  grid-template-columns: 1fr 1fr 1fr;
  gap: 5px;
  align-items: center;
  text-align: right;
}
.stage-chart > div > :first-child {
  text-align: left;
}
.stage-title {
  font-size: 12px;
  color: var(--muted);
  padding: 0 10px 4px 0;
}
.stage-item {
  position: relative;
  padding: 12px 10px 12px 5px;
  min-height: 49px;
}
.stage-item b {
  gap: 12px;
}
.stage-item:not(:last-child):after {
  position: absolute;
  left: 10px;
  top: calc(50% + 9px);
  height: calc(100% - 13px);
  content: '';
  width: 2px;
  background: var(--line);
}
.stage-item .dot {
  width: 12px;
  height: 12px;
  border: 2px solid var(--surface);
  box-shadow: 0 0 0 3px var(--paper);
  color: var(--ink);
}
.stage-item strong {
  color: var(--teal);
  font-weight: 620;
}
.stage-item span {
  font-weight: 550;
}
.adjustment {
  display: grid;
  gap: 8px;
  padding: 14px 16px;
  border-radius: 16px;
  background: var(--subtle);
  font-size: 13px;
}
.adjustment label {
  font-weight: 560;
}
.adjustment label b {
  color: var(--brand);
  font-size: 15px;
}
.adjustment input {
  width: 100%;
  margin: 0;
}
.snaps {
  display: flex;
  gap: 6px;
}
.snaps button {
  min-width: 37px;
  min-height: 30px;
  border-radius: 999px;
  background: var(--surface);
  color: var(--muted);
  border: 1px solid var(--line);
  font-weight: 600;
}
.snaps button[aria-pressed='true'],
.snaps button:hover {
  color: var(--brand);
  background: var(--tint);
  border-color: var(--berry);
}
.rows .row span {
  display: flex;
  gap: 7px;
  align-items: center;
}
.rows .row .icon-tile {
  width: 26px;
  height: 26px;
  border-radius: 9px;
}
.rows .row :deep(.icon-tile svg) {
  height: 15px;
  width: 15px;
}
@container life (width < 815px) {
  .top {
    grid-template-columns: minmax(0, 1fr);
  }
  .stage-item {
    min-height: 42px;
    padding-block: 8px;
  }
}
@container life (width < 650px) {
  .counts {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .forecast .segment {
    width: 100%;
    justify-content: space-between;
  }
  .forecast .segment button {
    flex: 1;
    padding-inline: 3px;
    font-size: 12px;
  }
  .counts > div {
    padding: 13px;
  }
  .adjustment {
    padding: 13px;
  }
}
@container life (width < 390px) {
  .counts dd span {
    font-size: 12px;
  }
  .stage-item b {
    gap: 6px;
  }
  .stage-chart {
    font-size: 12px;
  }
  .rows .row .icon-tile {
    display: none;
  }
  .stage-item {
    padding-inline: 5px 0;
  }
  .stage-title {
    padding-right: 0;
  }
}
.rows {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 0 22px;
  margin: 12px 0;
}
.rows button {
  font-size: 13px;
  padding: 10px 3px;
  border-bottom: 1px solid var(--line);
}
.rows button b {
  color: var(--primary);
}
.rows button:hover {
  background: var(--subtle);
}
.rows + .hint .lucide {
  width: 14px;
  height: 14px;
}
@media (max-width: 500px) {
  .rows {
    gap: 0 10px;
  }
  .rows button {
    gap: 4px;
  }
}
</style>
