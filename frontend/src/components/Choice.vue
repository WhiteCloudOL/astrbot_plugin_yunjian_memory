<script setup lang="ts" generic="T">
import { computed, nextTick, onBeforeUnmount, ref, useId, watch } from 'vue'
import { Check, ChevronDown, Search, LoaderCircle } from '@lucide/vue'
import { choices, type Option } from '../choices'
import { isQQ, qqName } from '../qq'
import QQBadge from './QQBadge.vue'

defineOptions({ inheritAttrs: false })
const props = defineProps<{
  modelValue?: T
  options: readonly Option[] | Record<string, string>
  searchable?: boolean
  free?: boolean
  placeholder?: string
  disabled?: boolean
  busy?: boolean
  more?: boolean
  error?: string
  remote?: boolean
}>()
const emit = defineEmits<{
  'update:modelValue': [value: T]
  change: [value: T]
  open: []
  close: []
  search: [keyword: string]
  more: []
}>()
const id = useId()
const trigger = ref<HTMLButtonElement>()
const menu = ref<HTMLElement>()
const list = ref<HTMLElement>()
const search = ref<HTMLInputElement>()
const target = ref<HTMLElement>()
const open = ref(false)
const query = ref('')
const cursor = ref(-1)
const stepSize = 48
const visibleCount = ref(stepSize)
const items = computed<readonly Option[]>(() =>
  Array.isArray(props.options) ? props.options : choices(props.options as Record<string, string>),
)
const canSearch = computed(
  () =>
    props.searchable ||
    props.free ||
    items.value.length > 10 ||
    (props.remote && (props.more || !!query.value)),
)
const selected = computed(() => items.value.find((o) => Object.is(o.value, props.modelValue)))
const display = computed(
  () =>
    selected.value?.label ??
    (props.modelValue == null || props.modelValue === ''
      ? props.placeholder || '请选择'
      : String(props.modelValue)),
)
const results = computed(() => {
  const q = query.value.trim().toLocaleLowerCase()
  if (!q) return items.value
  let rows = props.remote
    ? [...items.value]
    : items.value.filter((o) =>
        [o.label, o.hint, o.value, o.identity && qqName(o.identity, !!o.group)].some(
          (s) => s != null && String(s).toLocaleLowerCase().includes(q),
        ),
      )
  if (props.free && !rows.some((o) => o.value === query.value.trim() || o.label === query.value.trim()))
    rows = [{ value: query.value.trim(), label: '使用「' + query.value.trim() + '」' }, ...rows]
  return rows
})
const active = computed(() => (cursor.value >= 0 ? id + '-' + cursor.value : undefined))
const visible = computed(() => results.value.slice(0, visibleCount.value))
function scrollOptions() {
  const el = list.value
  if (!el || el.scrollTop + el.clientHeight < el.scrollHeight - 60) return
  if (visibleCount.value < results.value.length) visibleCount.value += stepSize
  else if (props.more && !props.busy) emit('more')
}
let controller: AbortController | undefined
function position(event?: Event) {
  if (!menu.value || !trigger.value || (event?.target instanceof Node && menu.value.contains(event.target)))
    return
  const box = trigger.value.getBoundingClientRect()
  if (!box.width || !box.height) return close(false)
  const viewport = window.visualViewport
  const top = viewport?.offsetTop ?? 0
  const height = viewport?.height ?? window.innerHeight
  const width = viewport?.width ?? window.innerWidth
  const below = height + top - box.bottom - 14
  const above = box.top - top - 14
  const up =
    below < Math.min((results.value.length + 1) * 40 + (canSearch.value ? 52 : 0), 300) && above > below
  const w = Math.min(width - 20, Math.max(box.width, canSearch.value ? 300 : 170))
  const max = Math.max(96, Math.min(360, up ? above : below))
  Object.assign(menu.value.style, {
    width: w + 'px',
    left: Math.max(10, Math.min(box.left, width - w - 10)) + 'px',
    maxHeight: max + 'px',
    top: up ? 'auto' : box.bottom + 6 + 'px',
    bottom: up ? window.innerHeight - box.top + 6 + 'px' : 'auto',
  })
}
function close(refocus = true) {
  if (!open.value) return
  open.value = false
  emit('close')
  controller?.abort()
  if (refocus) trigger.value?.focus({ preventScroll: true })
}
onBeforeUnmount(() => close(false))
watch(
  () => props.disabled,
  (value) => {
    if (value) close(false)
  },
)
function highlight(n: number) {
  if (n >= visibleCount.value) visibleCount.value = n + stepSize
  cursor.value = n
  void nextTick(() => {
    const el = list.value?.children[n] as HTMLElement | undefined
    if (!el || !list.value) return
    if (el.offsetTop < list.value.scrollTop) list.value.scrollTop = el.offsetTop
    else if (el.offsetTop + el.offsetHeight > list.value.scrollTop + list.value.clientHeight)
      list.value.scrollTop = el.offsetTop + el.offsetHeight - list.value.clientHeight
  })
}
function first() {
  const index = results.value.findIndex((o) => !o.disabled && o === selected.value)
  highlight(index >= 0 ? index : results.value.findIndex((o) => !o.disabled))
}
watch(results, (_, old) => {
  if (!open.value) return
  const keep = old?.[cursor.value]
  const index =
    keep && !keep.disabled ? results.value.findIndex((o) => o.value === keep.value && !o.disabled) : -1
  if (index >= 0 && index < visibleCount.value) cursor.value = index
  else if (index >= 0) highlight(index)
  else first()
  void nextTick(position)
})
async function expand() {
  if (props.disabled || !trigger.value || open.value) return
  target.value = trigger.value.closest('dialog') ?? document.body
  query.value = ''
  visibleCount.value = stepSize
  open.value = true
  emit('open')
  await nextTick()
  if (!open.value || !menu.value) return
  position()
  first()
  ;(search.value ?? trigger.value)?.focus({ preventScroll: true })
  controller = new AbortController()
  const options = { signal: controller.signal, capture: true }
  const outside = (e: Event) => {
    if (e.target instanceof Node && !trigger.value?.contains(e.target) && !menu.value?.contains(e.target))
      close(false)
  }
  document.addEventListener('pointerdown', outside, options)
  document.addEventListener('focusin', outside, options)
  window.addEventListener('resize', position, options)
  window.addEventListener('scroll', position, options)
  window.visualViewport?.addEventListener('resize', position, options)
}
function select(option?: Option) {
  if (!option || option.disabled || props.disabled || props.busy) return
  emit('update:modelValue', option.value as T)
  emit('change', option.value as T)
  close()
}
function move(step: number) {
  const n = results.value.length
  for (let k = 1; k <= n; k++) {
    const i = (cursor.value + step * k + n * 2) % n
    if (!results.value[i].disabled) {
      highlight(i)
      return
    }
  }
}
function keyboard(e: KeyboardEvent) {
  if (e.isComposing) return
  if (!open.value) {
    if (['ArrowDown', 'ArrowUp', 'Enter', ' '].includes(e.key)) {
      e.preventDefault()
      void expand()
    }
    return
  }
  if (e.key === 'Tab') {
    close()
    return
  }
  if (e.key === 'Escape') close()
  else if (e.key === 'ArrowDown') move(1)
  else if (e.key === 'ArrowUp') move(-1)
  else if (e.key === 'Enter' || (e.key === ' ' && !search.value)) select(results.value[cursor.value])
  else if (!search.value && e.key === 'Home') highlight(results.value.findIndex((o) => !o.disabled))
  else if (!search.value && e.key === 'End') {
    cursor.value = 0
    move(-1)
  } else return
  e.stopPropagation()
  e.preventDefault()
}
function onInput(e: Event) {
  query.value = (e.target as HTMLInputElement).value
  visibleCount.value = stepSize
  if (list.value) list.value.scrollTop = 0
  cursor.value = -1
  emit('search', query.value.trim())
}
</script>
<template>
  <button
    type="button"
    ref="trigger"
    role="combobox"
    class="choice"
    v-bind="$attrs"
    :data-value="String(modelValue ?? '')"
    :disabled="disabled"
    :title="display"
    :aria-expanded="open"
    :aria-controls="open ? id : undefined"
    aria-haspopup="listbox"
    :aria-activedescendant="open && !canSearch ? active : undefined"
    @keydown="keyboard"
    @click="open ? close() : expand()"
  >
    <QQBadge
      v-if="selected?.identity && isQQ(selected.identity)"
      :identity="selected.identity"
      :group="selected.group"
      photo-only
    />
    <slot v-else name="prefix" />
    <span class="ellipsis grow">{{ display }}</span><ChevronDown class="choice-arrow" />
  </button>
  <Teleport v-if="open && target" :to="target">
    <div ref="menu" class="choice-menu" @keydown="keyboard" @click.stop>
      <div class="search" v-if="canSearch">
        <Search />
        <input
          ref="search"
          type="search"
          aria-label="搜索选项"
          placeholder="搜索名称或 ID"
          autocomplete="off"
          :value="query"
          :aria-controls="id"
          :aria-activedescendant="active"
          maxlength="256"
          @input="onInput"
        />
      </div>
      <div
        :id="id"
        class="choice-list"
        ref="list"
        role="listbox"
        aria-label="可用选项"
        :aria-busy="!!busy"
        @scroll="scrollOptions"
      >
        <div
          v-for="(option, n) in visible"
          :key="String(option.value)"
          v-memo="[option, n, more, results.length, cursor === n, Object.is(option.value, modelValue)]"
          :id="id + '-' + n"
          :aria-posinset="n + 1"
          :aria-setsize="more ? -1 : results.length"
          class="choice-option"
          :class="{ focused: cursor === n }"
          role="option"
          :aria-selected="Object.is(option.value, modelValue)"
          :aria-disabled="!!option.disabled"
          :data-value="String(option.value ?? '')"
          @pointermove="!option.disabled && (cursor = n)"
          @mousedown.prevent
          @click="select(option)"
        >
          <QQBadge
            v-if="option.identity && isQQ(option.identity)"
            :identity="option.identity"
            :group="option.group"
            photo-only
            :size="25"
          />
          <span class="grow"
            ><span>{{ option.label }}</span
            ><small v-if="option.hint" class="muted">{{ option.hint }}</small></span
          >
          <Check v-if="Object.is(option.value, modelValue)" class="accent" />
        </div>
      </div>
      <span v-if="busy" role="status" class="note muted"><LoaderCircle class="spin" />正在加载</span>
      <span v-else-if="error" role="status" class="note danger">{{ error }}</span>
      <span v-else-if="!results.length" role="status" class="note muted">没有匹配的选项</span>
      <button
        v-else-if="more && visibleCount >= results.length"
        type="button"
        class="link"
        @click="emit('more')"
      >
        加载更多
      </button>
    </div>
  </Teleport>
</template>
<style scoped>
.choice {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  cursor: pointer;
  min-width: 0;
  text-align: left;
  max-width: 100%;
}
.choice .choice-arrow {
  flex: none;
  color: var(--muted);
  width: 15px;
  height: 15px;
  transition: transform var(--ease);
}
.choice[aria-expanded='true'] .choice-arrow {
  transform: rotate(180deg);
}
.choice:hover:not(:disabled) {
  border-color: var(--primary);
}
.choice-menu {
  position: fixed;
  z-index: 1100;
  display: flex;
  flex-direction: column;
  gap: 5px;
  box-sizing: border-box;
  padding: 6px;
  border: 1px solid var(--border);
  border-radius: 13px;
  color: var(--text);
  background: var(--surface);
  font-size: 13px;
  font-weight: 450;
  box-shadow: var(--raised);
  overflow: hidden;
}
.choice-menu .search {
  flex: none;
  min-width: 0;
  width: 100%;
}
.choice-menu .search input {
  font-size: 14px;
}
.choice-list {
  position: relative;
  max-width: 100%;
  min-height: 0;
  overflow: auto;
  overscroll-behavior: contain;
}
.choice-option,
.note {
  padding: 9px 10px;
  border-radius: 8px;
  display: flex;
  align-items: center;
  gap: 8px;
  min-height: 38px;
  overflow-wrap: anywhere;
}
.choice-option {
  cursor: pointer;
}
.choice-option small {
  display: block;
  font-size: 12px;
  margin-top: 1px;
}
.choice-option[aria-selected='true'] {
  color: var(--primary);
  font-weight: 580;
}
.choice-option[aria-disabled='true'] {
  cursor: not-allowed;
  color: var(--muted);
  text-decoration: line-through;
}
.choice-option.focused,
.choice-option:hover:not([aria-disabled='true']) {
  background: var(--tint);
}
.choice-option > .lucide {
  flex-shrink: 0;
  width: 16px;
}
</style>
