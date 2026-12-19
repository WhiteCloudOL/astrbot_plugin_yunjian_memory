<script setup lang="ts">
import Choice from '../components/Choice.vue'

import { computed, ref, watch } from 'vue'
import {
  Archive,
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
  const t = Array.from({ length: 61 }, (_, i) => (days.value * i) / 60)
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
    remaining: base[60] / 100,
    reinforced: boost[60] / 100,
  }
})
const jobs = computed(() => lifecycle.value?.jobs ?? [])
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
        <p>模拟自然衰减，检查哪些记忆即将归档。模拟不会更新实际数据</p>
      </div>
      <button class="btn" type="button" @click="go('settings', { setting: 'half_' + kind })">
        <SlidersHorizontal />调整半衰期
      </button>
    </header>
    <State
      v-if="!lifecycle.value"
      :busy="lifecycle.busy"
      :error="lifecycle.error"
      @retry="lifecycle.run()"
    />
    <template v-else>
      <div class="grid top">
        <section class="panel stack">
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
          <div class="row between wrap">
            <div class="segment" role="group" aria-label="预测天数">
              <button
                type="button"
                v-for="n in [7, 30, 90, 180, 365]"
                :key="n"
                :aria-pressed="days === n"
                @click="setDay(n)"
              >
                {{ n }} 天
              </button>
            </div>
            <span class="hint">基础半衰期 {{ dayText(curve?.half_life ?? null) }}</span>
          </div>
          <template v-if="simulation">
            <TrendChart
              :title="types[kind] + '的模拟衰减'"
              :labels="simulation.labels"
              :series="simulation.series"
              :maximum="100"
              unit="%"
              :height="221"
            />
            <div class="inset stack">
              <label class="row wrap"
                >模拟半衰期倍数<input
                  type="range"
                  min="1"
                  max="8"
                  step=".25"
                  v-model.number="multiplier"
                /><strong>{{ numberText(multiplier, 2) }} ×</strong></label
              >
              <p>
                {{ days }} 天后，基础活跃度
                <strong class="accent">{{ percent(simulation.remaining) }}</strong>，模拟强化后
                <strong class="success">{{ percent(simulation.reinforced) }}</strong>
              </p>
            </div>
          </template>
          <p v-else class="notice">固定记忆不随时间自然淡化</p>
        </section>
        <section class="panel stack forecast">
          <h2 class="row"><CalendarClock class="accent" />未来 {{ days }} 天</h2>
          <p class="hint">根据当前数据与配置预测。滑块只改变左侧示例，不会影响全库预测</p>
          <dl class="counts" :aria-busy="lifecycle.busy">
            <div v-for="(n, state) of lifecycle.value.forecast" :key="state">
              <dt>
                <span class="badge" :class="state"><i class="dot" />{{ states[state] }}</span>
              </dt>
              <dd>{{ lifecycle.busy ? '…' : numberText(n) }}</dd>
            </div>
          </dl>
          <hr class="divider" />
          <h3>{{ types[kind] }}的预计转换时间</h3>
          <dl class="kv" v-if="curve">
            <dt>从活跃到淡化</dt>
            <dd>{{ dayText(curve.fading_days) }}</dd>
            <dt>从活跃到休眠</dt>
            <dd>{{ dayText(curve.dormant_days) }}</dd>
            <dt>从活跃到归档</dt>
            <dd>{{ dayText(curve.archive_days) }}</dd>
          </dl>
          <p class="hint">从最近一次有效强化开始，假设没有新的互动。实际时间受每条记忆的稳定性影响</p>
        </section>
      </div>
      <div class="grid two">
        <section class="panel">
          <header class="panel-head">
            <h2><Archive />即将归档</h2>
            <button class="link" type="button" @click="go('memories', { filters: { state: 'dormant' } })">
              查看休眠记录
            </button>
          </header>
          <MemoryLinks
            v-if="lifecycle.value.upcoming.length"
            :items="lifecycle.value.upcoming"
            status
            owner
            deadline
          />
          <State v-else compact title="暂无即将归档的记忆" hint="归档后仍可在明确回忆过去时查找" />
        </section>
        <section class="panel">
          <header class="panel-head">
            <h2><Pin />固定保护</h2>
            <button class="link" type="button" @click="go('memories', { filters: { pinned: true } })">
              查看全部固定
            </button>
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
            <button
              type="button"
              v-for="c in lifecycle.value.curves"
              :key="c.kind"
              class="row between"
              @click="go('settings', { setting: 'half_' + c.kind })"
            >
              <span>{{ types[c.kind] || c.kind }}</span><b>{{ dayText(c.half_life) }}</b>
            </button>
          </div>
          <p class="hint"><Info /> 选择类型可在设置中修改。固定的核心记忆不使用此处的半衰期</p>
        </section>
        <section class="panel">
          <header class="panel-head">
            <h2><TimerReset />维护记录</h2>
            <button class="link" type="button" @click="go('settings', { setting: 'maintenance' })">
              前往维护
            </button>
          </header>
          <JobList :items="jobs" />
        </section>
      </div>
    </template>
  </div>
</template>
<style scoped>
.top {
  grid-template-columns: minmax(0, 1.65fr) minmax(290px, 1fr);
}
.panel-head :deep(.choice) {
  width: auto;
  max-width: 150px;
}
.panel-head + * {
  margin-top: 0;
}
.forecast {
  justify-content: space-between;
}
.counts {
  display: grid;
  gap: 16px;
  grid-template-columns: repeat(2, minmax(0, 1fr));
}
.counts dd {
  font-weight: 640;
  font-size: 26px;
  letter-spacing: -0.02em;
  margin-top: 5px;
}
.counts .badge {
  padding-inline: 9px;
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
@media (max-width: 860px) {
  .top {
    grid-template-columns: minmax(0, 1fr);
  }
  .counts {
    grid-template-columns: repeat(4, minmax(0, 1fr));
  }
}
@media (max-width: 500px) {
  .counts {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .segment button {
    padding-inline: 8px;
  }
  .rows {
    gap: 0 10px;
  }
  .rows button {
    gap: 4px;
  }
}
</style>
