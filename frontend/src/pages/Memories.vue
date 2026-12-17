<script setup lang="ts">
import { computed, ref, shallowRef, watch } from 'vue'
import {
  ArrowDownWideNarrow,
  ArrowUpNarrowWide,
  Check,
  ChevronRight,
  Clock3,
  Download,
  FileUp,
  Filter,
  Info,
  List,
  Plus,
  RotateCcw,
  Search,
  Shield,
  Star,
  Pin,
  Tags,
} from '@lucide/vue'
import { post, useLoad, explain } from '../api'
import { bounds, numberText, percent, stamp } from '../format'
import {
  changed,
  confirmAction,
  createMemory,
  mutation,
  notify,
  overview,
  route,
  showMemory,
} from '../workspace'
import {
  scopes,
  states,
  types,
  visibilityLabels,
  type BatchAction,
  type Memory,
  type MemoryFilter,
} from '../types'
import BatchEdit from '../components/BatchEdit.vue'
import KindIcon from '../components/KindIcon.vue'
import ModelWait from '../components/ModelWait.vue'
import PageNav from '../components/PageNav.vue'
import State from '../components/State.vue'
import Transfer from '../components/Transfer.vue'

const filters = ref<MemoryFilter>({ ...route.value.filters })
const applied = shallowRef<MemoryFilter>({ ...filters.value })
const dates = ref({ start: '', end: '' })
const more = ref(!!route.value.filters)
const timeline = ref(false)
const size = ref(20)
const page = ref(1)
const sort = ref<NonNullable<MemoryFilter['sort']>>('updated_at')
const order = ref<'asc' | 'desc'>('desc')
const selected = ref<number[]>([])
const action = ref<BatchAction | ''>('')
const batch = shallowRef<{ items: Memory[]; action: BatchAction } | null>(null)
const transfer = ref<'import' | 'export' | null>(null)
const query = computed(() => ({
  ...applied.value,
  page: page.value,
  size: size.value,
  sort: timeline.value ? ('event_at' as const) : sort.value,
  order: order.value,
}))
const results = useLoad(() => post('memories', query.value))
const items = computed(() => results.value?.items ?? [])
const chosen = computed(() =>
  selected.value.map((id) => items.value.find((item) => item.id === id)).filter((m): m is Memory => !!m),
)
const chosenAll = computed({
  get: () => !!items.value.length && selected.value.length === items.value.length,
  set: (all: boolean) => (selected.value = all ? items.value.map((item) => item.id) : []),
})
const activeCount = computed(
  () => Object.keys(applied.value).filter((k) => !['q', 'semantic'].includes(k)).length,
)
const filterIds = {
  persona_id: '人格',
  user_id: '用户 ID',
  source_session_id: '来源会话',
  conversation_id: '对话 ID',
  platform_id: '平台',
  adapter_id: '适配器实例',
  bot_id: '机器人 ID',
  group_id: '群聊 ID',
} as const
const suggestions = computed(() => {
  const options: Record<string, string[]> = {}
  for (const k of Object.keys(filterIds) as (keyof typeof filterIds)[]) {
    options[k] = [...new Set((overview.value?.identities ?? []).map((i) => i[k]).filter(Boolean))]
  }
  options.persona_id = overview.value?.personas ?? []
  return options
})
function groupDate(i: number) {
  const date = stamp(items.value[i].event_at, 'date')
  return !i || stamp(items.value[i - 1].event_at, 'date') !== date ? date : ''
}
async function search() {
  try {
    if (filters.value.semantic) {
      if (!filters.value.q?.trim()) return notify('请先输入语义查询内容。', true)
      if (
        !(await confirmAction(
          '运行语义搜索？',
          '搜索和翻页可能调用向量模型并产生费用。单次模型请求默认等待 60 秒，独立于本地检索的时间预算。',
          '继续搜索',
        ))
      )
        return
    }
    const cleaned = Object.fromEntries(
      Object.entries(filters.value).filter(([, v]) => v !== undefined && v !== ''),
    )
    if (cleaned.semantic === false) delete cleaned.semantic
    if (cleaned.semantic) timeline.value = false
    applied.value = { ...cleaned, ...bounds(dates.value.start, dates.value.end) }
    await loadPage(1)
  } catch (e) {
    notify(explain(e), true)
  }
}
async function loadPage(n: number) {
  selected.value = []
  action.value = ''
  page.value = n
  const current = await results.run()
  if (
    current &&
    !applied.value.semantic &&
    results.value &&
    !results.value.items.length &&
    page.value > 1
  ) {
    page.value = Math.max(1, Math.ceil(results.value.total / size.value))
    await results.run()
  }
}
function stopWaiting() {
  filters.value.semantic = false
  applied.value = { ...applied.value, semantic: false }
  notify('已停止等待并切回本地搜索。已发送的模型请求仍可能计费。')
  void loadPage(1)
}
function reset() {
  filters.value = {}
  dates.value = { start: '', end: '' }
  void search()
}
function setView(value: boolean) {
  if (timeline.value === value) return
  timeline.value = value
  void loadPage(1)
}
function reverseOrder() {
  order.value = order.value === 'desc' ? 'asc' : 'desc'
  void loadPage(1)
}
function runBatch() {
  if (!chosen.value.length || !action.value) return
  batch.value = { items: chosen.value, action: action.value }
}
watch(changed, () => {
  // Repeating a semantic query after an edit would silently start a paid call.
  if (applied.value.semantic) {
    filters.value.semantic = false
    applied.value = { ...applied.value, semantic: false }
    notify('记忆已更新，已切回本地搜索。')
  }
  void loadPage(page.value)
})
</script>
<template>
  <div class="page">
    <header class="page-head">
      <div class="row">
        <h1>记忆管理</h1>
        <span class="badge indigo">{{ numberText(results.value?.total ?? overview?.total) }} 条</span>
      </div>
      <div class="row">
        <button class="btn" type="button" :disabled="mutation" @click="transfer = 'import'">
          <FileUp />导入
        </button>
        <button
          class="btn"
          type="button"
          :disabled="mutation || !items.length || (applied.semantic && !chosen.length)"
          @click="transfer = 'export'"
        >
          <Download />导出
        </button>
        <button class="btn primary" type="button" :disabled="mutation" @click="createMemory()">
          <Plus />新建记忆
        </button>
      </div>
    </header>
    <section class="panel main-list">
      <form class="stack" @submit.prevent="search">
        <div class="bar row wrap">
          <label class="search grow"
            ><Search /><input
              type="search"
              v-model.trim="filters.q"
              aria-label="搜索记忆"
              maxlength="500"
              placeholder="输入关键词，搜索记忆正文"
          /></label>
          <label class="check"><input type="checkbox" v-model="filters.semantic" />语义搜索</label>
          <button type="button" class="btn" :aria-expanded="more" @click="more = !more">
            <Filter />筛选{{ activeCount ? ' · ' + activeCount : '' }}
          </button>
          <button type="submit" class="btn primary" :disabled="results.busy">搜索</button>
          <button
            v-if="Object.keys(applied).length || more"
            class="icon-btn ghost"
            type="button"
            title="重置筛选"
            aria-label="重置筛选"
            @click="reset"
          >
            <RotateCcw />
          </button>
        </div>
        <div v-if="more" class="filters">
          <label class="field" v-for="(label, k) in filterIds" :key="k"
            >{{ label }}
            <input
              type="text"
              v-model.trim="filters[k]"
              maxlength="256"
              :list="'f-' + k"
              placeholder="全部"
            />
            <datalist :id="'f-' + k">
              <option v-for="id of suggestions[k]" :key="id" :value="id" />
            </datalist>
          </label>
          <label class="field"
            >类型<select v-model="filters.kind">
              <option :value="undefined">全部类型</option>
              <option v-for="(label, k) in types" :key="k" :value="k">{{ label }}</option>
            </select></label
          >
          <label class="field"
            >状态<select v-model="filters.state">
              <option :value="undefined">全部状态</option>
              <option v-for="(label, k) in states" :key="k" :value="k">{{ label }}</option>
            </select></label
          >
          <label class="field"
            >记忆范围<select v-model="filters.scope">
              <option :value="undefined">全部范围</option>
              <option v-for="(label, k) in scopes" :key="k" :value="k">{{ label }}</option>
            </select></label
          >
          <label class="field"
            >可见性<select v-model="filters.visibility">
              <option :value="undefined">全部</option>
              <option v-for="(label, k) in visibilityLabels" :key="k" :value="k">{{ label }}</option>
            </select></label
          >
          <label class="field"
            >最低重要性<select v-model="filters.min_importance">
              <option :value="undefined">不限</option>
              <option v-for="n in 10" :key="n" :value="n / 10">{{ n * 10 }}%</option>
            </select></label
          >
          <label class="field">起始日期<input type="date" v-model="dates.start" :max="dates.end" /></label>
          <label class="field">结束日期<input type="date" v-model="dates.end" :min="dates.start" /></label>
          <label class="field"
            >固定状态<select v-model="filters.pinned">
              <option :value="undefined">全部</option>
              <option :value="true">已固定</option>
              <option :value="false">未固定</option>
            </select></label
          >
          <button type="submit" class="btn" :disabled="results.busy"><Check />应用筛选</button>
        </div>
        <p v-if="filters.semantic || applied.semantic" class="notice warning">
          <Info />语义搜索和翻页可能产生向量调用费用。导出时请先勾选记录。
        </p>
      </form>
      <div v-if="results.value?.degraded.length" class="notice warning">
        <Info />
        <div>
          <p v-for="w in results.value.degraded" :key="w">{{ w }}</p>
        </div>
      </div>
      <div class="list-controls row between wrap">
        <div class="row">
          <label class="check"
            ><input
              type="checkbox"
              v-model="chosenAll"
              :indeterminate="!!selected.length && !chosenAll"
              :disabled="!items.length"
              aria-label="选择当前页"
            />本页</label
          >
          <div class="segment">
            <button type="button" :aria-pressed="!timeline" @click="setView(false)"><List />列表</button>
            <button
              type="button"
              :aria-pressed="timeline"
              :disabled="applied.semantic"
              title="时间线适用于本地搜索结果"
              @click="setView(true)"
            >
              <Clock3 />时间线
            </button>
          </div>
        </div>
        <div class="row tight sorter">
          <span class="hint" v-if="applied.semantic">按相关性</span>
          <select v-else-if="!timeline" v-model="sort" aria-label="排序依据" @change="loadPage(1)">
            <option value="updated_at">更新时间</option>
            <option value="created_at">创建时间</option>
            <option value="event_at">事件时间</option>
            <option value="importance">重要性</option>
          </select>
          <span v-else class="hint">按事件时间</span>
          <button
            v-if="!applied.semantic"
            class="icon-btn ghost"
            type="button"
            :aria-label="order === 'desc' ? '改为升序' : '改为降序'"
            @click="reverseOrder"
          >
            <ArrowDownWideNarrow v-if="order === 'desc'" /><ArrowUpNarrowWide v-else />
          </button>
          <select
            v-model="size"
            :disabled="applied.semantic && results.busy"
            aria-label="每页条数"
            @change="loadPage(1)"
          >
            <option v-for="n in [10, 20, 50, 100]" :key="n" :value="n">{{ n }} 条 / 页</option>
          </select>
        </div>
      </div>
      <div class="batch row wrap" v-if="chosen.length">
        <strong>已选 {{ chosen.length }} 条</strong>
        <select v-model="action" aria-label="批量操作">
          <option value="" disabled>批量操作</option>
          <option value="pin">固定</option>
          <option value="unpin">解除固定</option>
          <option value="archive">归档</option>
          <option value="restore">恢复</option>
          <option :disabled="chosen.length < 2" value="merge">合并</option>
          <option value="scope">调整范围</option>
          <option value="importance">调整重要性</option>
          <option value="delete">彻底删除</option>
        </select>
        <button
          class="btn primary"
          type="button"
          @click="runBatch"
          :disabled="!action || (action === 'merge' && chosen.length < 2)"
        >
          执行
        </button>
        <button type="button" class="link" @click="selected = []">取消选择</button>
      </div>
      <ModelWait v-if="results.busy && applied.semantic" @stop="stopWaiting" />
      <State
        v-else-if="!results.value"
        :error="results.error"
        :busy="results.busy"
        @retry="applied.semantic ? search() : loadPage(page)"
      />
      <State
        v-else-if="!items.length"
        title="没有匹配的记忆"
        hint="尝试其他关键词、放宽筛选条件，或手动创建一条记忆。"
      >
        <button type="button" class="link" @click="reset">清除筛选</button>
      </State>
      <div v-else :class="{ timeline }" class="entries">
        <div v-if="!timeline" class="columns labels">
          <span>记忆与类型</span><span>所属用户与人格</span><span>状态</span><span>重要性</span
          ><span>{{
            sort === 'created_at' ? '创建时间' : sort === 'event_at' ? '事件时间' : '更新时间'
          }}</span>
        </div>
        <template v-for="(m, i) of items" :key="m.id">
          <h3 class="group-title" v-if="timeline && groupDate(i)"><i class="dot" />{{ groupDate(i) }}</h3>
          <article class="entry row" :class="{ chosen: selected.includes(m.id) }">
            <input type="checkbox" :value="m.id" v-model="selected" :aria-label="'选择记忆 ' + m.id" />
            <button type="button" class="columns grow" @click="showMemory(m.id)">
              <span class="copy row">
                <KindIcon :kind="m.kind" />
                <span class="stack grow">
                  <strong class="clamp">{{ m.text }}</strong>
                  <span class="meta row tight wrap">
                    <span v-if="m.pinned" class="row tight accent"><Pin />固定</span>
                    <span class="row tight"><Tags />{{ types[m.kind] || m.kind }}</span>
                    <span class="row tight"><Shield />{{ scopes[m.scope] }}</span>
                  </span>
                </span>
              </span>
              <span class="owner stack"
                ><span class="ellipsis" :title="m.user_id">{{ m.user_id }}</span>
                <small class="muted ellipsis" :title="m.persona_id + ' · ' + m.platform_id"
                  >{{ m.persona_id }} · {{ m.platform_id }}</small
                ></span
              >
              <span class="badge" :class="m.state"><i class="dot" />{{ states[m.state] }}</span>
              <span class="weight row tight"><Star />{{ percent(m.importance, 0) }}</span>
              <time class="muted">{{
                stamp(
                  timeline || sort === 'event_at'
                    ? m.event_at
                    : sort === 'created_at'
                      ? m.created_at
                      : m.updated_at,
                  'short',
                )
              }}</time>
              <ChevronRight class="soft chevron" />
            </button>
          </article>
        </template>
      </div>
      <PageNav
        v-if="results.value"
        :page="page"
        :total="results.value.total"
        :size="size"
        @change="loadPage"
      />
    </section>
    <Transfer
      v-if="transfer"
      :importing="transfer === 'import'"
      :selected="selected"
      :total="results.value?.total ?? 0"
      :filters="query"
      @close="transfer = null"
    />
    <BatchEdit v-if="batch" :items="batch.items" :action="batch.action" @close="batch = null" />
  </div>
</template>
<style scoped>
.main-list {
  padding-block: calc(var(--pad) - 4px) var(--pad);
}
.bar .search {
  min-width: min(250px, 100%);
}
.bar .check {
  margin-inline: 4px;
}
.filters {
  display: grid;
  gap: 12px;
  grid-template-columns: repeat(auto-fit, minmax(155px, 1fr));
  align-items: end;
  background: var(--subtle);
  border-radius: 14px;
  padding: 16px;
}
.list-controls {
  margin: 17px 0 12px;
  gap: 10px;
  padding-top: 14px;
  border-top: 1px solid var(--line);
}
.list-controls > div:first-child {
  gap: 15px;
}
.list-controls .check {
  color: var(--muted);
}
.sorter select {
  width: auto;
  padding-block: 6px;
  min-height: 34px;
}
.batch {
  background: var(--tint);
  border-radius: 12px;
  color: var(--primary);
  padding: 12px;
  margin-bottom: 12px;
  font-size: 13px;
}
.batch select {
  width: auto;
  color: var(--text);
}
.batch .link {
  margin-left: auto;
}
.entry {
  border-bottom: 1px solid var(--line);
  gap: 14px;
  transition: background var(--ease);
}
.entry:hover {
  background: var(--subtle);
}
.entry.chosen {
  background: var(--tint);
}
.columns {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(95px, 0.38fr) 88px 77px 108px 20px;
  align-items: center;
  justify-items: start;
  gap: clamp(9px, 1vw, 24px);
  text-align: left;
  padding: 16px 0;
  font-size: 13px;
}
.columns > * {
  min-width: 0;
  max-width: 100%;
}
.labels {
  font-size: 12px;
  font-weight: 550;
  letter-spacing: 0.02em;
  padding: 10px 0 10px 31px;
  color: var(--muted);
  background: var(--subtle);
  border-radius: 10px;
}
.copy {
  gap: 13px;
}
.copy strong {
  font-size: 14px;
  font-weight: 520;
  text-align: left;
  line-height: 1.62;
}
.copy .stack {
  gap: 6px;
}
.owner {
  gap: 4px;
}
.meta {
  font-size: 12px;
  color: var(--muted);
  gap: 4px 13px;
}
.meta .lucide,
.weight .lucide {
  width: 13px;
  height: 13px;
}
.meta .row,
.weight {
  gap: 5px;
}
.weight .lucide {
  color: var(--amber);
  fill: var(--amber-bg);
}
time {
  font-size: 12px;
  white-space: nowrap;
}
.timeline {
  padding-left: 17px;
  position: relative;
}
.timeline::before {
  content: '';
  position: absolute;
  left: 3px;
  top: 12px;
  bottom: 0;
  border-left: 1.5px solid var(--border);
}
.group-title {
  margin: 17px 0 3px;
  color: var(--primary);
  font-size: 14px;
}
.group-title .dot {
  position: absolute;
  left: 0;
  transform: translateY(6px);
  box-shadow: 0 0 0 4px var(--tint);
}
.timeline .entry {
  padding-inline: 7px;
}
@media (max-width: 1020px) {
  .columns {
    grid-template-columns: minmax(0, 1fr) minmax(79px, 0.35fr) 73px 63px 95px;
    gap: 8px;
  }
  .chevron {
    display: none;
  }
  .copy .icon-tile {
    display: none;
  }
}
@media (max-width: 800px) {
  .columns {
    grid-template-columns: minmax(0, 1fr) max-content max-content max-content;
    padding: 13px 0;
    gap: 11px;
  }
  .columns.labels {
    display: none;
  }
  .copy {
    grid-column: 1/-1;
  }
  .copy .icon-tile {
    display: inline-grid;
  }
  .owner {
    flex-direction: row;
    align-items: center;
  }
  .owner span,
  .owner small {
    max-width: 50%;
    display: inline-block;
  }
  .entry {
    align-items: flex-start;
  }
  .entry input {
    margin-top: 17px;
  }
  .entries {
    border-top: 1px solid var(--line);
  }
}
@media (max-width: 620px) {
  .list-controls {
    align-items: flex-start;
  }
  .sorter {
    flex: 1;
    justify-content: flex-end;
  }
  .filters {
    padding: 11px;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 10px;
  }
  .bar .search {
    flex-basis: 100%;
  }
  .bar .check {
    margin: 0 auto 0 0;
  }
  .bar {
    gap: 7px;
  }
  .columns {
    grid-template-columns: minmax(0, 1fr) max-content max-content;
    gap: 8px;
  }
  .columns .weight {
    display: none;
  }
  .entry {
    gap: 9px;
  }
  .copy .icon-tile {
    display: none;
  }
  .owner {
    flex-direction: column;
    align-items: flex-start;
    gap: 0;
    font-size: 12px;
  }
  .owner span,
  .owner small {
    max-width: 100%;
    font-size: 11px;
  }
  .meta {
    gap: 4px 7px;
  }
  .sorter select {
    flex: 1;
  }
  .sorter {
    flex-basis: 100%;
  }
}
</style>
