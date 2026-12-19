<script setup lang="ts">
import { personaName } from '../workspace'
import { computed, onBeforeUnmount, ref, shallowRef } from 'vue'
import { explain, post } from '../api'
import type { Option } from '../choices'
import { qqName } from '../qq'
import { identityFields, type PurgeKey, type PurgeOption } from '../types'
import Choice from './Choice.vue'
const props = defineProps<{
  field: PurgeKey
  filters: Partial<Record<PurgeKey, string>>
  disabled: boolean
}>()
const value = defineModel<string>({ required: true })
const busy = ref(false)
const error = ref('')
const more = ref(false)
const items = shallowRef<PurgeOption[]>([])
const recent = shallowRef<PurgeOption[]>([])
const picked = shallowRef<PurgeOption>()
const keyword = ref('')
let sequence = 0
let timer: ReturnType<typeof setTimeout> | undefined
let controller: AbortController | undefined
function option(row: PurgeOption): Option {
  const identity = row.identity
  const group = props.field === 'source_session_id' && !!identity?.group_id
  const name =
    props.field === 'persona_id' ? personaName(row.value) : identity ? qqName(identity, group) : ''
  const room =
    props.field === 'source_session_id'
      ? row.value.includes(':GroupMessage:')
        ? '群聊 · '
        : row.value.includes(':FriendMessage:')
          ? '私聊 · '
          : ''
      : ''
  return {
    value: row.value,
    label: room + (name && name !== row.value ? name + ' · ' : '') + row.value,
    identity,
    group,
  }
}
const options = computed(() => {
  const values = new Map<string, Option>()
  if (!keyword.value) values.set('', { value: '', label: '不限' })
  if (picked.value && !keyword.value && value.value === picked.value.value)
    values.set(value.value, option(picked.value))
  for (const row of [...recent.value, ...items.value]) {
    const entry = option(row)
    if (entry.label.toLocaleLowerCase().includes(keyword.value.toLocaleLowerCase()))
      values.set(row.value, entry)
  }
  return [...values.values()]
})
function load(q = '', append = false, defer = false) {
  clearTimeout(timer)
  controller?.abort()
  controller = new AbortController()
  const signal = controller.signal
  const current = ++sequence
  if (!append) items.value = []
  if (!defer && !append) recent.value = []
  keyword.value = q
  more.value = false
  busy.value = true
  error.value = ''
  const filters = Object.fromEntries(
    Object.entries(props.filters).filter(([key, v]) => key !== props.field && v),
  )
  timer = setTimeout(
    async () => {
      try {
        const result = await post(
          'purge_options',
          {
            field: props.field,
            filters,
            q,
            after: append ? items.value.at(-1)?.value || '' : '',
          },
          signal,
        )
        if (current !== sequence) return
        items.value = [...items.value, ...result.items]
        if (!q) recent.value = items.value
        more.value = result.more
      } catch (e) {
        if (current === sequence) error.value = explain(e)
      } finally {
        if (current === sequence) busy.value = false
      }
    },
    defer ? 220 : 0,
  )
}
function change(v: string) {
  picked.value = items.value.find((row) => row.value === v) ?? recent.value.find((row) => row.value === v)
  value.value = v
  keyword.value = ''
}
function close() {
  sequence++
  controller?.abort()
  busy.value = false
  clearTimeout(timer)
}
onBeforeUnmount(close)
</script>
<template>
  <label class="field"
    >{{ identityFields[field] }}
    <Choice
      :aria-label="identityFields[field]"
      :model-value="value"
      @change="change"
      :options="options"
      placeholder="不限"
      :disabled="disabled"
      :remote="true"
      :searchable="field === 'user_id' || field === 'source_session_id'"
      :busy="busy"
      :more="more"
      :error="error"
      @open="load()"
      @close="close"
      @search="load($event, false, true)"
      @more="load(keyword, true)"
    />
  </label>
</template>
