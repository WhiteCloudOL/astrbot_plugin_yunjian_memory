<script setup lang="ts">
import Choice from '../components/Choice.vue'
import { choices } from '../choices'
import { computed, nextTick, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import {
  CircleAlert,
  ChevronRight,
  MessagesSquare,
  SlidersHorizontal,
  RefreshCw,
  ListOrdered,
  ArrowUp,
  TextQuote,
  CircleCheckBig,
  Clock3,
  FlaskConical,
  Gauge,
  GitCompareArrows,
  KeyRound,
  Layers3,
  LoaderCircle,
  Play,
  ShieldCheck,
} from '@lucide/vue'
import { explain, post } from '../api'
import { bounds, calendar, compact, duration, identityOf, memoryOwner, numberText, stamp } from '../format'
import {
  speakerLabels,
  emptyIdentity,
  modes,
  types,
  type LabInput,
  type LabResult,
  type Mode,
} from '../types'
import { changed, refreshing, confirmAction, notify, overview, route, showMemory } from '../workspace'
import IdentityFields from '../components/IdentityFields.vue'
import ModelWait from '../components/ModelWait.vue'

type Trial = { input: LabInput; output: LabResult }
const message = ref('')
const recent = ref('')
const initial = route.value.filters?.user_id
  ? { ...emptyIdentity, ...route.value.filters }
  : (overview.value?.identities[0] ?? emptyIdentity)
const identity = ref(identityOf(initial))
const conditions = ref<HTMLFormElement>()
const resultHeading = ref<HTMLElement>()
const mode = ref<Mode>('keyword')
const alternate = ref<Mode>('auto')
const compare = ref(false)
const rerank = ref(false)
const budget = ref(overview.value?.max_tokens ?? 2048)
const adjusting = ref(false)
const invalidBudget = computed(
  () => !Number.isInteger(budget.value) || budget.value < 0 || budget.value > 8000,
)
function useChatMode() {
  const live = overview.value
  if (!live) return
  mode.value = live.retrieval_mode
  rerank.value = live.rerank_enabled && mode.value !== 'keyword'
  budget.value = live.max_tokens
  if (alternate.value === mode.value) alternate.value = mode.value === 'keyword' ? 'hybrid' : 'keyword'
}
watch(
  () => overview.value?.max_tokens,
  (next, previous) => {
    if (next != null && budget.value === (previous ?? 2048)) budget.value = next
  },
)
const start = ref('')
const end = ref('')
const trials = shallowRef<Trial[]>([])
const active = ref(0)
const current = computed(() => trials.value[active.value])
const results = computed(() => current.value?.output)
const missReasons: Record<string, string> = {
  group_unresolved: '无法唯一确定来源群，请用群号重试，例如「我在 123456 群里说了什么」',
  no_matching_source: '当前身份在所查群聊和时间范围内没有可用记录，请核对共享权限和整理进度',
  no_visible_memory: '当前身份及查询条件下没有可读记忆，请核对人物、日期和检索范围',
  no_candidates: '没有找到与问题匹配的候选，试试缩短话题或调整日期',
  filtered: '候选均未入选，展开下方条目查看排除原因',
}
const selected = computed(() => new Set(results.value?.selected.map((c) => c.id)))
const running = ref(false)
const error = ref('')
const modesToTest = computed(() => (compare.value ? [mode.value, alternate.value] : [mode.value]))
const costly = computed(() => modesToTest.value.some((m) => m !== 'keyword'))
const effectiveRerank = computed({
  get: () => costly.value && rerank.value,
  set: (v: boolean) => {
    rerank.value = v
  },
})
const examples = [
  { label: '项目进展', text: '我们上个月聊过的项目进展到哪一步了？' },
  { label: '饮食偏好', text: '我现在喜欢喝什么？' },
  { label: '共同约定', text: '上次答应一起做什么？' },
]
const descriptions: Record<Mode, string> = {
  keyword: '按人物和关键词查找，不会调用模型。',
  auto: '根据消息内容和模型可用情况选择检索方式。',
  dense: '优先寻找意思相近的记忆，适合换个说法提问。',
  hybrid: '综合关键词和语义线索，适合人物、事件和具体细节。',
  deep: '对复杂问题进一步检查候选记忆，可能需要更多时间。',
}
const fingerprint = computed(() =>
  JSON.stringify([
    message.value.trim(),
    recent.value,
    start.value,
    end.value,
    modesToTest.value,
    costly.value && rerank.value,
    budget.value,
  ]),
)
const lastInput = ref('')
const outdated = computed(() => lastInput.value !== fingerprint.value)
const stageMax = computed(() => Math.max(1, ...Object.values(results.value?.stages ?? {})))
watch(mode, (next, old) => {
  if (alternate.value === next) alternate.value = old
})
function example(text: string) {
  message.value = text
  conditions.value?.querySelector('textarea')?.focus()
}
function backToQuestion() {
  conditions.value?.scrollIntoView({ block: 'start' })
  conditions.value?.querySelector('textarea')?.focus({ preventScroll: true })
}
let generation = 0
watch(
  [changed, refreshing, identity],
  () => {
    generation++
    running.value = false
    trials.value = []
    error.value = ''
  },
  { deep: true },
)
onBeforeUnmount(() => {
  generation++
})
function stopWaiting() {
  generation++
  running.value = false
  notify('已停止等待，后续对照请求不会发出。已发出的请求仍可能计费')
}
async function run() {
  if (running.value) return
  const id = ++generation
  error.value = ''
  try {
    const text = message.value.trim()
    if (!text) throw new Error('请输入一条待检验的消息')
    if (!identity.value.persona_id) {
      conditions.value?.querySelector<HTMLElement>('.identity-fields .field-grid [role=combobox]')?.focus()
      throw new Error('请选择或填写人格 ID')
    }
    const dates = bounds(start.value, end.value)
    if (compare.value && alternate.value === mode.value) throw new Error('请选择两种不同的策略')
    if (
      costly.value &&
      !(await confirmAction(
        '允许实验调用模型？',
        '当前实验可调用 AstrBot 已配置的向量、重排序或深度回忆模型，可能产生费用。对比实验将分别运行两种策略',
        '允许运行',
      ))
    )
      return
    const context = recent.value
      .split(/\n/)
      .map((line) => line.trim())
      .filter(Boolean)
      .slice(-4)
    if (context.some((line) => [...line].length > 256)) throw new Error('最近消息每行最多 256 字')
    const options = modesToTest.value.map((m) => ({
      text,
      identity: identityOf(identity.value),
      mode: m,
      allow_models: m !== 'keyword',
      budget: budget.value,
      rerank: m !== 'keyword' && rerank.value,
      ...dates,
      recent: context,
    }))
    if (id !== generation) return
    lastInput.value = fingerprint.value
    running.value = true
    trials.value = []
    active.value = 0
    for (const input of options) {
      const output = await post('lab', input)
      if (id !== generation) return
      trials.value = [...trials.value, { input, output }]
    }
  } catch (e) {
    if (id === generation) error.value = explain(e)
  } finally {
    if (id === generation) {
      const finished = running.value && trials.value.length > 0 && !error.value
      running.value = false
      if (finished) {
        await nextTick()
        if (id === generation) {
          resultHeading.value?.focus({ preventScroll: true })
          resultHeading.value?.scrollIntoView({ block: 'start' })
        }
      }
    }
  }
}
</script>
<template>
  <div class="page laboratory">
    <header class="page-head">
      <h1>召回实验室</h1>
      <span class="badge green"><ShieldCheck />只读 · 不强化记忆</span>
    </header>
    <form class="controls stack" @submit.prevent="run" ref="conditions">
      <fieldset class="grid setup" :disabled="running">
        <section class="panel stack ask">
          <header class="row between">
            <h2 class="row">
              <span class="icon-tile"><MessagesSquare /></span>模拟对话
            </h2>
            <span class="hint">Ctrl + 回车 运行</span>
          </header>
          <div class="question">
            <UiTextarea
              v-model="message"
              aria-label="模拟消息"
              rows="3"
              maxlength="768"
              required
              placeholder="像平常聊天一样提问，例如「我上次说想去哪里旅行？」"
              @keydown.ctrl.enter.prevent="conditions?.requestSubmit()"
              @keydown.meta.enter.prevent="conditions?.requestSubmit()"
            />
            <div class="examples row wrap">
              <small class="muted">试试</small>
              <UiButton
                v-for="sample in examples"
                :key="sample.text"
                :title="sample.text"
                type="button"
                @click="example(sample.text)"
                >{{ sample.label }}</UiButton
              >
            </div>
          </div>
          <IdentityFields compact v-model="identity" />
          <details class="fold context">
            <summary>
              <ChevronRight />时间范围与近期对话<span
                class="context-count"
                v-if="recent.trim() || start || end"
                >已补充</span
              >
            </summary>
            <div class="stack">
              <div class="field-grid">
                <label class="field"
                  >起始日期<UiDate
                    type="date"
                    v-model="start"
                    :min="calendar.firstDay"
                    :max="end || calendar.lastDay"
                /></label>
                <label class="field"
                  >结束日期<UiDate
                    type="date"
                    v-model="end"
                    :min="start || calendar.firstDay"
                    :max="calendar.lastDay"
                /></label>
              </div>
              <label class="field"
                >最近消息（每行一条，最多 256 字）<UiTextarea
                  v-model="recent"
                  rows="3"
                  maxlength="2000"
                  placeholder="仅用于补充短句和指代，取最后四条"
              /></label>
            </div>
          </details>
        </section>
        <section class="panel parameters">
          <UiButton
            type="button"
            class="mobile-strategy row"
            aria-label="调整召回策略"
            :aria-expanded="adjusting || invalidBudget"
            aria-controls="strategy-fields"
            @click="adjusting = !adjusting"
            :disabled="invalidBudget"
          >
            <span class="icon-tile purple"><SlidersHorizontal /></span>
            <span class="grow">召回策略</span>
            <span class="strategy-brief"
              >{{ compare ? '策略对比' : modes[mode] }} · {{ numberText(budget) }} Token</span
            >
            <ChevronRight />
          </UiButton>
          <div
            class="strategy-dropdown"
            :class="{ expanded: adjusting || invalidBudget }"
            id="strategy-fields"
          >
            <div class="strategy-fields stack">
              <header class="row between wrap">
                <h2 class="row">
                  <span class="icon-tile purple"><SlidersHorizontal /></span>检索与用量
                </h2>
                <UiButton v-if="overview?.retrieval_mode" class="link" type="button" @click="useChatMode"
                  ><RefreshCw />使用聊天策略</UiButton
                >
              </header>
              <div v-if="overview?.retrieval_mode" class="chat-mode row between wrap">
                <span class="row tight"
                  ><MessagesSquare />当前聊天 · {{ modes[overview.retrieval_mode] }}</span
                >
                <small v-if="overview.retrieval_mode !== 'keyword'">
                  {{
                    overview.index.state === 'ready'
                      ? '向量已就绪'
                      : overview.index.state === 'building'
                        ? '向量构建中'
                        : '向量暂不可用'
                  }}
                  <template v-if="overview.index.dimension"> · {{ overview.index.dimension }} 维</template>
                </small>
              </div>
              <div class="method">
                <div class="row between">
                  <label class="field grow">检索策略<Choice v-model="mode" :options="modes" /></label>
                  <label v-if="compare" class="field grow"
                    >对照策略<Choice
                      v-model="alternate"
                      :options="choices(modes).map((item) => ({ ...item, disabled: item.value === mode }))"
                  /></label>
                </div>
                <p class="hint">
                  {{
                    compare
                      ? '用同一条消息分别运行两种策略，比较入选记忆、预算和用时。'
                      : descriptions[mode]
                  }}
                </p>
              </div>
              <div class="budget-control">
                <div class="row">
                  <label class="row" for="trial-budget">Token 预算</label>
                  <UiInput
                    type="range"
                    v-model.number="budget"
                    aria-label="调节注入上限"
                    min="0"
                    max="8000"
                    step="1"
                  />
                  <UiInput
                    type="number"
                    id="trial-budget"
                    v-model.number="budget"
                    min="0"
                    max="8000"
                    step="1"
                    required
                  />
                </div>
                <div class="levels row wrap" role="group" aria-label="快捷预算">
                  <UiButton
                    type="button"
                    v-for="n in [512, 1024, 2048, 4096]"
                    :key="n"
                    :aria-pressed="budget === n"
                    @click="budget = n"
                    >{{ numberText(n) }}</UiButton
                  >
                </div>
              </div>
              <div class="switches">
                <label class="check"
                  ><GitCompareArrows />对比策略<UiInput type="checkbox" role="switch" v-model="compare"
                /></label>
                <label class="check" :class="{ muted: !costly }"
                  ><ListOrdered />启用重排序<UiInput
                    type="checkbox"
                    role="switch"
                    v-model="effectiveRerank"
                    :disabled="!costly"
                /></label>
              </div>
            </div>
          </div>
        </section>
      </fieldset>
      <div class="panel action">
        <div v-if="error" role="alert" class="notice danger"><CircleAlert />{{ error }}</div>
        <div class="run-line row between">
          <div v-if="costly" class="explanation row">
            <span class="icon-tile amber"><CircleAlert /></span>
            <div>
              <strong>可能调用付费模型</strong>
              <p class="hint">仅关键词检索在本地完成。模型单次默认等待 60 秒，多次调用可能更久。</p>
            </div>
          </div>
          <div v-else class="explanation row">
            <span class="icon-tile teal"><ShieldCheck /></span>
            <div>
              <strong>仅在本地检索</strong>
              <p class="hint">实验不会写入聊天历史，也不会改变召回统计。</p>
            </div>
          </div>
          <ModelWait v-if="running && costly" @stop="stopWaiting" />
          <UiButton v-else class="btn primary" type="submit" :disabled="running">
            <LoaderCircle class="spin" v-if="running" /><Play v-else />{{
              running ? '正在检索…' : compare ? '运行对比' : '运行实验'
            }}
          </UiButton>
        </div>
      </div>
    </form>
    <div class="stack results" :class="{ pending: running }" v-if="running || trials.length">
      <div class="panel row loading" v-if="running && !trials.length">
        <LoaderCircle class="spin" />
        <h2 role="status">正在查找相关记忆</h2>
      </div>
      <template v-if="current && results">
        <div class="row between wrap result-head" tabindex="-1" ref="resultHeading">
          <h2 class="row"><FlaskConical class="accent" />实验结果</h2>
          <p v-if="outdated" class="hint" role="status">条件已修改，下方是上次运行的结果。</p>
          <UiButton class="link" @click="backToQuestion"><ArrowUp />调整条件</UiButton>
        </div>
        <section class="panel stack" v-if="trials.length > 1 || running">
          <h2 class="row"><GitCompareArrows class="accent" />策略对比</h2>
          <div class="grid two comparison">
            <UiButton
              class="stack tight"
              type="button"
              v-for="(trial, i) in trials"
              :key="trial.input.mode"
              :aria-pressed="active === i"
              @click="active = i"
            >
              <strong>{{ modes[trial.input.mode] }}</strong>
              <p>
                {{ trial.output.selected.length }} 条 · {{ numberText(trial.output.tokens) }} Token ·
                {{ duration(trial.output.elapsed_ms) }}
              </p>
            </UiButton>
            <div v-if="running" class="row muted"><LoaderCircle class="spin" />对照检索中</div>
          </div>
        </section>

        <div class="grid readings">
          <div class="stack">
            <section class="panel stack summary">
              <div class="row between wrap">
                <h2>{{ results.intent || '未知意图' }}</h2>
                <span v-if="results.group_filter" class="badge">按来源群筛选</span>
                <span class="badge indigo">{{ modes[current.input.mode] }}</span>
              </div>
              <div class="query">
                <p>{{ compact(current.input.text, 160) }}</p>
                <small class="hint"
                  >{{ memoryOwner(current.input.identity) }} · {{ current.input.identity.bot_id }}</small
                >
              </div>
              <dl class="metric-grid">
                <div>
                  <dt><Layers3 />选中 / 候选</dt>
                  <dd>
                    {{ results.selected.length }} <small>/ {{ results.candidates.length }}</small>
                  </dd>
                </div>
                <div>
                  <dt><Gauge />{{ results.estimated ? '估算' : '实际' }} Token</dt>
                  <dd>
                    {{ numberText(results.tokens) }} <small>/ {{ numberText(results.budget) }}</small>
                  </dd>
                </div>
                <div>
                  <dt><Clock3 />总用时</dt>
                  <dd>{{ duration(results.elapsed_ms) }}</dd>
                </div>
              </dl>
              <p v-for="reason in results.degraded" :key="reason" class="notice warning">
                <CircleAlert />{{ reason }}
              </p>
              <div class="stack tight">
                <h3><TextQuote />注入预览</h3>
                <pre v-if="results.text" class="inset">{{ results.text }}</pre>
                <p v-else class="inset muted">
                  {{ missReasons[results.miss_reason ?? ''] ?? '本次没有注入任何记忆' }}
                </p>
              </div>
              <div class="stack tight" v-if="results.selected.length">
                <h3><CircleCheckBig />最终采用</h3>
                <UiButton
                  v-for="m in results.selected"
                  :key="m.id"
                  type="button"
                  class="selected"
                  :disabled="m.id <= 0"
                  @click="showMemory(m.id)"
                >
                  <span
                    ><span class="badge" v-if="m.subject && speakerLabels[m.subject]">{{
                      speakerLabels[m.subject]
                    }}</span>
                    {{ compact(m.text, 130) }}</span
                  ><small class="success">{{ m.reason }}</small>
                </UiButton>
              </div>
            </section>
          </div>
          <div class="stack analysis">
            <section class="panel stack">
              <h2 class="row"><KeyRound class="accent" />查询与召回路径</h2>
              <p class="muted">{{ results.query || '未扩展查询' }}</p>
              <div v-if="results.keywords.length" class="row wrap tight">
                <span class="badge indigo" v-for="k in results.keywords" :key="k">{{
                  compact(k, 30)
                }}</span>
              </div>
              <p v-if="!Object.keys(results.paths).length" class="hint">没有检索到候选记忆</p>
              <details v-for="(list, label) in results.paths" :key="label" class="fold">
                <summary>
                  {{ label }} <small>{{ list.length }} 条</small>
                </summary>
                <div v-for="(item, i) in list" :key="i" class="row hit">
                  <span class="muted">{{ i + 1 }}</span><span class="grow">{{
                    compact(item.text, 140)
                  }}</span
                  ><b>{{ numberText(item.score, 4) }}</b>
                </div>
                <p v-if="!list.length" class="hint">没有找到符合条件的记忆</p>
              </details>
            </section>
            <section class="panel stack">
              <h2 class="row"><ListOrdered class="accent" />融合排序与取舍</h2>
              <p v-if="!results.candidates.length" class="hint">没有候选项</p>
              <details v-for="(c, i) in results.candidates" :key="c.id" class="fold">
                <summary>
                  {{ i + 1 }}. {{ compact(c.text, 70) }}
                  <span class="badge" :class="{ green: selected.has(c.id) }">{{
                    selected.has(c.id) ? '采用' : '过滤'
                  }}</span>
                </summary>
                <div class="stack tight">
                  <p>
                    <span class="badge" v-if="c.subject && speakerLabels[c.subject]">{{
                      speakerLabels[c.subject]
                    }}</span>
                    {{ c.text }}
                  </p>
                  <p :class="selected.has(c.id) ? 'success' : 'warning'">{{ c.reason }}</p>
                  <dl class="kv">
                    <dt>类型 / 时间</dt>
                    <dd>{{ types[c.kind] || c.kind }} · {{ stamp(c.event_at) }}</dd>
                    <dt>融合得分</dt>
                    <dd>{{ numberText(c.score, 5) }}</dd>
                    <dt>向量相似度</dt>
                    <dd>{{ numberText(c.similarity, 5) }}</dd>
                    <dt>关键词命中</dt>
                    <dd>{{ c.keywords.join('、') || '—' }}</dd>
                    <dt>来自</dt>
                    <dd>{{ c.paths.join('、') || '—' }}</dd>
                  </dl>
                  <UiButton type="button" class="link" v-if="c.id > 0" @click="showMemory(c.id)">
                    查看记忆
                  </UiButton>
                </div>
              </details>
            </section>
            <section class="panel grid two timings">
              <div class="stack">
                <h3>阶段耗时</h3>
                <dl class="kv">
                  <template v-for="(n, k) in results.stages" :key="k"
                    ><dt>
                      {{ k
                      }}<span
                        class="meter"
                        aria-hidden="true"
                        :style="{ '--width': Math.max(0, (n / stageMax) * 100) + '%' }"
                      />
                    </dt>
                    <dd>{{ duration(n) }}</dd></template
                  >
                </dl>
              </div>
              <div class="stack">
                <h3>本地缓存</h3>
                <dl class="kv">
                  <template v-for="(v, k) in results.cache" :key="k"
                    ><dt>{{ k }}</dt>
                    <dd>{{ v ? '命中' : '未命中' }}</dd></template
                  >
                </dl>
                <p v-if="!Object.keys(results.cache).length" class="hint">无缓存记录</p>
              </div>
            </section>
          </div>
        </div>
      </template>
    </div>
  </div>
</template>
<style scoped>
.laboratory .page-head {
  align-items: center;
}
.controls {
  gap: 14px;
}
.setup {
  width: 100%;
  border: 0;
  padding: 0;
  margin: 0;
  min-width: 0;
  grid-template-columns: minmax(0, 1.04fr) minmax(0, 1fr);
}
.strategy-dropdown,
.strategy-fields {
  height: 100%;
}
.strategy-fields {
  gap: 18px;
}
.mobile-strategy {
  display: none;
}
.setup .panel {
  gap: 18px;
  min-width: 0;
  padding: clamp(18px, 1.8vw, 25px);
}
.setup header h2,
.results h2 {
  font-size: 18px;
  gap: 9px;
}
.setup header .icon-tile {
  width: 34px;
  height: 34px;
}
.setup header .link {
  font-size: 13px;
  gap: 6px;
}
.setup .link svg {
  width: 16px;
  height: 16px;
}
.question {
  display: grid;
  gap: 8px;
  padding: 13px;
  border: 1px solid var(--line);
  border-radius: 17px;
  background: var(--subtle);
}
.question:focus-within {
  border-color: var(--berry);
  box-shadow: var(--ui-ring);
}
.question textarea.ui-input {
  width: 100%;
  background: transparent;
  border: none;
  box-shadow: none;
  min-height: 75px;
  padding: 2px 4px;
  line-height: 1.7;
}
.question textarea:focus-visible {
  outline: none;
}
.examples {
  gap: 6px;
  padding: 0 3px;
}
.examples small {
  margin-inline-end: 4px;
}
.examples button,
.levels button {
  border-radius: 999px;
  color: var(--muted);
  background: var(--surface);
  min-height: 29px;
  font-size: 12px;
  font-weight: 560;
  padding: 4px 11px;
}
.examples button:hover,
.levels button[aria-pressed='true'],
.levels button:hover {
  color: var(--brand);
  background: var(--tint);
}
.context {
  margin-top: auto;
}
.context summary {
  display: flex;
  gap: 7px;
  align-items: center;
  min-height: 38px;
  list-style: none;
  font-size: 13px;
  color: var(--brand);
}
.context summary::-webkit-details-marker {
  display: none;
}
.context summary svg {
  width: 15px;
  height: 15px;
  transition: rotate 250ms var(--ease-smooth);
}
.context[open] summary svg {
  rotate: 90deg;
}
.context-count {
  font-weight: 540;
  font-size: 12px;
  color: var(--teal);
  background: var(--teal-bg);
  border-radius: 999px;
  padding: 3px 9px;
}
.chat-mode {
  padding: 11px 14px;
  border-radius: 14px;
  font-size: 13px;
  font-weight: 580;
  background: var(--subtle);
}
.chat-mode small {
  font-weight: 450;
  color: var(--muted);
}
.chat-mode svg {
  color: var(--primary);
  width: 16px;
  height: 16px;
}
.method .field {
  flex-basis: 0;
}
.method p {
  margin-top: 6px;
  line-height: 1.55;
}
.budget-control {
  display: grid;
  gap: 8px;
}
.budget-control label {
  font-size: 13px;
  white-space: nowrap;
  font-weight: 580;
}
.budget-control input[type='number'] {
  width: 80px;
  flex: none;
  padding: 5px;
  min-height: 35px;
  text-align: center;
  font-weight: 610;
}
.budget-control input[type='range'] {
  flex: 1;
  min-width: 50px;
}
.levels {
  gap: 6px;
}
.levels button {
  background: var(--subtle);
  min-width: 58px;
}
.switches {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
  margin-top: auto;
}
.switches .check {
  gap: 7px;
  padding: 11px 13px;
  min-height: 44px;
  border-radius: 15px;
  background: var(--subtle);
  font-size: 13px;
  font-weight: 550;
}
.switches .check:has(:checked) {
  color: var(--brand);
  background: var(--tint);
}
.switches input {
  margin-inline-start: auto;
}
.switches svg {
  width: 17px;
  height: 17px;
  color: var(--muted);
}
.switches label:has(:checked) svg {
  color: var(--brand);
}
.action {
  padding: 17px clamp(17px, 2vw, 26px);
  display: grid;
  gap: 12px;
}
.explanation {
  gap: 12px;
}
.explanation strong {
  font-size: 14px;
  font-weight: 620;
}
.explanation p {
  margin-top: 3px;
  line-height: 1.6;
}
.action .primary {
  min-height: 45px;
  min-width: 157px;
}
.loading {
  justify-content: center;
  min-height: 120px;
}
.results {
  gap: 16px;
}
.results.pending {
  min-height: calc(100dvh - var(--top) - 42px);
}
.result-head {
  gap: 12px;
  outline: none;
}
.result-head .hint {
  margin-right: auto;
}
.readings {
  grid-template-columns: minmax(0, 1.04fr) minmax(0, 1fr);
  align-items: start;
}
.summary {
  gap: 16px;
}
.summary .metric-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 10px;
  padding: 0;
  border: none;
}
.summary .metric-grid div {
  display: grid;
  gap: 9px;
  padding: 15px 14px;
  border-radius: 16px;
  background: var(--tint);
  min-width: 0;
}
.summary .metric-grid div:nth-child(2) {
  background: var(--teal-bg);
}
.summary .metric-grid div:nth-child(3) {
  background: var(--purple-bg);
}
.summary .metric-grid dt {
  font-size: 13px;
  color: var(--text);
  display: flex;
  gap: 6px;
  align-items: center;
  font-weight: 540;
}
.summary .metric-grid dd {
  font-size: 22px;
  line-height: 1.25;
  margin: 0;
  font-weight: 680;
  overflow-wrap: anywhere;
}
.summary .metric-grid dd small {
  font-size: 13px;
  color: var(--text);
  font-weight: 450;
}
.summary .metric-grid dt svg {
  width: 16px;
  height: 16px;
}
.summary .query {
  display: grid;
  justify-items: end;
  gap: 7px;
}
.summary .query p {
  background: var(--tint);
  color: var(--text);
  padding: 11px 14px;
  border-radius: 16px 16px 3px 16px;
  line-height: 1.7;
}
.summary h3 {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 15px;
}
.summary h3 svg {
  width: 17px;
  height: 17px;
  color: var(--primary);
}
.summary pre {
  font-size: 13px;
  line-height: 1.75;
  max-height: 320px;
  overflow: auto;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  border-radius: 15px;
}
.comparison {
  gap: 12px;
}
.comparison button {
  border-radius: 16px;
  background: var(--subtle);
  padding: 15px;
  border: 1px solid transparent;
  text-align: left;
  gap: 6px;
}
.comparison button[aria-pressed='true'] {
  border-color: var(--berry);
  color: var(--brand);
  background: var(--tint);
}
.comparison p {
  font-size: 13px;
}
.selected {
  display: flex;
  flex-direction: column;
  gap: 6px;
  text-align: left;
  padding: 13px 15px;
  background: var(--subtle);
  border-radius: 14px;
  line-height: 1.65;
}
.selected:hover {
  background: var(--hover);
}
.hit {
  font-size: 13px;
  padding-block: 10px;
  align-items: flex-start;
}
.hit + .hit {
  border-top: 1px solid var(--line);
}
.fold .badge {
  margin-left: 8px;
}
.analysis .fold {
  padding-block: 0;
}
.analysis .fold summary {
  font-weight: 580;
  line-height: 1.65;
}
.analysis .fold .stack {
  background: var(--subtle);
  padding: 14px;
  border-radius: 14px;
  gap: 10px;
}
.analysis .fold .kv {
  font-size: 13px;
}
.timings dd {
  min-width: 0;
}
.timings dt {
  display: grid;
  gap: 4px;
}
.meter {
  height: 4px;
  background: var(--line);
  border-radius: 999px;
}
.meter::before {
  content: '';
  display: block;
  height: 100%;
  border-radius: inherit;
  width: var(--width);
  background: var(--berry);
}
@media (max-width: 1080px) {
  .switches .check {
    gap: 5px;
    padding-inline: 10px;
  }
  .switches svg {
    display: none;
  }
  .summary .metric-grid div {
    padding: 12px 10px;
  }
  .summary .metric-grid dd {
    font-size: 19px;
  }
  .summary .metric-grid dt {
    font-size: 12px;
  }
  .summary .metric-grid dt svg {
    display: none;
  }
  .analysis .timings {
    grid-template-columns: 1fr;
  }
}
@media (max-width: 860px) {
  .mobile-strategy {
    display: flex;
    width: 100%;
    gap: 9px;
    text-align: left;
  }
  .mobile-strategy .grow {
    font-size: 16px;
    font-weight: 640;
  }
  .mobile-strategy .icon-tile {
    width: 31px;
    height: 31px;
  }
  .mobile-strategy > svg {
    width: 17px;
    height: 17px;
    color: var(--primary);
    transition: rotate 220ms var(--ease-smooth);
  }
  .mobile-strategy[aria-expanded='true'] > svg {
    rotate: 90deg;
  }
  .strategy-brief {
    font-size: 12px;
    color: var(--muted);
    text-align: right;
    max-width: 54%;
    line-height: 1.6;
  }
  .strategy-fields {
    min-height: 0;
    height: auto;
    gap: 14px;
    overflow: hidden;
    margin-inline: -4px;
    padding-inline: 4px;
    visibility: hidden;
    transition: visibility 250ms;
  }
  .strategy-dropdown {
    height: auto;
    display: grid;
    grid-template-rows: 0fr;
    transition: grid-template-rows 280ms var(--ease-smooth);
  }
  .strategy-dropdown.expanded {
    grid-template-rows: 1fr;
  }
  .strategy-dropdown.expanded .strategy-fields {
    visibility: visible;
  }
  .strategy-fields > header {
    margin-top: 15px;
  }
  .strategy-fields .switches {
    margin-bottom: 4px;
  }
  .strategy-fields > header .icon-tile {
    display: none;
  }
  .strategy-fields > header h2 {
    font-size: 13px;
    color: var(--muted);
    font-weight: 550;
  }

  .setup,
  .readings {
    grid-template-columns: minmax(0, 1fr);
  }
  .setup .panel {
    gap: 14px;
  }
  .setup header h2,
  .results h2 {
    font-size: 17px;
  }
  .setup header .icon-tile {
    width: 31px;
    height: 31px;
  }
  .switches svg {
    display: block;
  }
  .examples button,
  .levels button {
    min-height: 32px;
  }
  .summary .metric-grid {
    gap: 8px;
  }
  .summary .metric-grid dt svg {
    display: block;
  }
  .summary .metric-grid dd {
    font-size: 20px;
  }
  .analysis .timings {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
@media (max-width: 570px) {
  .setup .panel,
  .action {
    padding: 15px 16px;
  }
  .setup header .hint,
  .switches svg {
    display: none;
  }
  .question {
    padding: 9px;
    gap: 7px;
  }
  .question textarea.ui-input {
    min-height: 67px;
  }
  .examples {
    gap: 4px;
    padding: 0 2px;
  }
  .examples button {
    padding-inline: 9px;
  }
  .run-line {
    flex-direction: column;
    align-items: stretch;
    gap: 11px;
  }
  .explanation strong {
    font-size: 13px;
  }
  .explanation .hint {
    font-size: 12px;
  }
  .explanation {
    gap: 8px;
  }
  .summary .metric-grid div {
    padding: 12px 9px;
    gap: 7px;
  }
  .summary .metric-grid dt {
    font-size: 12px;
  }
  .summary .metric-grid dt svg {
    display: none;
  }
  .summary .metric-grid dd small {
    font-size: 12px;
  }
  .summary .metric-grid dd {
    font-size: 17px;
  }
  .analysis .timings {
    grid-template-columns: 1fr;
  }
  .laboratory .page-head h1 {
    font-size: 21px;
  }
  .laboratory .page-head {
    gap: 5px;
  }
}
@media (max-width: 370px) {
  .setup .panel,
  .action {
    padding: 14px 12px;
  }
  .switches {
    gap: 5px;
  }
  .switches .check {
    font-size: 12px;
    padding-inline: 7px;
  }
  .setup header .link {
    font-size: 12px;
  }
  .chat-mode {
    gap: 5px;
  }
  .examples small {
    display: none;
  }
  .levels button {
    min-width: 53px;
    padding-inline: 9px;
  }
  .summary .metric-grid {
    gap: 5px;
  }
  .summary .metric-grid div {
    padding-inline: 6px;
  }
  .summary .metric-grid dd small {
    display: block;
  }
  .laboratory .page-head .badge {
    font-size: 11px;
  }
}
</style>
