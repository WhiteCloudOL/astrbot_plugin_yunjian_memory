<script setup lang="ts">
import Choice from '../components/Choice.vue'
import { choices } from '../choices'
import { computed, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import {
  CircleAlert,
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
import { bounds, compact, duration, identityOf, memoryOwner, numberText, stamp } from '../format'
import {
  speakerLabels,
  emptyIdentity,
  modes,
  types,
  type LabInput,
  type LabResult,
  type Mode,
} from '../types'
import { changed, refreshing, confirmAction, notify, overview, showMemory } from '../workspace'
import IdentityFields from '../components/IdentityFields.vue'
import ModelWait from '../components/ModelWait.vue'

type Trial = { input: LabInput; output: LabResult }
const message = ref('')
const recent = ref('')
const identity = ref(identityOf(overview.value?.identities[0] ?? emptyIdentity))
const mode = ref<Mode>('keyword')
const alternate = ref<Mode>('auto')
const compare = ref(false)
const rerank = ref(false)
const budget = ref(overview.value?.max_tokens ?? 2048)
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
const examples = ['我们上个月聊过的项目进展到哪一步了？', '我现在喜欢喝什么？', '上次答应一起做什么？']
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
    if (id === generation) running.value = false
  }
}
</script>
<template>
  <div class="page">
    <header class="page-head">
      <div>
        <h1>召回实验室</h1>
        <p>复现一轮消息，查看哪些线索被采用、哪些被过滤</p>
      </div>
      <span class="badge green"><ShieldCheck />只读 · 不强化记忆</span>
    </header>
    <div class="grid lab">
      <form class="panel stack controls" @submit.prevent="run">
        <fieldset class="stack" :disabled="running">
          <label class="field"
            >模拟消息<textarea
              v-model="message"
              rows="3"
              maxlength="768"
              required
              placeholder="例如，我上次说想去哪里旅行？"
            />
          </label>
          <IdentityFields v-model="identity" />
          <hr class="divider" />
          <div v-if="overview?.retrieval_mode" class="chat-mode row between wrap">
            <div>
              <b>聊天 · {{ modes[overview.retrieval_mode] }}</b>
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
            <button class="link" type="button" @click="useChatMode">使用聊天策略</button>
          </div>
          <div class="field-grid">
            <label class="field">检索策略<Choice v-model="mode" :options="modes" /></label>
            <label class="field"
              >Token 预算<input type="number" v-model.number="budget" min="0" max="8000" step="1" required
            /></label>
          </div>
          <div class="row between wrap">
            <label class="check"><input type="checkbox" v-model="compare" />对比策略</label>
            <label class="check"
              ><input type="checkbox" v-model="rerank" :disabled="!costly" />启用重排序</label
            >
          </div>
          <label v-if="compare" class="field"
            >对照策略<Choice
              v-model="alternate"
              :options="choices(modes).map((item) => ({ ...item, disabled: item.value === mode }))"
          /></label>
          <details class="fold">
            <summary>时间范围与近期对话</summary>
            <div class="stack">
              <div class="field-grid">
                <label class="field">起始日期<input type="date" v-model="start" :max="end" /></label>
                <label class="field">结束日期<input type="date" v-model="end" :min="start" /></label>
              </div>
              <label class="field"
                >最近消息（每行一条，最多 256 字）<textarea
                  v-model="recent"
                  rows="3"
                  maxlength="2000"
                  placeholder="仅用于补充短句和指代，取最后四条"
                />
              </label>
            </div>
          </details>
        </fieldset>
        <p v-if="costly" class="notice warning">
          <CircleAlert />关键词模式只在本地检索。其他策略可能调用付费模型，每次调用默认等待 60
          秒，独立于本地检索预算。多次调用可能需要更久
        </p>
        <p v-else class="hint">仅使用本地检索。实验不会写入聊天历史或改变正常召回统计</p>
        <p class="notice danger" v-if="error" role="alert">{{ error }}</p>
        <ModelWait v-if="running && costly" @stop="stopWaiting" />
        <button v-else type="submit" class="btn primary" :disabled="running">
          <LoaderCircle class="spin" v-if="running" /><Play v-else />{{
            running ? '正在检索…' : compare ? '运行对比' : '运行实验'
          }}
        </button>
      </form>
      <div class="stack results">
        <div v-if="!trials.length" class="panel stack guide">
          <template v-if="running">
            <LoaderCircle class="spin" />
            <h2 role="status">正在查找相关记忆</h2>
          </template>
          <template v-else>
            <span class="icon-tile"><FlaskConical /></span>
            <h2>用真实问题检验召回</h2>
            <p>选择会话身份，输入一条消息。可以从这些例句开始</p>
            <div class="examples stack tight">
              <button v-for="eg in examples" :key="eg" type="button" @click="message = eg">{{ eg }}</button>
            </div>
          </template>
        </div>
        <template v-if="current && results">
          <section class="panel stack" v-if="trials.length > 1 || running">
            <h2 class="row"><GitCompareArrows class="accent" />策略对比</h2>
            <div class="grid two comparison">
              <button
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
              </button>
              <div v-if="running" class="row muted"><LoaderCircle class="spin" />对照检索中</div>
            </div>
          </section>
          <section class="panel stack summary">
            <div class="row between wrap">
              <h2>{{ results.intent || '未知意图' }}</h2>
              <span v-if="results.group_filter" class="badge">按来源群筛选</span>
              <span class="badge indigo">{{ modes[current.input.mode] }}</span>
            </div>
            <p class="muted">{{ compact(current.input.text, 160) }}</p>
            <small class="hint"
              >{{ memoryOwner(current.input.identity) }} · {{ current.input.identity.bot_id }}</small
            >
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
              <h3>注入预览</h3>
              <pre v-if="results.text" class="inset">{{ results.text }}</pre>
              <p v-else class="inset muted">
                {{ missReasons[results.miss_reason ?? ''] ?? '本次没有注入任何记忆' }}
              </p>
            </div>
            <div class="stack tight" v-if="results.selected.length">
              <h3>最终采用</h3>
              <button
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
              </button>
            </div>
          </section>
          <section class="panel stack">
            <h2 class="row"><KeyRound class="accent" />查询与召回路径</h2>
            <p class="muted">{{ results.query || '未扩展查询' }}</p>
            <div v-if="results.keywords.length" class="row wrap tight">
              <span class="badge indigo" v-for="k in results.keywords" :key="k">{{ compact(k, 30) }}</span>
            </div>
            <p v-if="!Object.keys(results.paths).length" class="hint">没有检索到候选记忆</p>
            <details v-for="(list, label) in results.paths" :key="label" class="fold">
              <summary>
                {{ label }} <small>{{ list.length }} 条</small>
              </summary>
              <div v-for="(item, i) in list" :key="i" class="row hit">
                <span class="muted">{{ i + 1 }}</span><span class="grow">{{ compact(item.text, 140) }}</span
                ><b>{{ numberText(item.score, 4) }}</b>
              </div>
              <p v-if="!list.length" class="hint">没有找到符合条件的记忆</p>
            </details>
          </section>
          <section class="panel stack">
            <h2>融合排序与取舍</h2>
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
                <button type="button" class="link" v-if="c.id > 0" @click="showMemory(c.id)">
                  查看记忆
                </button>
              </div>
            </details>
          </section>
          <section class="panel grid two">
            <div class="stack">
              <h3>阶段耗时</h3>
              <dl class="kv">
                <template v-for="(n, k) in results.stages" :key="k"
                  ><dt>{{ k }}</dt>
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
        </template>
      </div>
    </div>
  </div>
</template>
<style scoped>
.chat-mode {
  padding: 0.8rem 1rem;
  background: var(--subtle);
  border-radius: 12px;
  font-size: 0.875rem;
}
.chat-mode small {
  display: block;
  margin-top: 0.2rem;
  color: var(--muted);
}
.lab {
  grid-template-columns: clamp(355px, 31vw, 465px) minmax(0, 1fr);
  align-items: start;
}
.controls {
  padding: clamp(16px, 1.5vw, 22px);
}
.controls .btn.primary {
  min-height: 43px;
}
.guide {
  padding: clamp(24px, 5.2vw, 80px) var(--pad);
  text-align: center;
  align-items: center;
  color: var(--muted);
  font-size: 13px;
}
.guide .icon-tile {
  width: 60px;
  height: 60px;
  border-radius: 19px;
}
.guide .lucide {
  width: 30px;
  height: 30px;
}
.guide h2 {
  color: var(--text);
  font-size: 19px;
}
.examples {
  margin-top: 14px;
  width: min(395px, 100%);
}
.examples button {
  color: var(--primary);
  padding: 12px 15px;
  background: var(--subtle);
  border-radius: 12px;
}
.examples button:hover {
  background: var(--tint);
}
.summary {
  gap: 12px;
}
.summary .metric-grid {
  padding-block: 15px;
  border-block: 1px solid var(--line);
}
.summary .metric-grid dd {
  font-size: 22px;
}
.comparison {
  gap: 10px;
}
.comparison button {
  border-radius: 13px;
  background: var(--subtle);
  padding: 14px;
  border: 1px solid transparent;
  text-align: left;
}
.comparison button[aria-pressed='true'] {
  border-color: var(--primary);
  color: var(--primary);
  background: var(--tint);
}
.comparison p {
  font-size: 13px;
}
.results pre {
  font-size: 13px;
  max-height: 340px;
  overflow: auto;
}
.selected {
  display: flex;
  flex-direction: column;
  gap: 5px;
  text-align: left;
  padding: 10px;
  background: var(--subtle);
  border-radius: 10px;
}
.selected:hover {
  background: var(--hover);
}
.hit {
  font-size: 13px;
  padding-block: 9px;
  align-items: flex-start;
}
.hit + .hit {
  border-top: 1px solid var(--line);
}
.fold .badge {
  margin-left: 7px;
}
@media (max-width: 900px) {
  .lab {
    grid-template-columns: minmax(0, 1fr);
  }
}
@media (max-width: 480px) {
  .summary .metric-grid {
    grid-template-columns: 1fr 1fr;
  }
}
</style>
