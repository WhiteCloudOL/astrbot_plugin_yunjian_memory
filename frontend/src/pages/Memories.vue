<script setup lang="ts">
import Choice from '../components/Choice.vue'
import RoleFacts from '../components/RoleFacts.vue'
import { choices, suggestions as optionsFrom } from '../choices'
import PersonaRail from '../components/PersonaRail.vue'
import ActionFold from '../ui/ActionFold.vue'
import MemoryCard from '../components/MemoryCard.vue'
import { computed, ref, shallowRef, watch } from 'vue'
import {
  ArrowDownWideNarrow,
  ArrowUpNarrowWide,
  Check,
  ChevronDown,
  Clock3,
  Download,
  FileUp,
  Filter,
  Info,
  List,
  Link2,
  Plus,
  RotateCcw,
  Search,
  Star,
  Trash2,
} from '@lucide/vue'
import { post, useLoad, explain } from '../api'
import { bounds, calendar, inputDate, numberText, stamp } from '../format'
import {
  changed,
  refreshing,
  confirmAction,
  createMemory,
  current,
  mutation,
  notify,
  overview,
  overviewPoll,
  personaName,
  route,
} from '../workspace'
import {
  emptyIdentity,
  scopes,
  states,
  types,
  visibilityLabels,
  type BatchAction,
  type MemoryRow,
  type MemoryFilter,
} from '../types'
import BatchEdit from '../components/BatchEdit.vue'
import DialogFrame from '../components/DialogFrame.vue'
import PurgeForm from '../components/PurgeForm.vue'
import PersonaDialog from '../components/PersonaDialog.vue'
import ModelWait from '../components/ModelWait.vue'
import PageNav from '../components/PageNav.vue'
import State from '../components/State.vue'
import Transfer from '../components/Transfer.vue'

const filters = ref<MemoryFilter>({ ...route.value.filters })
const applied = shallowRef<MemoryFilter>({ ...filters.value })
const dates = ref({ start: '', end: '' })
const invalidDates = ref({ start: false, end: false })
const dateReset = ref(0)
const searchForm = ref<HTMLFormElement>()
const pendingPersona = computed(() => (filters.value.persona_id || '') !== (applied.value.persona_id || ''))
const proposed = computed<MemoryFilter>(() => ({
  ...Object.fromEntries(
    Object.entries(filters.value).filter(
      ([key, value]) => value !== undefined && value !== '' && !(key === 'semantic' && !value),
    ),
  ),
  ...bounds(dates.value.start, dates.value.end),
}))
const pendingFilters = computed(() => {
  if (invalidDates.value.start || invalidDates.value.end) return true
  const next = proposed.value
  const previous = applied.value
  const keys = Object.keys({ ...next, ...previous }) as (keyof MemoryFilter)[]
  // Falling back from a model query sends an explicit false; the form omits it.
  // Preserve false for "unpinned", which is distinct from no pin filter.
  return keys.some((key) =>
    key === 'semantic' ? !!next.semantic !== !!previous.semantic : !Object.is(next[key], previous[key]),
  )
})
function switchPersona() {
  selected.value = []
  action.value = ''
  if (!filters.value.semantic && searchForm.value?.checkValidity()) void search()
}
const more = ref(false)
const timeline = ref(false)
const size = ref(20)
const page = ref(1)
const sort = ref<NonNullable<MemoryFilter['sort']>>('updated_at')
const order = ref<'asc' | 'desc'>('desc')
const selected = ref<number[]>([])
const action = ref<BatchAction | ''>('')
const batch = shallowRef<{ items: MemoryRow[]; action: BatchAction } | null>(null)
const cleanup = ref(false)
const roleFacts = ref(false)
const binding = ref(false)
const transfer = ref<'import' | 'export' | null>(null)
const query = computed(() => ({
  ...applied.value,
  page: page.value,
  size: size.value,
  sort: timeline.value ? ('event_at' as const) : sort.value,
  order: order.value,
}))
const results = useLoad((signal) => post('memories', query.value, signal))
// Pagination uses the applied query. Do not repeat paid work after the user
// has unchecked semantic search or switched to a different pending filter.
const paidPagingBlocked = computed(() => applied.value.semantic && (results.busy || pendingFilters.value))
const shown = shallowRef({ timeline: timeline.value, sort: sort.value })
watch(
  () => results.busy,
  (busy) => {
    if (!busy && results.value) shown.value = { timeline: timeline.value, sort: sort.value }
  },
)
const items = computed(() => results.value?.items ?? [])
const chosen = computed(() =>
  selected.value.map((id) => items.value.find((item) => item.id === id)).filter((m): m is MemoryRow => !!m),
)
const chosenAll = computed({
  get: () => !!items.value.length && selected.value.length === items.value.length,
  set: (all: boolean) => (selected.value = all ? items.value.map((item) => item.id) : []),
})
const appliedCount = computed(() => results.value?.total ?? overview.value?.total)
const filterIds = {
  user_id: '用户 ID',
  source_session_id: '来源会话',
  conversation_id: '对话 ID',
  platform_id: '平台',
  adapter_id: '适配器实例',
  bot_id: '机器人 ID',
  group_id: '群聊 ID',
} as const
const appliedLabels = computed(() => {
  const f = applied.value
  return [
    f.state && states[f.state],
    f.kind && types[f.kind],
    f.scope && scopes[f.scope],
    f.visibility && visibilityLabels[f.visibility],
    f.pinned === undefined ? '' : f.pinned ? '已固定' : '未固定',
    f.min_importance && '重要性 ≥ ' + Math.round(100 * f.min_importance) + '%',
    f.start != null && '从 ' + inputDate(f.start),
    f.end != null && '至 ' + inputDate(f.end - 1),
    ...Object.entries(filterIds).map(([key, label]) => {
      const value = f[key as keyof typeof filterIds]
      return value && label + ' ' + value
    }),
  ].filter(Boolean)
})
const suggestions = computed(() => {
  const options: Record<string, string[]> = {}
  for (const k of Object.keys(filterIds) as (keyof typeof filterIds)[]) {
    options[k] = [...new Set((overview.value?.identities ?? []).map((i) => i[k]).filter(Boolean))]
  }
  return options
})
function groupDate(i: number) {
  const date = stamp(items.value[i].event_at, 'date')
  return !i || stamp(items.value[i - 1].event_at, 'date') !== date ? date : ''
}
async function search(collapse = false) {
  try {
    if (filters.value.semantic) {
      if (!filters.value.q?.trim()) return notify('请先输入语义查询内容', true)
      if (
        !(await confirmAction(
          '运行语义搜索？',
          '搜索和翻页可能调用向量模型并产生费用。单次模型请求默认等待 60 秒，独立于本地检索的时间预算',
          '继续搜索',
        ))
      )
        return
    }
    if (proposed.value.semantic) timeline.value = false
    applied.value = proposed.value
    if (collapse && more.value) {
      const form = searchForm.value
      if (form?.querySelector('.reveal-filters:focus-within'))
        form.querySelector<HTMLButtonElement>('.filter-open')?.focus({ preventScroll: true })
      more.value = false
      if (form && form.getBoundingClientRect().top < 0) form.scrollIntoView({ block: 'start' })
    }
    await loadPage(1)
  } catch (e) {
    notify(explain(e), true)
  }
}
async function loadPage(n: number) {
  selected.value = []
  action.value = ''
  page.value = n
  const current = await results.run(!applied.value.semantic)
  if (
    current &&
    !applied.value.semantic &&
    results.value &&
    !results.value.items.length &&
    page.value > 1
  ) {
    page.value = Math.max(1, Math.ceil(results.value.total / size.value))
    await results.run(true)
  }
}
function stopWaiting() {
  filters.value.semantic = false
  applied.value = { ...applied.value, semantic: false }
  notify('已停止等待并切回本地搜索。已发送的模型请求仍可能计费')
  void loadPage(1)
}
watch(route, (next) => {
  if (current.value !== 'memories' || !next.filters) return
  more.value = false
  reset(next.filters)
})
function reset(next: MemoryFilter = {}) {
  filters.value = { ...next }
  dates.value = { start: '', end: '' }
  // The picker can contain an invalid typed draft while its last committed value is already empty.
  invalidDates.value = { start: false, end: false }
  dateReset.value++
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
  if (pendingPersona.value || results.busy || mutation.value || !chosen.value.length || !action.value)
    return
  batch.value = { items: chosen.value, action: action.value }
}
watch([overview, overviewPoll], ([next, tick], [prev, previousTick]) => {
  // A background write must not reset a selection or repeat a paid search.
  if (
    tick === previousTick ||
    !next ||
    !prev ||
    results.busy ||
    applied.value.semantic ||
    selected.value.length ||
    transfer.value
  )
    return
  if (
    next.total !== prev.total ||
    next.recent[0]?.id !== prev.recent[0]?.id ||
    next.recent[0]?.updated_at !== prev.recent[0]?.updated_at
  )
    void loadPage(page.value)
})
watch([changed, refreshing], () => {
  // Repeating a semantic query after an edit would silently start a paid call.
  if (applied.value.semantic) {
    filters.value.semantic = false
    applied.value = { ...applied.value, semantic: false }
    notify('记忆已更新，已切回本地搜索')
  }
  void loadPage(page.value)
})
</script>
<template>
  <div class="page">
    <header class="page-head memory-head">
      <h1>记忆管理</h1>
      <div class="memory-actions">
        <UiButton class="fact-shortcut" type="button" @click="roleFacts = true"
          ><Star />角色生活事实</UiButton
        >
        <ActionFold label="记忆工具">
          <UiButton class="btn" type="button" :disabled="mutation" @click="binding = true">
            <Link2 />人格绑定
          </UiButton>
          <UiButton class="btn danger" type="button" :disabled="mutation" @click="cleanup = true">
            <Trash2 />清理记忆
          </UiButton>
          <UiButton class="btn" type="button" :disabled="mutation" @click="transfer = 'import'">
            <FileUp />导入
          </UiButton>
          <UiButton
            class="btn"
            type="button"
            :disabled="
              mutation ||
              results.busy ||
              pendingFilters ||
              !items.length ||
              (applied.semantic && !chosen.length)
            "
            @click="transfer = 'export'"
          >
            <Download />导出
          </UiButton>
        </ActionFold>
      </div>
    </header>
    <section class="main-list">
      <form ref="searchForm" class="panel stack find-form" @submit.prevent="search(true)">
        <div class="bar">
          <div class="search grow">
            <Search aria-hidden="true" />
            <UiInput
              type="search"
              v-model.trim="filters.q"
              aria-label="搜索记忆"
              maxlength="500"
              placeholder="按关键词搜索记忆正文"
            />
            <UiButton type="submit" class="submit-query" :disabled="results.busy">搜索</UiButton>
          </div>
          <label class="check semantic"
            ><UiInput type="checkbox" v-model="filters.semantic" />语义搜索</label
          >
          <UiButton
            type="button"
            class="btn filter-open"
            :aria-expanded="more"
            @click="!more || searchForm?.reportValidity() ? (more = !more) : undefined"
          >
            <Filter />筛选{{ appliedLabels.length ? ' · ' + appliedLabels.length : '' }}
          </UiButton>
          <UiButton
            :disabled="!Object.keys(applied).length && !more && !pendingFilters"
            class="icon-btn ghost reset"
            type="button"
            title="重置筛选"
            aria-label="重置筛选"
            @click="reset()"
            ><RotateCcw
          /></UiButton>
          <UiButton
            class="btn primary"
            type="button"
            :disabled="mutation"
            @click="
              createMemory(
                filters.persona_id ? { ...emptyIdentity, persona_id: filters.persona_id } : undefined,
              )
            "
            ><Plus />新建记忆</UiButton
          >
        </div>
        <Transition name="filters"
          ><div v-if="more" class="reveal-filters" :inert="!more">
            <div class="reveal-inner">
              <div class="filters">
                <h3>查找范围</h3>
                <label class="field" v-for="(label, k) in filterIds" :key="k"
                  >{{ label }}
                  <Choice free v-model="filters[k]" :options="optionsFrom(suggestions[k])" />
                </label>
                <h3>内容与状态</h3>
                <label class="field"
                  >类型<Choice v-model="filters.kind" :options="choices(types, '全部类型')"
                /></label>
                <label class="field"
                  >状态<Choice v-model="filters.state" :options="choices(states, '全部状态')"
                /></label>
                <label class="field"
                  >适用范围<Choice v-model="filters.scope" :options="choices(scopes, '全部范围')"
                /></label>
                <label class="field"
                  >可见性<Choice v-model="filters.visibility" :options="choices(visibilityLabels, '全部')"
                /></label>
                <label class="field"
                  >最低重要性<Choice
                    v-model="filters.min_importance"
                    :options="[
                      { value: undefined, label: '不限' },
                      ...Array.from({ length: 10 }, (_, i) => ({
                        value: (i + 1) / 10,
                        label: (i + 1) * 10 + '%',
                      })),
                    ]"
                /></label>
                <label class="field"
                  >起始日期<UiDate
                    :key="dateReset"
                    type="date"
                    v-model="dates.start"
                    :min="calendar.firstDay"
                    :max="dates.end || calendar.lastDay"
                    @invalid="invalidDates.start = $event"
                /></label>
                <label class="field"
                  >结束日期<UiDate
                    :key="dateReset"
                    type="date"
                    v-model="dates.end"
                    :min="dates.start || calendar.firstDay"
                    :max="calendar.lastDay"
                    @invalid="invalidDates.end = $event"
                /></label>
                <label class="field"
                  >固定状态<Choice
                    v-model="filters.pinned"
                    :options="[
                      { value: undefined, label: '全部' },
                      { value: true, label: '已固定' },
                      { value: false, label: '未固定' },
                    ]"
                /></label>
                <UiButton type="submit" class="btn apply-filters" :disabled="results.busy"
                  ><Check />应用筛选</UiButton
                >
              </div>
            </div>
          </div></Transition
        >
        <UiButton
          v-if="!more && appliedLabels.length"
          type="button"
          class="active-summary"
          :title="appliedLabels.join(' · ')"
          @click="more = true"
        >
          <Check /><span class="ellipsis">已应用 · {{ appliedLabels.join(' · ') }}</span
          ><ChevronDown />
        </UiButton>
        <p v-if="pendingFilters" class="filter-hint row" role="status">
          <Info />
          <span v-if="pendingPersona"
            >角色筛选尚未应用。当前列表为{{
              applied.persona_id ? '「' + personaName(applied.persona_id) + '」' : '全部角色'
            }}的记忆，点击搜索更新。</span
          >
          <span v-else-if="invalidDates.start || invalidDates.end"
            >请修正日期或重置筛选，再搜索或导出。</span
          >
          <span v-else>搜索条件有改动，点击搜索更新列表后即可导出。</span>
        </p>
        <p v-if="filters.semantic || applied.semantic" class="notice warning">
          <Info />语义搜索和翻页可能产生向量调用费用。导出时请先勾选记录
        </p>
      </form>
      <div v-if="results.value?.degraded.length" class="notice warning">
        <Info />
        <div>
          <p v-for="w in results.value.degraded" :key="w">{{ w }}</p>
        </div>
      </div>

      <div class="list-controls">
        <PersonaRail v-model="filters.persona_id" :disabled="results.busy" @change="switchPersona" />
        <span class="total"
          >共 <b>{{ numberText(appliedCount) }}</b> 条记忆</span
        >
        <div class="row tight sorter">
          <span class="hint" v-if="applied.semantic">按相关性</span>
          <Choice
            v-else-if="!timeline"
            v-model="sort"
            aria-label="排序依据"
            @change="loadPage(1)"
            :options="{
              updated_at: '更新时间',
              created_at: '创建时间',
              event_at: '事件时间',
              importance: '重要性',
            }"
          />
          <span v-else class="hint">按事件时间</span>
          <UiButton
            v-if="!applied.semantic"
            class="icon-btn ghost"
            type="button"
            :aria-label="order === 'desc' ? '改为升序' : '改为降序'"
            @click="reverseOrder"
          >
            <ArrowDownWideNarrow v-if="order === 'desc'" /><ArrowUpNarrowWide v-else />
          </UiButton>
          <Choice
            v-model="size"
            :disabled="paidPagingBlocked"
            aria-label="每页条数"
            @change="loadPage(1)"
            :options="[10, 20, 50, 100].map((n) => ({ value: n, label: n + ' 条/页' }))"
          />
        </div>
        <div v-rail class="segment">
          <UiButton type="button" :aria-pressed="!timeline" @click="setView(false)"><List />列表</UiButton>
          <UiButton
            type="button"
            :aria-pressed="timeline"
            :disabled="applied.semantic"
            title="时间线适用于本地搜索结果"
            @click="setView(true)"
          >
            <Clock3 />时间线
          </UiButton>
        </div>
      </div>
      <div v-if="items.length" class="collection-row">
        <label class="check"
          ><UiInput
            type="checkbox"
            v-model="chosenAll"
            :indeterminate="!!selected.length && !chosenAll"
            :disabled="!items.length || results.busy || pendingPersona || mutation"
            aria-label="选择当前页"
          />本页</label
        >

        <small class="muted" v-if="!chosen.length">勾选后可以批量管理</small>
      </div>
      <div class="batch row wrap" v-if="chosen.length">
        <strong>已选 {{ chosen.length }} 条</strong>
        <Choice
          v-model="action"
          aria-label="批量操作"
          placeholder="批量操作"
          :options="
            choices({
              pin: '固定',
              unpin: '解除固定',
              archive: '归档',
              restore: '恢复',
              merge: '合并',
              scope: '调整范围',
              importance: '调整重要性',
              delete: '彻底删除',
            }).map((o) => ({ ...o, disabled: o.value === 'merge' && chosen.length < 2 }))
          "
        />
        <UiButton
          class="btn primary"
          type="button"
          @click="runBatch"
          :disabled="
            mutation ||
            pendingPersona ||
            results.busy ||
            !action ||
            (action === 'merge' && chosen.length < 2)
          "
        >
          执行
        </UiButton>
        <UiButton type="button" class="link" @click="selected = []">取消选择</UiButton>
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
        hint="尝试其他关键词、放宽筛选条件，或手动创建一条记忆"
      >
        <UiButton type="button" class="link" @click="reset()">清除筛选</UiButton>
      </State>
      <div
        v-else
        :class="{ timeline: shown.timeline }"
        class="entries"
        :aria-busy="results.busy"
        :inert="results.busy || pendingPersona || mutation"
      >
        <template v-for="(m, i) of items" :key="m.id">
          <h3 class="group-title" v-if="shown.timeline && groupDate(i)">
            <i class="dot" />{{ groupDate(i) }}
          </h3>
          <MemoryCard v-model="selected" :memory="m" :sort="shown.sort" :timeline="shown.timeline" />
        </template>
      </div>
      <PageNav
        v-if="results.value"
        :page="page"
        :total="results.value.total"
        :size="size"
        :busy="paidPagingBlocked"
        @change="loadPage"
      />
    </section>
    <PersonaDialog v-if="binding" @close="binding = false" />
    <RoleFacts v-if="roleFacts" :initial-persona="filters.persona_id" @close="roleFacts = false" />
    <DialogFrame v-if="cleanup" wide title="清理记忆" :busy="mutation" @close="cleanup = false">
      <PurgeForm @done="cleanup = false" />
    </DialogFrame>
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
.memory-actions {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
}
.fact-shortcut,
.memory-actions :deep(.action-options .ui-button) {
  min-height: 35px;
  gap: 6px;
  font-size: 13px;
  border-radius: 999px;
  background: none;
  box-shadow: none;
  padding: 6px 11px;
  border: 1px solid transparent;
  color: var(--muted);
  white-space: nowrap;
}
.memory-actions .fact-shortcut {
  color: var(--brand);
  background: var(--surface);
  border-color: var(--line);
}
.memory-actions :deep(.action-options .ui-button:hover),
.memory-actions .fact-shortcut:hover {
  background: var(--tint);
  color: var(--brand);
}
.memory-actions :deep(.action-options .danger) {
  color: var(--red);
}
.memory-actions :deep(.lucide) {
  width: 16px;
  height: 16px;
}
.main-list {
  min-width: 0;
}
.find-form {
  padding: 19px 21px;
  gap: 0;
}
.active-summary,
.filter-hint {
  font-size: 13px;
  gap: 7px;
  min-width: 0;
  max-width: 100%;
  margin-top: 11px;
}
.active-summary {
  align-self: flex-start;
  display: inline-flex;
  align-items: center;
  border-radius: 999px;
  color: var(--brand);
  background: var(--tint);
  padding: 6px 11px;
}
.active-summary .ellipsis {
  min-width: 0;
}
.filter-hint {
  color: var(--muted);
  overflow-wrap: anywhere;
}
.filter-hint .lucide,
.active-summary .lucide {
  width: 15px;
  height: 15px;
  flex: none;
}
.bar {
  display: flex;
  min-width: 0;
  align-items: center;
  gap: 13px;
}
.bar .search {
  display: flex;
  position: relative;
  min-width: 0;
  align-items: center;
  flex: auto;
}
.bar .search input[type='search'] {
  width: 100%;
  padding-right: 70px;
  min-height: 46px;
  background: var(--subtle);
  border: 1px solid var(--line);
  border-radius: 999px;
}
.bar .search input:focus {
  background: var(--surface);
  border-color: var(--berry);
}
.submit-query {
  position: absolute;
  right: 6px;
  height: 33px;
  min-width: 56px;
  color: var(--brand);
  border-radius: 999px;
  font-size: 13px;
  font-weight: 640;
}
.submit-query:hover {
  background: var(--tint);
}
.semantic {
  font-size: 13px;
  white-space: nowrap;
}
.bar .btn {
  border-radius: 999px;
  gap: 7px;
  padding: 9px 20px;
  min-height: 44px;
  font-size: 14px;
  white-space: nowrap;
}
.bar .reset {
  min-width: 33px;
  border-radius: 50%;
}
.bar .filter-open[aria-expanded='true'] {
  border-color: var(--berry);
  background: var(--tint);
  color: var(--primary);
}
.reveal-filters {
  display: grid;
  grid-template-rows: 1fr;
  transition:
    grid-template-rows 0.35s var(--ease-smooth),
    opacity 0.25s;
}
.filters-enter-from,
.filters-leave-to {
  grid-template-rows: 0fr;
  opacity: 0;
  pointer-events: none;
}
.reveal-inner {
  min-height: 0;
  overflow: hidden;
}
.filters {
  padding: 17px 19px 20px;
  background: var(--subtle);
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px 16px;
  margin-top: 16px;
  align-items: end;
  border-radius: 16px;
}
.filters h3 {
  grid-column: 1/-1;
  color: var(--muted);
  font-size: 13px;
  font-weight: 600;
}
.filters h3:not(:first-child) {
  margin-top: 7px;
}
.filters .apply-filters {
  color: var(--brand);
}
.find-form .notice,
.main-list > .notice {
  margin-top: 14px;
}
.list-controls,
.collection-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 11px;
}
.list-controls {
  margin-top: 20px;
  margin-bottom: 9px;
}
.total {
  color: var(--muted);
  font-size: 13px;
  flex: none;
}
.total b {
  color: var(--brand);
}
.sorter {
  margin-left: auto;
  gap: 4px;
}
.sorter :deep(.choice) {
  width: 113px;
  min-width: 0;
  flex: none;
  border-radius: 999px;
  min-height: 37px;
  padding: 5px 13px;
  font-size: 13px;
  border-color: var(--line);
}
.sorter .icon-btn {
  width: 30px;
  min-height: 34px;
}
.list-controls .segment {
  background: var(--subtle);
  border: 1px solid var(--line);
  padding: 4px;
}
.list-controls .segment button {
  height: 33px;
  font-size: 13px;
}
.collection-row {
  gap: 13px;
  font-size: 12px;
  padding: 0 20px;
  min-height: 34px;
  color: var(--muted);
  margin: 4px 0 7px;
}
.collection-row .check {
  font-size: 13px;
  color: var(--muted);
}
.collection-row small {
  font-size: 12px;
}
.batch {
  background: var(--tint);
  border-radius: 12px;
  color: var(--primary);
  padding: 12px;
  margin-bottom: 12px;
  font-size: 13px;
}
.batch :deep(.choice) {
  width: auto;
  color: var(--text);
}
.batch .link {
  margin-left: auto;
}

.main-list .batch {
  position: sticky;
  top: calc(var(--top) + 8px);
  z-index: 5;
  box-shadow: var(--ui-pop);
  border-radius: 18px;
  border: 1px solid var(--line);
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

@media (max-width: 1140px) {
  .list-controls {
    gap: 9px;
  }
  .bar {
    gap: 10px;
  }
  .sorter :deep(.choice) {
    width: 103px;
    padding-inline: 9px;
  }
  .list-controls .segment button {
    padding-inline: 11px;
  }
  .bar .btn {
    padding: 8px 13px;
  }
}
@media (max-width: 960px) {
  .bar .btn {
    font-size: 13px;
    gap: 6px;
    padding-inline: 13px;
  }
  .list-controls .persona-select {
    flex: 1 1 74%;
  }
  .total {
    margin-left: auto;
  }
  .sorter {
    margin-left: 0;
  }
  .list-controls .segment {
    margin-left: auto;
  }
  .filters {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
  .memory-actions {
    gap: 4px;
  }
  .memory-actions :deep(.action-options .ui-button) {
    padding-inline: 6px;
  }
}
@media (max-width: 760px) {
  .memory-head {
    flex-wrap: nowrap;
    align-items: center;
    gap: 8px;
  }
  .memory-head h1 {
    font-size: 22px;
  }
  .fact-shortcut {
    padding-inline: 10px;
    font-size: 12px;
  }
  .main-list .find-form {
    padding: 14px;
    gap: 0;
  }
  .memory-actions :deep(.action-options .ui-button) {
    border-radius: 12px;
    min-height: 40px;
    padding: 8px 13px;
    font-size: 14px;
  }
  .bar {
    display: grid;
    grid-template-columns: auto minmax(0, 1fr) auto auto;
    gap: 9px;
  }
  .bar .search {
    grid-column: 1/-1;
  }
  .bar .semantic {
    font-size: 12px;
    gap: 5px;
  }
  .bar .btn {
    padding-inline: 10px;
    min-height: 40px;
  }
  .bar .primary {
    grid-column: 4;
  }
  .bar .filter-open {
    grid-column: 2;
  }
  .bar .reset {
    grid-column: 3;
  }
  .bar .search input[type='search'] {
    font-size: 13px;
  }
  .filters {
    grid-template-columns: repeat(2, minmax(0, 1fr));
    padding: 12px;
    gap: 12px 8px;
  }
  .list-controls {
    margin-top: 14px;
    margin-bottom: 5px;
    gap: 9px;
  }
  .collection-row {
    padding-inline: 10px;
  }
  .list-controls .persona-select {
    flex-basis: 100%;
  }
  .list-controls .total {
    margin-left: 0;
    order: 3;
  }
  .collection-row {
    justify-content: flex-end;
    min-height: 32px;
    margin: -37px 0 6px auto;
    width: max-content;
  }
  .collection-row small {
    display: none;
  }
  .sorter {
    flex: 1;
    min-width: 0;
  }
  .list-controls .segment button {
    font-size: 12px;
    min-height: 30px;
    height: 30px;
    padding-inline: 10px;
  }
  .list-controls .segment .lucide {
    display: none;
  }
  .sorter :deep(.choice) {
    width: auto;
    min-width: 0;
    gap: 4px;
    font-size: 12px;
    flex: 0 1 98px;
  }
  .sorter :deep(.choice .choice-arrow) {
    width: 13px;
  }
  .list-controls .total {
    flex: 1 0 100%;
    display: block;
    line-height: 32px;
  }
  .batch {
    gap: 8px;
  }
}
@media (max-width: 465px) {
  .bar {
    gap: 7px;
  }
  .bar .btn {
    gap: 4px;
    font-size: 12px;
    padding-inline: 8px;
  }
  .bar .btn svg {
    width: 14px;
  }
  .sorter :deep(.choice) {
    padding-inline: 8px;
  }
  .list-controls .segment {
    gap: 0;
  }
  .list-controls .segment button {
    padding-inline: 8px;
  }
}
@media (max-width: 381px) {
  .memory-head h1::after,
  .memory-actions .fact-shortcut svg,
  .filter-open svg {
    display: none;
  }
  .sorter :deep(.choice .choice-arrow) {
    display: none;
  }
  .bar .reset {
    min-width: 28px;
    width: 28px;
  }
  .bar .primary .lucide {
    display: none;
  }
  .bar .btn {
    padding-inline: 6px;
  }
  .list-controls .segment button {
    padding-inline: 5px;
  }
  .sorter {
    gap: 0;
  }
  .filters {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
