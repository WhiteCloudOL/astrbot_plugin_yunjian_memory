<script setup lang="ts">
import { computed, ref } from 'vue'
import {
  ArrowRight,
  Boxes,
  CalendarPlus,
  CheckCheck,
  ChevronRight,
  CircleAlert,
  Clock3,
  Cpu,
  FileStack,
  FlaskConical,
  Layers3,
  ListChecks,
  Orbit,
  Plus,
  ScanSearch,
  ScrollText,
  SlidersHorizontal,
  Timer,
  TrendingUp,
  UsersRound,
} from '@lucide/vue'
import { chartDays, bytes, numberText, percent } from '../format'
import { createMemory, go, overview } from '../workspace'
import { providerSlots, type MemoryState } from '../types'
import IndexProgress from '../components/IndexProgress.vue'
import WindowList from '../components/WindowList.vue'
import JobList from '../components/JobList.vue'
import MemoryLinks from '../components/MemoryLinks.vue'
import TrendChart from '../components/TrendChart.vue'
import State from '../components/State.vue'

const data = computed(() => overview.value!)
const span = ref(14)
const records = computed(() => data.value.trend.slice(-span.value))
const trend = computed(() => [
  { name: '新增记忆', values: records.value.map((r) => r.new), color: 'var(--plot-blue)' },
  { name: '有效召回', values: records.value.map((r) => r.hits), color: 'var(--plot-teal)' },
])
const buckets = computed(() => {
  const { active, fading, dormant, archived, total } = data.value
  const rest = Math.max(0, total - active - fading - dormant - archived)
  const entries: [string, number, string, MemoryState?][] = [
    ['活跃', active, 'var(--plot-blue)', 'active'],
    ['淡化', fading, 'var(--plot-teal)', 'fading'],
    ['休眠', dormant, 'var(--plot-purple)', 'dormant'],
    ['归档', archived, 'var(--plot-gray)', 'archived'],
  ]
  if (rest) entries.push(['其他', rest, 'var(--plot-gold)'])
  let offset = 0
  return entries.map(([label, n, color, state]) => {
    const value = (100 * n) / Math.max(total, 1)
    const item = { label, n, color, value, state, offset }
    offset += value
    return item
  })
})
const today = computed(() =>
  new Date(
    (data.value.trend.at(-1)?.day ?? new Date().toISOString().slice(0, 10)) + 'T12:00:00',
  ).toLocaleDateString('zh-CN', { month: 'long', day: 'numeric', weekday: 'long' }),
)
const providers = computed(() =>
  (Object.keys(providerSlots) as (keyof typeof providerSlots)[]).map((key) => {
    const slot = providerSlots[key]
    const id = data.value.providers[key]
    const model = data.value.models.find((m) => m.id === id && m.type === slot.type)
    return {
      key,
      label: slot.label,
      value: id
        ? model && model.model !== id && model.model
          ? id + ' · ' + model.model
          : id
        : slot.fallback,
      missing: !!id && !model,
    }
  }),
)
</script>
<template>
  <div class="page">
    <header class="page-head">
      <div class="row title-row">
        <h1>记忆概览</h1>
        <span class="muted">{{ today }}</span>
      </div>
      <div class="row">
        <button type="button" class="btn" @click="go('lab')"><FlaskConical />测试召回</button>
        <button type="button" class="btn primary" @click="createMemory()"><Plus />新建记忆</button>
      </div>
    </header>
    <aside class="notice warning" v-if="data.warnings.length">
      <CircleAlert />
      <div class="grow">
        <p v-for="w in data.warnings" :key="w">{{ w }}</p>
      </div>
      <button type="button" class="link" @click="go('settings', { setting: 'maintenance' })">
        检查<ChevronRight />
      </button>
    </aside>
    <section class="panel start" v-if="!data.total">
      <span class="icon-tile"><FileStack /></span>
      <div class="grow stack tight">
        <h2>从第一条记忆开始</h2>
        <p class="muted">
          试着在私聊中发送「/云笺 记住 我喜欢喝无糖乌龙茶」。之后新开同一人格的会话，问问机器人你喜欢喝什么
        </p>
        <p class="hint">
          关键词检索可直接使用，无需安装本地推理引擎。也可以复用 AstrBot 已配置的服务来提取记忆或按语义查找
        </p>
      </div>
      <button type="button" class="btn" @click="go('settings', { setting: 'extract_provider' })">
        <SlidersHorizontal />选择模型
      </button>
    </section>
    <div class="grid home-grid">
      <section class="panel trends stack">
        <dl class="metric-grid">
          <div>
            <dt><CalendarPlus />今日新增</dt>
            <dd>{{ numberText(data.today_new) }}</dd>
          </div>
          <div>
            <dt><ScanSearch />今日有效召回</dt>
            <dd>{{ numberText(data.today_hits) }}</dd>
          </div>
          <div>
            <dt><Layers3 />平均注入</dt>
            <dd>{{ numberText(data.avg_tokens, 1) }} <small>Token</small></dd>
          </div>
          <div>
            <dt><Timer />检索延迟</dt>
            <dd>{{ numberText(data.latency_ms, 1) }} <small>ms</small></dd>
          </div>
        </dl>
        <div class="divider" />
        <div class="panel-head">
          <h2><TrendingUp />记忆与召回趋势</h2>
          <div class="segment">
            <button
              type="button"
              v-for="d in [7, 14]"
              :key="d"
              :aria-pressed="span === d"
              @click="span = d"
            >
              {{ d }} 天
            </button>
          </div>
        </div>
        <TrendChart
          v-if="records.length"
          :labels="chartDays(records)"
          :series="trend"
          title="新增记忆与有效召回"
          :height="190"
        />
        <State
          v-else
          compact
          title="尚无趋势数据"
          hint="记录产生后，可在这里查看每天新增的记忆与召回情况"
        />
      </section>
      <section class="panel distribution">
        <header class="panel-head">
          <h2><Orbit />记忆状态</h2>
          <button type="button" class="link" @click="go('lifecycle')">查看生命周期<ChevronRight /></button>
        </header>
        <div class="state-view">
          <button type="button" aria-label="查看全部记忆" class="ring" @click="go('memories')">
            <svg viewBox="0 0 120 120" aria-hidden="true">
              <circle cx="60" cy="60" r="50" stroke="var(--line)" />
              <circle
                v-for="b in buckets.filter((b) => b.n)"
                :key="b.label"
                cx="60"
                cy="60"
                r="50"
                pathLength="100"
                :stroke="b.color"
                :stroke-dasharray="Math.max(b.value - (b.value === 100 ? 0 : 0.65), 0.18) + ' 100'"
                :stroke-dashoffset="-b.offset"
                transform="rotate(-90 60 60)"
              />
            </svg>
            <span
              ><b :class="{ long: data.total >= 100000 }">{{ numberText(data.total) }}</b
              ><small>全部记忆</small></span
            >
          </button>
          <div class="legend">
            <button
              v-for="b in buckets"
              :key="b.label"
              type="button"
              class="row"
              :disabled="!b.state"
              @click="go('memories', { filters: { state: b.state } })"
              :title="b.state ? '查看' + b.label + '记忆' : '包括已失效和已替代的记忆'"
            >
              <i class="dot" :style="{ background: b.color }" /><span>{{ b.label }}</span
              ><strong>{{ numberText(b.n) }}</strong
              ><small>{{ percent(b.value / 100, 0) }}</small>
            </button>
          </div>
        </div>
        <button class="people-link row" type="button" @click="go('people')">
          <span class="icon-tile teal"><UsersRound /></span><span class="grow">人物档案</span
          ><b>{{ numberText(data.people) }}</b
          ><ChevronRight class="soft" />
        </button>
      </section>
      <section class="panel recent">
        <header class="panel-head">
          <h2><Clock3 />最近记忆</h2>
          <button type="button" class="link" @click="go('memories')">查看全部<ArrowRight /></button>
        </header>
        <MemoryLinks v-if="data.recent.length" :items="data.recent.slice(0, 5)" owner status />
        <State v-else title="还没有记忆" hint="有意义的事实、偏好与经历会在这里出现">
          <button type="button" class="btn" @click="createMemory()"><Plus />添加一条</button>
        </State>
      </section>
      <section class="panel runtime">
        <header class="panel-head">
          <h2><Cpu />运行状态</h2>
          <button type="button" class="link" @click="go('usage')">详细用量<ChevronRight /></button>
        </header>
        <div class="status-list">
          <IndexProgress :index="data.index" />
          <div class="row between">
            <span class="row"><CheckCheck />本地检索缓存命中率</span
            ><strong>{{ percent(data.cache_rate) }}</strong>
          </div>
          <div class="row between">
            <span class="row"><FileStack />数据库体积</span><strong>{{ bytes(data.db_bytes) }}</strong>
          </div>
          <details>
            <summary>
              <span class="row grow"><Boxes />模型状态</span
              ><span :class="{ warning: providers.some((m) => m.missing) }">{{
                providers.some((m) => m.missing)
                  ? '有实例不可用'
                  : data.models.length
                    ? data.models.length + ' 个可选'
                    : '未配置模型'
              }}</span
              ><ChevronRight />
            </summary>
            <div class="models">
              <p v-if="!data.models.length" class="hint">
                自动提取需要 AstrBot 聊天模型，手动记住和本地检索仍可用
              </p>
              <dl class="kv">
                <template v-for="m in providers" :key="m.key">
                  <dt>{{ m.label }}</dt>
                  <dd :class="{ warning: m.missing }">{{ m.value }}{{ m.missing ? '（不可用）' : '' }}</dd>
                </template>
              </dl>
              <button type="button" class="link" @click="go('settings', { setting: 'extract_provider' })">
                管理模型<ArrowRight />
              </button>
            </div>
          </details>
          <details>
            <summary>
              <span class="row grow"><Clock3 />待整理窗口</span>
              <span>{{ numberText(data.window_counts.open) }} 条积累中</span><ChevronRight />
            </summary>
            <WindowList :counts="data.window_counts" :sources="data.window_sources" />
          </details>
          <details>
            <summary>
              <span class="row grow"><ListChecks />后台任务</span
              ><span>{{ numberText(data.queue) }} 项排队</span><ChevronRight />
            </summary>
            <JobList :items="data.jobs.slice(0, 5)" />
          </details>
          <button type="button" class="btn" @click="go('settings', { setting: 'maintenance' })">
            <ScrollText />诊断与维护
          </button>
        </div>
      </section>
    </div>
  </div>
</template>
<style scoped>
.title-row {
  gap: 15px;
}
.title-row span {
  font-size: 13px;
  border-left: 1px solid var(--border);
  padding-left: 15px;
  line-height: 1.1;
}
.start {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 16px;
  font-size: 13px;
}
.start .grow {
  min-width: min(100%, 300px);
}
.start .icon-tile {
  width: 52px;
  height: 52px;
  border-radius: 17px;
}
.start .icon-tile svg {
  width: 26px;
  height: 26px;
}
.home-grid {
  grid-template-columns: minmax(0, 1.7fr) minmax(333px, 1fr);
}
.trends {
  gap: 18px;
  justify-content: space-between;
}
.trends .panel-head + * {
  margin-top: -6px;
}
.metric-grid {
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 0;
}
.metric-grid > div {
  padding-left: clamp(12px, 1.9vw, 35px);
  border-left: 1px solid var(--line);
}
.metric-grid > div:first-child {
  border: none;
  padding-left: 0;
}
.metric-grid dd {
  font-size: clamp(24px, 2.1vw, 33px);
  line-height: 1.35;
  margin-top: 7px;
}
.metric-grid svg {
  color: var(--primary);
}
.metric-grid > div:nth-child(2) svg {
  color: var(--teal);
}
.metric-grid > div:nth-child(3) svg {
  color: var(--purple);
}
.metric-grid > div:nth-child(4) svg {
  color: var(--blue);
}

.distribution {
  display: flex;
  flex-direction: column;
}
.state-view {
  display: flex;
  align-items: center;
  flex: 1;
  flex-wrap: wrap;
  justify-content: center;
  gap: clamp(6px, 1.1vw, 18px);
  margin: 14px 0 20px;
}
.ring {
  display: grid;
  place-items: center;
  max-width: 215px;
  flex: 1;
  min-width: 143px;
  position: relative;
  aspect-ratio: 1;
}
.ring svg {
  width: 100%;
  height: 100%;
  fill: none;
  stroke-width: 10.8;
}
.ring span {
  position: absolute;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 2px;
}
.ring b {
  font-size: clamp(24px, 2.05vw, 32px);
  line-height: 1.3;
  letter-spacing: -0.04em;
}
.ring .long {
  font-size: 20px;
}
.ring:hover {
  color: var(--primary);
}
.ring small,
.legend small {
  color: var(--muted);
}
.legend {
  flex: 1;
  min-width: min(100%, 154px);
}
.legend button {
  width: 100%;
  border-radius: 10px;
  padding: 9px 6px;
  gap: 8px;
  font-size: 13px;
}
.legend button:disabled {
  opacity: 1;
  cursor: default;
}
.legend button:hover:not(:disabled) {
  background: var(--hover);
}
.legend button span {
  color: var(--muted);
  margin-right: auto;
}
.legend small {
  width: 34px;
  text-align: right;
}
.people-link {
  width: 100%;
  background: var(--subtle);
  border-radius: 14px;
  padding: 12px 14px;
  text-align: left;
  font-size: 14px;
  font-weight: 550;
}
.people-link:hover {
  background: var(--hover);
}
.people-link b {
  font-size: 18px;
}
.recent .panel-head + * {
  margin-top: 6px;
}
.status-list {
  display: flex;
  flex-direction: column;
  font-size: 14px;
}
.status-list > div,
.status-list details {
  border-bottom: 1px solid var(--line);
  padding: 14px 0;
}
.status-list > div:first-child {
  padding-top: 6px;
}
.status-list > div > span .lucide,
.status-list summary span .lucide {
  color: var(--primary);
}
.status-list .btn {
  margin-top: 20px;
}
.status-list summary {
  display: flex;
  align-items: center;
  gap: 8px;
  font-weight: 450;
  list-style: none;
  padding: 0;
  min-height: 21px;
}
.status-list summary span:nth-child(2) {
  font-size: 13px;
  font-weight: 550;
}
.status-list summary > .lucide {
  color: var(--soft);
}
.status-list summary::-webkit-details-marker {
  display: none;
}
.status-list details[open] summary > .lucide {
  transform: rotate(90deg);
}
.models .kv {
  margin-block: 12px;
  font-size: 12px;
  gap: 8px 14px;
}
@media (max-width: 1180px) {
  .ring {
    min-width: 136px;
  }
  .legend {
    min-width: 140px;
  }
  .legend button {
    padding-inline: 2px;
    gap: 6px;
  }
  .metric-grid > div {
    padding-left: 12px;
  }
}
@media (max-width: 955px) {
  .home-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .trends,
  .recent {
    grid-column: 1/-1;
  }
  .distribution {
    order: 1;
  }
  .runtime {
    order: 2;
  }
  .recent {
    order: 3;
  }
}
@media (max-width: 680px) {
  .home-grid {
    grid-template-columns: minmax(0, 1fr);
  }
  .metric-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
    row-gap: 16px;
  }
  .metric-grid > div:nth-child(odd) {
    padding-left: 0;
    border: none;
  }
  .metric-grid > div:nth-child(even) {
    padding-left: 23px;
  }

  .metric-grid dd {
    margin-top: 2px;
  }
  .ring {
    min-width: 138px;
  }
  .title-row span {
    font-size: 12px;
  }
  .trends .segment button {
    padding-inline: 7px;
    font-size: 12px;
  }
  .trends {
    gap: 14px;
  }
  .recent {
    order: 2;
  }
  .runtime {
    order: 3;
  }
  .start .icon-tile {
    display: none;
  }
}
</style>
