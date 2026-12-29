<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, shallowRef } from 'vue'
import { Archive, Download, RefreshCw, Shield, Trash2 } from '@lucide/vue'
import { download, explain, post } from '../api'
import { confirmAction, notify, personaOptions } from '../workspace'
import type { RoleFact } from '../types'
import Choice from './Choice.vue'
import DialogFrame from './DialogFrame.vue'

const emit = defineEmits<{ close: [] }>()
const props = defineProps<{ initialPersona?: string }>()
const persona = ref(props.initialPersona ?? '')
const caller = ref('')
const sources = ref<string[]>([])
const kind = ref('')
const query = ref('')
const items = shallowRef<RoleFact[]>([])
const personas = computed(() => {
  const options = personaOptions()
  const visible = new Set(options.map((o) => o.value))
  // An unbound slot can have role facts but no regular user memories.
  for (const row of items.value) {
    if (visible.has(row.persona_id)) continue
    visible.add(row.persona_id)
    options.push({
      value: row.persona_id,
      label: row.persona_name,
      hint: '记忆标识 · ' + row.persona_id,
    })
  }
  return options
})
const next = ref<string | null>(null)
const busy = ref(false)
const writing = ref(false)
const exporting = ref(false)
const reads = new AbortController()
onBeforeUnmount(() => reads.abort())
const error = ref('')
const names = { event: '活动', work: '作品', diary: '日记' }
const filters = computed(() => ({
  persona_id: persona.value,
  caller: caller.value,
  kind: kind.value,
  q: query.value,
}))
const applied = shallowRef<typeof filters.value>()
const pending = computed(() => {
  const previous = applied.value
  return (
    !!previous &&
    (previous.persona_id !== persona.value ||
      previous.caller !== caller.value ||
      previous.kind !== kind.value ||
      previous.q !== query.value)
  )
})
const blocked = computed(() => busy.value || pending.value || !applied.value)
const formatters = new Map<string, Intl.DateTimeFormat | null>()
function localTime(at: number, timezone: string) {
  if (!formatters.has(timezone)) {
    try {
      formatters.set(
        timezone,
        new Intl.DateTimeFormat('zh-CN', {
          dateStyle: 'short',
          timeStyle: 'medium',
          timeZone: timezone,
        }),
      )
    } catch {
      // The server's IANA database may include names missing from this browser.
      formatters.set(timezone, null)
    }
  }
  return formatters.get(timezone)?.format(at * 1000) ?? new Date(at * 1000).toISOString()
}
async function readFacts(requested: typeof filters.value, count: number, append = false) {
  const rows = append ? [...items.value] : []
  const seen = new Set(rows.map((row) => row.receipt))
  const cursors = new Set<string>()
  const wanted = rows.length + count
  let after = append ? next.value : null
  if (after) cursors.add(after)
  let plugins: string[] = []
  do {
    const page = await post(
      'role_facts',
      {
        ...requested,
        after: after ?? '',
        limit: Math.min(100, wanted - rows.length),
      },
      reads.signal,
    )
    reads.signal.throwIfAborted()
    for (const row of page.items) {
      if (seen.has(row.receipt)) throw new Error('角色事实数据已变化，请重新搜索后再试')
      seen.add(row.receipt)
      rows.push(row)
    }
    after = page.next_cursor
    if (after && (!page.items.length || cursors.has(after)))
      throw new Error('角色事实数据已变化，请重新搜索后再试')
    if (after) cursors.add(after)
    plugins = page.sources ?? []
  } while (count > 100 && after && rows.length < wanted)
  return { rows, after, plugins }
}
async function load(append = false, refresh = false) {
  if (busy.value || (append && (blocked.value || !next.value))) return
  busy.value = true
  error.value = ''
  const requested = refresh && applied.value ? applied.value : filters.value
  if (!append && !refresh) {
    // Rows and cursor belong to a single successful query, including after a failed role switch.
    applied.value = undefined
    items.value = []
    next.value = null
  }
  try {
    // Keep the loaded window after a write, even when the edited row is past page one.
    const data = await readFacts(requested, refresh ? Math.max(20, items.value.length) : 20, append)
    applied.value = requested
    items.value = data.rows
    next.value = data.after
    sources.value = data.plugins
  } catch (err) {
    if (reads.signal.aborted) return
    if (!append) {
      items.value = []
      applied.value = undefined
      next.value = null
    }
    error.value = explain(err)
  } finally {
    busy.value = false
  }
}
async function change(row: RoleFact, action: 'archive' | 'restore' | 'delete' | 'restrict') {
  if (blocked.value) return
  const labels = { archive: '归档', restore: '恢复', delete: '彻底删除', restrict: '限制为私聊' }
  const message = [
    row.title,
    row.persona_name + ' · ' + row.caller + ' · ' + localTime(row.occurred_at, row.timezone),
    action === 'restrict' ? '仅在私聊中使用，来源插件后续更新也会保留此限制。' : '',
    action === 'delete' ? '删除后无法恢复，同一来源的更新也不会重新写入。' : '',
  ]
    .filter(Boolean)
    .join('\n')
  if (!(await confirmAction(labels[action], message, labels[action], action === 'delete'))) return
  busy.value = true
  writing.value = true
  try {
    const result = await post('role_fact_action', {
      receipt: row.receipt,
      revision: row.revision,
      updated_at: row.updated_at,
      action,
      confirm: true,
    })
    notify(result.message)
  } catch (err) {
    notify(explain(err), true)
  } finally {
    busy.value = false
    writing.value = false
    await load(false, true)
  }
}
async function exportFacts() {
  if (blocked.value || !applied.value) return
  busy.value = true
  exporting.value = true
  try {
    const { rows, after } = await readFacts(applied.value, 10000)
    if (reads.signal.aborted) return
    if (after || rows.length > 10000) throw new Error('筛选结果过多，请缩小导出范围')
    download('yunjian-role-life.json', [JSON.stringify(rows, null, 2)])
  } catch (err) {
    if (!reads.signal.aborted) notify(explain(err), true)
  } finally {
    exporting.value = false
    busy.value = false
  }
}
onMounted(() => load())
</script>
<template>
  <DialogFrame class="catalog" title="角色生活事实" wide :busy="writing" @close="emit('close')">
    <p class="muted">来自已授权插件的角色活动、作品和日记，独立归属到人格</p>
    <form class="stack" :inert="writing || exporting" @submit.prevent="load()">
      <div class="row wrap role-filters">
        <label class="field"
          ><span>人格</span><Choice v-model="persona" aria-label="角色事实人格" :options="personas" free
        /></label>
        <label class="field"
          ><span>类型</span
          ><Choice v-model="kind" aria-label="角色事实类型" :options="{ '': '全部类型', ...names }"
        /></label>
        <label class="field"
          ><span>来源插件</span
          ><Choice
            v-model="caller"
            aria-label="角色事实来源"
            :options="[
              { value: '', label: '全部插件' },
              ...sources.map((source) => ({ value: source, label: source })),
            ]"
            searchable
        /></label>
      </div>
      <div class="row wrap">
        <label class="search grow"
          ><UiInput
            v-model.trim="query"
            type="search"
            placeholder="搜索角色事实"
            aria-label="搜索角色事实"
            maxlength="256" /></label
        ><UiButton type="submit" class="btn primary" :disabled="busy">搜索</UiButton
        ><UiButton class="btn" type="button" :disabled="blocked" @click="exportFacts"
          ><Download />导出</UiButton
        >
      </div>
    </form>
    <p v-if="exporting" role="status" class="muted">正在导出角色生活事实，关闭窗口即可取消。</p>
    <p v-else-if="pending" role="status" class="muted">筛选条件已更改，请点击搜索更新列表。</p>
    <p v-if="error" role="alert" class="muted">{{ error }}</p>
    <p v-else-if="!items.length" class="muted">{{ busy ? '正在读取…' : '暂无角色生活事实' }}</p>
    <article v-for="row in items" :key="row.receipt" class="panel role-fact stack">
      <div class="row wrap between">
        <strong>{{ row.title }}</strong>
        <div class="row wrap">
          <span class="badge indigo">{{ names[row.kind] }}</span><span class="badge">{{
            row.visibility === 'public' ? '私聊与群聊' : '私聊'
          }}</span
          ><span v-if="row.state === 'archived'" class="badge">已归档</span>
        </div>
      </div>
      <p class="fact-copy">{{ row.summary }}</p>
      <div class="muted fact-meta">
        {{ row.persona_name }} · {{ row.caller }} · {{ row.source_world }} · 修订 {{ row.revision }}
      </div>
      <div class="muted fact-meta">
        {{ localTime(row.occurred_at, row.timezone) }} · {{ row.timezone
        }}<template v-if="row.location"> · {{ row.location }}</template
        ><template v-if="row.scope === 'bot'">
          · {{ row.platform_id }} / {{ row.adapter_id }} / {{ row.bot_id }}</template
        >
      </div>
      <div v-if="row.start_at != null || row.end_at != null" class="muted fact-meta">
        <span v-if="row.start_at != null">开始 {{ localTime(row.start_at, row.timezone) }}</span>
        <span v-if="row.end_at != null"> · 完成 {{ localTime(row.end_at, row.timezone) }}</span>
      </div>
      <details class="muted fact-meta">
        <summary>来源标识</summary>
        <div>记忆标识 · {{ row.persona_id }}</div>
        <div>来源 · {{ row.source_id }}</div>
      </details>
      <div class="row wrap">
        <UiButton
          v-if="row.visibility === 'public'"
          type="button"
          class="btn"
          :disabled="blocked"
          @click="change(row, 'restrict')"
        >
          <Shield />限制为私聊
        </UiButton>
        <UiButton
          type="button"
          class="btn"
          :disabled="blocked"
          @click="change(row, row.state === 'active' ? 'archive' : 'restore')"
        >
          <component :is="row.state === 'active' ? Archive : RefreshCw" />{{
            row.state === 'active' ? '归档' : '恢复'
          }}
        </UiButton>
        <UiButton type="button" class="btn danger" :disabled="blocked" @click="change(row, 'delete')">
          <Trash2 />删除
        </UiButton>
      </div>
    </article>
    <UiButton v-if="next" class="btn" type="button" :disabled="blocked" @click="load(true)"
      >加载更多</UiButton
    >
  </DialogFrame>
</template>
<style scoped>
.role-filters .field {
  flex: 1;
  min-width: 135px;
}
.role-fact {
  padding: 16px;
  overflow-wrap: anywhere;
  content-visibility: auto;
  contain-intrinsic-block-size: auto 240px;
}
.fact-copy {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  margin: 0;
}
.fact-meta {
  overflow-wrap: anywhere;
  font-size: 12px;
}
</style>
