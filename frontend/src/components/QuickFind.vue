<script setup lang="ts">
import { computed, nextTick, onMounted, ref, useId, watch } from 'vue'
import { ArrowUpRight, BookOpen, Contact, LayoutGrid, Search, SlidersHorizontal } from '@lucide/vue'
import { post, useLoad } from '../api'
import { matchesSetting } from '../configuration'
import { current, go, pages, personaOptions, route, type PageKey } from '../workspace'
import DialogFrame from './DialogFrame.vue'

type Result = { page: PageKey; name: string; kind: string; options?: typeof route.value }
const emit = defineEmits<{ close: [] }>()
const term = ref('')
const chosen = ref('')
const queued = ref(false)
const list = ref<HTMLElement>()
const field = ref<HTMLLabelElement>()
const resultId = useId()
onMounted(() => field.value?.querySelector('input')?.focus({ preventScroll: true }))
const config = useLoad((signal) => post('settings', {}, signal))
const results = computed(() => {
  const word = term.value.trim().toLowerCase()
  const rows: Result[] = []
  for (const page of Object.keys(pages) as PageKey[]) {
    if (pages[page].includes(word)) rows.push({ page, name: pages[page], kind: '页面' })
  }
  if ('配置向导 初始化 引导 新手设置 快速设置'.includes(word))
    rows.push({ page: 'settings', name: '配置向导', kind: '设置', options: { setting: 'guide' } })
  if ('维护与备份 恢复 导入 数据库'.includes(word))
    rows.push({ page: 'settings', name: '维护与备份', kind: '页面', options: { setting: 'maintenance' } })
  if (word) {
    for (const p of personaOptions()) {
      if (p.value && [p.label, p.value, '按角色', '人格'].some((k) => k.toLowerCase().includes(word)))
        rows.push({
          page: 'memories',
          name: p.label,
          kind: p.label === p.value ? '按角色查看记忆' : '角色 · ' + p.value,
          options: { filters: { persona_id: p.value } },
        })
    }
  }
  const data = config.value
  if (data)
    for (const group of data.groups) {
      for (const key of group.keys) {
        if (
          !word &&
          !['default_scope', 'batch_messages', 'max_tokens', 'trusted_plugins', 'prompt_extract'].includes(
            key,
          )
        )
          continue
        if (matchesSetting(data, group.title, key, word))
          rows.push({
            page: 'settings',
            name: data.schema[key].description,
            kind: group.title,
            options: { setting: key },
          })
      }
    }
  if (word) {
    const persona = rows.findIndex((r) => r.options?.filters?.persona_id === term.value.trim())
    const exact =
      persona >= 0
        ? persona
        : rows.findIndex((r) => r.options?.setting === word || r.name.toLowerCase() === word)
    if (exact > 0) rows.unshift(...rows.splice(exact, 1))
    const memory: Result = {
      page: 'memories',
      name: term.value.trim(),
      kind: '搜索记忆',
      options: { filters: { q: term.value.trim() } },
    }
    rows.splice(Math.min(5, rows.length), 0, memory)
  }
  return rows
})
function keyOf(row: Result) {
  const { setting, filters } = row.options ?? {}
  if (setting) return 'setting:' + setting
  if (filters?.persona_id) return 'persona:' + filters.persona_id
  if (filters?.q) return 'query:' + filters.q
  return row.page
}
const active = computed(() =>
  chosen.value
    ? Math.max(
        0,
        results.value.findIndex((row) => keyOf(row) === chosen.value),
      )
    : 0,
)
watch(
  term,
  () => {
    chosen.value = ''
    queued.value = false
  },
  { flush: 'sync' },
)
watch(
  results,
  () => {
    if (chosen.value) list.value?.children[active.value]?.scrollIntoView({ block: 'nearest' })
    else list.value?.scrollTo({ top: 0 })
  },
  { flush: 'post' },
)
watch(
  () => config.busy,
  (busy) => {
    if (busy || !queued.value) return
    queued.value = false
    if (!config.error) void open(results.value[active.value])
  },
)
function highlight(row: Result) {
  queued.value = false
  chosen.value = keyOf(row)
}
async function move(delta: number) {
  const n = results.value.length
  if (!n) return
  highlight(results.value[(active.value + delta + n) % n])
  await nextTick()
  list.value?.children[active.value]?.scrollIntoView({ block: 'nearest' })
}
async function open(row?: Result) {
  if (!row) return
  queued.value = false
  emit('close')
  await nextTick()
  if (current.value === row.page) {
    if (row.options) route.value = row.options
    else window.scrollTo({ top: 0 })
  } else await go(row.page, row.options)
}
function navigate(event: KeyboardEvent) {
  if (event.isComposing || event.keyCode === 229) return
  if (event.key === 'Escape') {
    event.preventDefault()
    queued.value = false
    emit('close')
  } else if (event.key === 'Enter') {
    event.preventDefault()
    const row = results.value[active.value]
    // Never turn an unresolved setting name into a memory search based on network timing.
    if (config.busy && !chosen.value && row?.options?.filters?.q) queued.value = true
    else void open(row)
  } else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
    event.preventDefault()
    void move(event.key === 'ArrowDown' ? 1 : -1)
  }
}
</script>

<template>
  <DialogFrame title="快速查找" wide @close="emit('close')">
    <label class="search" ref="field">
      <Search /><UiInput
        type="search"
        role="combobox"
        aria-autocomplete="list"
        :aria-controls="resultId"
        aria-expanded="true"
        :aria-activedescendant="resultId + '-' + active"
        v-model="term"
        aria-label="快速查找"
        placeholder="查找页面、设置、角色，或搜索记忆"
        maxlength="500"
        @keydown="navigate"
      />
    </label>
    <div ref="list" :id="resultId" class="picks" role="listbox" aria-label="查找结果">
      <UiButton
        v-for="(row, i) in results"
        :key="keyOf(row)"
        class="row pick"
        :id="resultId + '-' + i"
        role="option"
        :aria-selected="i === active"
        tabindex="-1"
        :class="{ selected: i === active }"
        @focus="highlight(row)"
        @pointermove="highlight(row)"
        @pointerdown.prevent
        @click="open(row)"
      >
        <LayoutGrid v-if="row.kind === '页面'" /><Contact v-else-if="row.options?.filters?.persona_id" />
        <BookOpen v-else-if="row.options?.filters?.q" /><SlidersHorizontal v-else />
        <span class="grow">{{ row.name }}</span>
        <small>{{ row.kind }}</small>
        <ArrowUpRight />
      </UiButton>
    </div>
    <p class="hint" role="status">
      <template v-if="config.error">设置索引读取失败，可进入设置页重试</template>
      <template v-else-if="queued">正在匹配设置，完成后自动打开。也可以直接点选搜索记忆。</template>
      <template v-else>{{ config.busy ? '正在查找设置…' : '↑ ↓ 选择 · 回车打开 · Esc 关闭' }}</template>
    </p>
  </DialogFrame>
</template>

<style scoped>
.picks {
  height: clamp(78px, 100dvh - 278px, min(44dvh, 368px));
  scrollbar-width: thin;
  scrollbar-gutter: stable;
  overscroll-behavior: contain;
  overflow: auto;
}
.hint {
  min-height: 1.6em;
}
@media (max-width: 520px) {
  .hint {
    min-height: 3.2em;
  }
}
.pick {
  width: 100%;
  padding: 12px;
  gap: 12px;
  text-align: left;
  border-radius: 13px;
}
.pick.selected,
.pick:hover {
  color: var(--brand);
  background: var(--tint);
}
.pick svg {
  color: var(--brand);
}
.pick small {
  color: var(--muted);
  min-width: 0;
  max-width: 55%;
  overflow-wrap: anywhere;
}
.pick span {
  min-width: 0;
  overflow-wrap: anywhere;
}
</style>
