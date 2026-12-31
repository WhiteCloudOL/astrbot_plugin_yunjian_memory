<script setup lang="ts">
import { computed, ref } from 'vue'
import {
  ArrowDown,
  ArrowRight,
  ArrowUp,
  Boxes,
  ChartPie,
  CheckCheck,
  ChevronRight,
  CircleAlert,
  Clock3,
  Cpu,
  FileStack,
  FlaskConical,
  Feather,
  ListChecks,
  Plus,
  Sparkles,
  ScrollText,
  SlidersHorizontal,
  Timer,
  TrendingUp,
  UsersRound,
  Zap,
} from '@lucide/vue'
import { chartDays, bytes, numberText, percent } from '../format'
import { createMemory, go, overview } from '../workspace'
import { providerSlots, type MemoryState } from '../types'
import MetricCard from '../ui/MetricCard.vue'
import IndexProgress from '../components/IndexProgress.vue'
import WindowList from '../components/WindowList.vue'
import JobList from '../components/JobList.vue'
import MemoryLinks from '../components/MemoryLinks.vue'
import TrendChart from '../components/TrendChart.vue'
import State from '../components/State.vue'

const windowsOpen = ref(false)
const data = computed(() => overview.value!)
const firstSteps = computed(() => {
  const { window_counts: windows, providers, models } = data.value
  if (windows.paused)
    return {
      hint: '自动整理已暂停。仍然可以手动记住内容，或到采集设置里查看开关。',
      label: '采集设置',
      setting: 'auto_capture',
    }
  if (windows.quota_exhausted)
    return {
      hint: '今日模型额度已用完。可以先手动记录，额度恢复后会继续整理。',
      label: '查看额度',
      setting: 'daily_calls',
    }
  const chats = models.filter((model) => model.type === 'llm')
  if (!chats.length)
    return {
      hint: '手动记录与本地检索可以直接使用。要自动整理，请先在 AstrBot 添加聊天模型。',
      label: '模型设置',
      setting: 'extract_provider',
    }
  if (providers.extract_provider && !chats.some((model) => model.id === providers.extract_provider))
    return {
      hint: '当前提取模型不可用。可以改选其他聊天模型，或跟随会话。',
      label: '更换模型',
      setting: 'extract_provider',
    }
  return {
    hint:
      windows.open || windows.pending || windows.running
        ? '已有聊天等待整理，符合条件的内容会自动写入。'
        : '想让云笺自动整理对话，可以先选好要采集的会话。',
    label: '查看采集范围',
    setting: 'capture_whitelist_enabled',
  }
})
const indexAttention = computed(
  () => !!data.value.index.error || ['failed', 'building'].includes(data.value.index.state),
)
const span = ref(14)
const metrics = computed(() => {
  const current = data.value
  const yesterday = current.trend.at(-2)
  const samples = current.trend.at(-1)?.recalls
  return [
    {
      label: '今日新增',
      icon: Feather,
      color: 'berry',
      unit: '条',
      value: current.today_new,
      previous: yesterday?.new || (yesterday?.recalls ? 0 : null),
    },
    {
      label: '今日有效召回',
      icon: Sparkles,
      color: 'mint',
      unit: '次',
      value: current.today_hits,
      previous: yesterday?.recalls ? yesterday.hits : null,
    },
    {
      label: '平均注入',
      icon: Zap,
      color: 'lilac',
      unit: '词元',
      value: current.avg_tokens,
      previous: samples && yesterday?.recalls ? yesterday.tokens / yesterday.recalls : null,
    },
    {
      label: '检索延迟',
      icon: Timer,
      color: 'peach',
      unit: '毫秒',
      value: current.latency_ms,
      previous: samples && yesterday?.recalls ? yesterday.latency_ms : null,
    },
  ].map((item) => ({
    ...item,
    delta: item.previous == null ? null : Number((item.value - item.previous).toFixed(1)),
  }))
})
const records = computed(() => data.value.trend.slice(-span.value))
const trend = computed(() => [
  { name: '新增记忆', values: records.value.map((r) => r.new), color: 'var(--plot-blue)' },
  { name: '有效召回', values: records.value.map((r) => r.hits), color: 'var(--plot-teal)' },
])
const buckets = computed(() => {
  const { active, fading, dormant, total } = data.value
  const rest = Math.max(0, total - active - fading - dormant)
  const entries: [string, number, string, MemoryState?][] = [
    ['活跃', active, 'var(--plot-teal)', 'active'],
    ['淡化', fading, 'var(--plot-gold)', 'fading'],
    ['休眠', dormant, 'var(--plot-purple)', 'dormant'],
  ]
  if (rest) entries.push(['其他', rest, 'var(--plot-gray)'])
  let offset = 0
  return entries.map(([label, n, color, state]) => {
    const value = (100 * n) / Math.max(total, 1)
    // Rounded caps add a full stroke to each arc. Small arcs need a flat
    // cap so a single item cannot cover the adjacent category.
    const round = value > 6 && value < 100
    const gap = value === 100 ? 0 : Math.min(value * 0.18, 1.7) + (round ? 12 / Math.PI : 0)
    const item = { label, n, color, value, state, offset: offset + gap / 2, arc: value - gap, round }
    offset += value
    return item
  })
})
const selected = ref('')
const hovered = ref('')
const highlight = computed(() => buckets.value.find((b) => b.label === (hovered.value || selected.value)))
function toggleBucket(label: string) {
  selected.value = selected.value === label ? '' : label
  hovered.value = ''
}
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
        <UiButton type="button" class="btn" @click="go('lab')"><FlaskConical />测试召回</UiButton>
        <UiButton type="button" class="btn primary" @click="createMemory()"><Plus />新建记忆</UiButton>
      </div>
    </header>
    <aside class="notice warning" v-if="data.warnings.length">
      <CircleAlert />
      <div class="grow">
        <p v-for="w in data.warnings" :key="w">{{ w }}</p>
      </div>
      <UiButton type="button" class="link" @click="go('settings', { setting: 'maintenance' })">
        检查<ChevronRight />
      </UiButton>
    </aside>
    <section class="panel start" v-if="!data.total" aria-label="初次使用">
      <img
        class="cat-art welcome-art"
        src="../assets/characters/memory-catgirl.webp"
        width="144"
        height="134"
        alt=""
      />
      <div class="start-copy stack tight">
        <h2>从第一条记忆开始</h2>
        <p v-if="data.commands_enabled" class="muted">
          管理员可私聊发送「<span class="command">/云笺 记住 我喜欢喝无糖乌龙茶</span
          >」，再用同一人格问「我喜欢喝什么？」
        </p>
        <p v-else class="muted">聊天命令已关闭。点「新建记忆」，选好角色和会话，就能手动记下第一条。</p>
        <p class="hint">{{ firstSteps.hint }}</p>
      </div>
      <div class="start-links">
        <UiButton type="button" class="btn primary" @click="go('settings', { setting: 'guide' })"
          >配置向导<ChevronRight
        /></UiButton>
        <UiButton type="button" class="btn" @click="go('settings', { setting: firstSteps.setting })">
          <SlidersHorizontal />{{ firstSteps.label }}
        </UiButton>
        <UiButton type="button" class="link" @click="go('settings', { setting: 'commands_enabled' })">
          聊天命令设置<ChevronRight />
        </UiButton>
      </div>
    </section>
    <div class="metrics">
      <MetricCard
        v-for="metric in metrics"
        :key="metric.label"
        :label="metric.label"
        :color="metric.color"
        :value="metric.value"
        :icon="metric.icon"
        :unit="metric.unit"
        :precision="1"
      >
        <span
          v-if="metric.delta != null"
          class="delta"
          :title="'昨日 ' + numberText(metric.previous, 1) + ' ' + metric.unit"
        >
          较昨日
          <b v-if="metric.delta"
            ><component
              :is="metric.delta > 0 ? ArrowUp : ArrowDown"
              :aria-label="metric.delta > 0 ? '增加' : '减少'"
            />{{ numberText(Math.abs(metric.delta), 1) }}</b
          >
          <b v-else>持平</b>
        </span>
        <span v-else class="delta">暂无对比数据</span>
      </MetricCard>
    </div>
    <div class="grid home-grid">
      <section class="panel trends stack">
        <div class="panel-head">
          <h2><TrendingUp />记忆与召回趋势</h2>
          <div v-rail class="segment">
            <UiButton
              type="button"
              v-for="d in [7, 14]"
              :key="d"
              :aria-pressed="span === d"
              @click="span = d"
            >
              {{ d }} 天
            </UiButton>
          </div>
        </div>
        <TrendChart
          v-if="records.length"
          :labels="chartDays(records)"
          :series="trend"
          title="新增记忆与有效召回"
          :height="220"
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
          <h2><ChartPie />记忆状态</h2>
          <UiButton type="button" class="link" @click="go('lifecycle')"
            >查看生命周期<ChevronRight
          /></UiButton>
        </header>
        <div class="state-view">
          <div class="ring">
            <svg viewBox="0 0 120 120" aria-hidden="true">
              <circle v-if="!data.total" cx="60" cy="60" r="50" stroke="var(--line)" />
              <circle
                v-for="b in buckets.filter((b) => b.n)"
                :key="b.label"
                cx="60"
                cy="60"
                r="50"
                pathLength="100"
                :stroke="b.color"
                :stroke-dasharray="b.arc + ' 100'"
                :stroke-dashoffset="-b.offset"
                :stroke-linecap="b.round ? 'round' : 'butt'"
                :class="{ hot: highlight === b, dim: highlight && highlight !== b }"
                @pointerenter="hovered = b.label"
                @pointerleave="hovered = ''"
                @click="toggleBucket(b.label)"
                transform="rotate(-90 60 60)"
              />
            </svg>
            <UiButton class="ring-label" aria-label="查看全部记忆" @click="go('memories')">
              <b :class="{ long: (highlight?.n ?? data.total) >= 10000 }">{{
                numberText(highlight?.n ?? data.total)
              }}</b>
              <small>{{ highlight?.label || '全部记忆' }}</small>
            </UiButton>
          </div>
          <div class="legend">
            <div
              v-for="b in buckets"
              :key="b.label"
              class="category"
              :class="{ hot: highlight === b }"
              @pointerenter="hovered = b.label"
              @pointerleave="hovered = ''"
              @focusin="hovered = b.label"
              @focusout="hovered = ''"
            >
              <UiButton
                class="state-row"
                :aria-pressed="selected === b.label"
                @click="toggleBucket(b.label)"
                :title="b.state ? '突出显示' + b.label + '记忆' : '包括已失效和已替代的记忆'"
              >
                <i class="dot" :style="{ background: b.color }" /><span>{{ b.label }}</span
                ><strong>{{ numberText(b.n) }}</strong
                ><small>{{ percent(b.value / 100, 0) }}</small>
              </UiButton>
              <UiButton
                v-if="b.state"
                class="state-link"
                :aria-label="'查看' + b.label + '记忆'"
                :title="'查看' + b.label + '记忆'"
                @click="go('memories', { filters: { state: b.state } })"
                ><ChevronRight
              /></UiButton>
            </div>
            <UiButton
              class="due-link row"
              type="button"
              aria-label="查看未来 30 天即将删除的记忆"
              @click="go('memories', { filters: { state: 'deleting' } })"
            >
              <span class="grow">30 天内删除</span>
              <strong>{{ numberText(data.deleting) }}</strong><ChevronRight class="soft" />
            </UiButton>
          </div>
        </div>
        <p v-if="data.total" class="state-outlook">
          <Clock3 />30 天后预计有 {{ numberText(data.fading_30d) }} 条淡化、{{
            numberText(data.dormant_30d)
          }}
          条休眠
        </p>
        <UiButton class="people-link row" type="button" @click="go('people')">
          <span class="icon-tile teal"><UsersRound /></span><span class="grow">人物档案</span
          ><b>{{ numberText(data.people) }}</b
          ><ChevronRight class="soft" />
        </UiButton>
      </section>
    </div>
    <section class="panel runtime">
      <h2><Cpu />运行状态</h2>
      <div class="status-list">
        <IndexProgress
          v-if="!indexAttention"
          :index="data.index"
          class="index-chip"
          :class="data.index.state"
        />
        <UiButton class="chip-stat sky" title="本地检索缓存命中率 · 查看详细用量" @click="go('usage')">
          <CheckCheck />缓存命中 <b>{{ percent(data.cache_rate) }}</b>
        </UiButton>
        <UiButton
          class="chip-stat lilac"
          title="数据库体积 · 查看诊断与维护"
          @click="go('settings', { setting: 'maintenance' })"
        >
          <FileStack />数据库 <b>{{ bytes(data.db_bytes) }}</b>
        </UiButton>
        <details class="run-windows" @toggle="windowsOpen = ($event.target as HTMLDetailsElement).open">
          <summary class="chip-stat honey" :aria-controls="windowsOpen ? 'window-details' : undefined">
            <Clock3 />待整理窗口 <b>{{ numberText(data.window_counts.open) }} 条</b><ChevronRight />
          </summary>
        </details>
      </div>
      <Transition name="expand">
        <div v-if="windowsOpen" class="window-sheet" id="window-details">
          <WindowList :counts="data.window_counts" :sources="data.window_sources" />
        </div>
      </Transition>
      <IndexProgress v-if="indexAttention" class="index-alert" :index="data.index" />
    </section>
    <div class="grid home-grid operations">
      <section class="panel recent">
        <header class="panel-head">
          <h2><Clock3 />最近记忆</h2>
          <UiButton type="button" class="link" @click="go('memories')">查看全部<ArrowRight /></UiButton>
        </header>
        <MemoryLinks v-if="data.recent.length" :items="data.recent.slice(0, 5)" owner status />
        <State compact v-else title="还没有记忆" hint="有意义的事实、偏好与经历会在这里出现">
          <UiButton type="button" class="btn" @click="createMemory()"><Plus />添加一条</UiButton>
        </State>
      </section>
      <section class="panel workbench">
        <header class="panel-head">
          <h2><Boxes />模型与任务</h2>
          <UiButton class="link" @click="go('settings', { setting: 'extract_provider' })"
            >配置模型<ChevronRight
          /></UiButton>
        </header>
        <div class="status-details">
          <details name="runtime">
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
              <UiButton type="button" class="link" @click="go('settings', { setting: 'extract_provider' })">
                管理模型<ArrowRight />
              </UiButton>
            </div>
          </details>

          <details name="runtime">
            <summary>
              <span class="row grow"><ListChecks />后台任务</span
              ><span>{{ numberText(data.queue) }} 项排队</span><ChevronRight />
            </summary>
            <JobList :items="data.jobs.slice(0, 5)" />
          </details>
        </div>
        <div class="health-jump">
          <UiButton class="link" @click="go('settings', { setting: 'maintenance' })"
            ><span class="row"><ScrollText />诊断与维护</span><ChevronRight
          /></UiButton>
          <UiButton class="link" @click="go('usage')"
            ><span class="row"><TrendingUp />详细用量</span><ChevronRight
          /></UiButton>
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
  display: grid;
  grid-template-columns: auto minmax(0, 1fr) auto;
  align-items: center;
  gap: 18px;
  font-size: 14px;
  line-height: 1.65;
  background: linear-gradient(
    107deg,
    var(--tint),
    var(--surface) 64%,
    color-mix(in srgb, var(--amber-bg) 45%, var(--surface))
  );
}
.start .command {
  color: var(--brand);
  user-select: all;
  display: inline-block;
}
.start-links {
  display: flex;
  align-items: center;
  flex-direction: column;
  gap: 6px;
}
.start-links .link {
  font-size: 13px;
  padding: 5px;
  gap: 4px;
}
.start .welcome-art {
  height: auto;
  width: clamp(84px, 12cqi, 134px);
}
@container home (width < 690px) {
  .start {
    grid-template-columns: auto minmax(0, 1fr);
    gap: 9px 14px;
    font-size: 13px;
  }
  .start-links {
    grid-column: 1/-1;
    flex-direction: row;
    flex-wrap: wrap;
    gap: 8px;
  }
  .start-links .btn {
    padding-inline: 11px;
    font-size: 13px;
  }
  .start .welcome-art {
    width: 72px;
  }
}
@container home (width < 495px) {
  .start-copy {
    display: contents;
  }
  .start-copy p {
    grid-column: 1/-1;
  }
  .start .welcome-art {
    width: 59px;
  }
}
.page {
  container: home / inline-size;
  --plot-sky: #73bcee;
}
.metrics {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: clamp(12px, 1.45cqi, 20px);
}
.delta,
.delta b {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 0 4px;
  font-size: 12px;
  color: var(--muted);
}
.delta b {
  color: var(--ink);
  gap: 1px;
}
.delta svg {
  width: 13px;
  height: 13px;
}
.home-grid {
  grid-template-columns: minmax(0, 1.6fr) minmax(373px, 1fr);
}
.trends {
  gap: 18px;
  justify-content: space-between;
}
.trends .panel-head + * {
  margin-top: 0;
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
  gap: clamp(6px, 1.1cqi, 18px);
  margin: 14px 0 18px;
}
.ring {
  display: grid;
  place-items: center;
  max-width: 210px;
  flex: 1;
  min-width: 139px;
  position: relative;
  aspect-ratio: 1;
}
.ring svg {
  width: 100%;
  height: 100%;
  fill: none;
  stroke-width: 12;
}
.ring circle {
  transition:
    stroke-width 0.26s var(--ease-spring),
    opacity 0.2s;
}
.ring circle[stroke-dasharray] {
  cursor: pointer;
}
.ring circle.hot {
  stroke-width: 14;
}
.ring circle.dim {
  opacity: 0.45;
}
.ring-label {
  position: absolute;
  display: grid;
  inset: 18%;
  align-content: center;
  justify-items: center;
  border-radius: 50%;
}
.ring b {
  font-size: clamp(24px, 2.5cqi, 32px);
  line-height: 1.3;
  letter-spacing: -0.04em;
}
.ring .long {
  font-size: 18px;
}
.ring-label:hover {
  color: var(--primary);
}
.ring small,
.legend small {
  color: var(--muted);
  font-size: 12px;
}
.legend {
  flex: 1;
  min-width: min(100%, 158px);
  display: grid;
  gap: 4px;
}
.category {
  display: flex;
  align-items: center;
  border-radius: 12px;
  transition: background-color var(--ease);
}
.category.hot {
  background: var(--subtle);
}
.state-row {
  display: grid;
  flex: 1;
  min-width: 0;
  grid-template-columns: auto auto 1fr 35px;
  align-items: center;
  border-radius: 12px;
  padding: 9px 0 9px 6px;
  gap: 6px;
  font-size: 13px;
  text-align: right;
}
.state-row:only-child {
  margin-right: 26px;
}
.state-row small {
  text-align: right;
}
.state-link {
  display: grid;
  place-items: center;
  width: 26px;
  height: 30px;
  border-radius: 9px;
  color: var(--muted);
}
.state-link:hover {
  background: var(--tint);
  color: var(--primary);
}
.state-outlook {
  color: var(--muted);
  font-size: 12px;
  margin: 0 0 14px;
  display: flex;
  align-items: center;
  gap: 6px;
}
.state-outlook svg {
  width: 15px;
  height: 15px;
}
.due-link {
  padding: 9px 6px;
  border-top: 1px solid var(--line);
  font-size: 13px;
  text-align: left;
  color: var(--muted);
}
.due-link strong {
  color: var(--text);
}
.due-link:hover {
  color: var(--primary);
}
.people-link {
  width: 100%;
  background: var(--subtle);
  border-radius: 14px;
  padding: 10px 14px;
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
.runtime {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 12px 24px;
  padding-block: clamp(14px, 1.6cqi, 24px);
}
.runtime h2 {
  display: flex;
  align-items: center;
  gap: 9px;
}
.runtime h2 svg {
  color: var(--brand);
}
.status-list {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  flex: 1 1 auto;
  max-width: 100%;
  min-width: 0;
  gap: 10px;
  flex-wrap: wrap;
}
.chip-stat,
.index-chip {
  font-size: 13px;
  font-weight: 550;
  display: flex;
  align-items: center;
  gap: 6px;
  justify-content: center;
  padding: 7px 14px;
  min-height: 35px;
  border-radius: 999px;
  max-width: 100%;
  width: auto;
}
.chip-stat b {
  font-weight: 680;
}
.chip-stat svg,
.index-chip :deep(.lucide) {
  width: 15px;
  height: 15px;
  color: inherit;
  flex: none;
}
.sky {
  color: var(--blue);
  background: var(--blue-bg);
}
.chip-stat.lilac {
  color: var(--purple);
  background: var(--purple-bg);
}
.honey {
  color: var(--amber);
  background: var(--amber-bg);
  list-style: none;
}
.index-chip {
  color: var(--teal);
  background: var(--teal-bg);
}
.index-chip.off {
  color: var(--muted);
  background: var(--subtle);
}
.index-chip :deep(.row) {
  gap: 6px;
}
.index-chip :deep(.badge) {
  font-size: inherit;
  font-weight: 680;
  color: inherit;
  padding: 0;
  min-height: 0;
  background: transparent;
}
.index-chip :deep(.dot) {
  display: none;
}
.index-alert {
  flex: 1 0 100%;
  padding: 14px;
  border-radius: 16px;
  background: var(--subtle);
}
.run-windows {
  max-width: 100%;
}
.window-sheet {
  flex: 1 0 100%;
  min-width: 0;
  display: grid;
  grid-template-rows: 1fr;
  transition:
    grid-template-rows 0.3s var(--ease-smooth),
    opacity 0.2s;
}
.expand-enter-from,
.expand-leave-to {
  grid-template-rows: 0fr;
  opacity: 0;
}
.run-windows .lucide-chevron-right {
  transition: transform 0.24s var(--ease-smooth);
}
.run-windows[open] .lucide-chevron-right {
  transform: rotate(90deg);
}
.window-sheet .pending-windows {
  min-height: 0;
  overflow: clip;
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 310px), 1fr));
}
.window-sheet :deep(.pending-windows > p) {
  grid-column: 1/-1;
}
.chip-stat:hover {
  box-shadow: inset 0 0 0 1px currentColor;
}
.operations {
  align-items: start;
}
.status-details {
  display: grid;
  gap: 12px;
}
.status-details details {
  border-radius: 16px;
  border: 1px solid var(--line);
  min-width: 0;
  font-size: 13px;
}
.status-details details[open] {
  padding: 0 14px 14px;
}
.status-details summary {
  display: flex;
  align-items: center;
  gap: 8px;
  font-weight: 560;
  list-style: none;
  padding: 16px 14px;
  border-radius: 15px;
}
.status-details summary:hover {
  background: var(--subtle);
}
.status-details summary span:first-child svg {
  color: var(--brand);
}
.status-details summary span:nth-child(2):not(.warning) {
  color: var(--muted);
}
.status-details summary > .lucide {
  color: var(--muted);
  transition: transform 0.26s var(--ease-smooth);
}
summary::-webkit-details-marker {
  display: none;
}
.status-details details[open] summary {
  margin: 0 -14px 8px;
}
.status-details details[open] summary > .lucide {
  transform: rotate(90deg);
}
.health-jump {
  margin-top: 17px;
  padding: 12px 14px;
  background: var(--subtle);
  border-radius: 15px;
}
.health-jump .link {
  justify-content: space-between;
  width: 100%;
  padding: 6px 0;
  color: var(--text);
}
.health-jump .link:hover {
  color: var(--brand);
}
.health-jump .link span .lucide {
  color: var(--brand);
}
.health-jump .link > .lucide:last-child {
  color: var(--muted);
}
@container home (width < 930px) {
  .status-list {
    flex-basis: 100%;
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 8px;
  }
  .chip-stat,
  .index-chip {
    font-size: 12px;
    padding: 8px 6px;
    gap: 4px;
    width: 100%;
  }
  .index-chip :deep(.row) {
    gap: 4px;
  }
}
@container home (width < 356px) {
  .chip-stat svg:first-child,
  .index-chip :deep(.lucide) {
    display: none;
  }
}
.models .kv {
  margin-block: 12px;
  font-size: 12px;
  gap: 8px 14px;
}
@container home (width < 795px) {
  .home-grid {
    grid-template-columns: minmax(0, 1fr);
  }
  .metrics {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .state-view {
    gap: 4cqi;
  }
  .ring {
    max-width: 180px;
  }
  .legend {
    max-width: 290px;
  }
}
@container home (width < 495px) {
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
  .state-view {
    gap: 7px;
  }
}
</style>
