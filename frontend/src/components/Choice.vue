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
const moreButton = ref<HTMLButtonElement>()
const keepSearch = ref(false)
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
    keepSearch.value ||
    !!query.value ||
    items.value.length > 10 ||
    (props.remote && props.more),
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
let resize: ResizeObserver | undefined
let visibility: IntersectionObserver | undefined
let frame = 0
function layout(event?: Event) {
  if (frame || !open.value || (event?.target instanceof Node && menu.value?.contains(event.target))) return
  frame = requestAnimationFrame(() => {
    frame = 0
    position()
  })
}
function position() {
  if (!open.value || !menu.value || !trigger.value) return
  const box = trigger.value.getBoundingClientRect()
  const viewport = window.visualViewport
  const left = viewport?.offsetLeft ?? 0
  const top = viewport?.offsetTop ?? 0
  const height = viewport?.height ?? window.innerHeight
  const width = viewport?.width ?? document.documentElement.clientWidth
  if (!box.width || !box.height || box.right <= left || box.left >= left + width) return close(false)
  const below = height + top - box.bottom - 14
  const above = box.top - top - 14
  const up =
    below < Math.min((results.value.length + 1) * 40 + (canSearch.value ? 52 : 0), 300) && above > below
  const w = Math.min(width - 20, Math.max(box.width, canSearch.value ? 300 : 170))
  const max = Math.min(height - 20, 360, Math.max(144, up ? above : below))
  const style = menu.value.style
  style.width = w + 'px'
  style.left = Math.max(left + 10, Math.min(box.left, left + width - w - 10)) + 'px'
  style.maxHeight = max + 'px'
  const h = menu.value.offsetHeight
  style.top =
    Math.max(top + 10, Math.min(top + height - h - 10, up ? box.top - h - 6 : box.bottom + 6)) + 'px'
}
function close(refocus = true) {
  if (!open.value) return
  open.value = false
  controller?.abort()
  resize?.disconnect()
  visibility?.disconnect()
  cancelAnimationFrame(frame)
  frame = 0
  if (menu.value?.isConnected) menu.value.hidePopover?.()
  emit('close')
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
    if (n !== cursor.value) return
    const el = list.value?.children[n] as HTMLElement | undefined
    if (!el || !list.value) return
    if (el.offsetTop < list.value.scrollTop) list.value.scrollTop = el.offsetTop
    else if (el.offsetTop + el.offsetHeight > list.value.scrollTop + list.value.clientHeight)
      list.value.scrollTop = el.offsetTop + el.offsetHeight - list.value.clientHeight
  })
}
function first() {
  // A selected prefix match must not override a typed identifier or a new free value.
  const term = props.remote ? '' : query.value.trim()
  let index = term ? results.value.findIndex((o) => !o.disabled && o.value === term) : -1
  if (index < 0 && (!term || selected.value?.label === term))
    index = results.value.findIndex((o) => !o.disabled && o === selected.value)
  if (index < 0 && term) index = results.value.findIndex((o) => !o.disabled && o.label === term)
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
  layout()
})
watch(canSearch, () => {
  if (!open.value) return
  if (canSearch.value) keepSearch.value = true
  void nextTick(() => {
    if (open.value) (search.value ?? trigger.value)?.focus({ preventScroll: true })
  })
})
async function expand() {
  if (props.disabled || !trigger.value || open.value) return
  target.value = trigger.value.closest('dialog[open]') ?? document.body
  query.value = ''
  keepSearch.value = false
  visibleCount.value = stepSize
  open.value = true
  emit('open')
  await nextTick()
  if (!open.value || !menu.value?.isConnected) return
  keepSearch.value = !!canSearch.value
  menu.value.showPopover?.()
  position()
  if (!open.value) return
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
  resize = new ResizeObserver(() => layout())
  resize.observe(trigger.value)
  resize.observe(menu.value)
  visibility = new IntersectionObserver(([entry]) => {
    if (entry && !entry.isIntersecting) close(false)
  })
  visibility.observe(trigger.value)
  window.addEventListener('resize', layout, options)
  window.addEventListener('scroll', layout, options)
  window.visualViewport?.addEventListener('resize', layout, options)
  window.visualViewport?.addEventListener('scroll', layout, options)
}
function select(option?: Option) {
  if (!option || option.disabled || props.disabled || props.busy) return
  emit('update:modelValue', option.value as T)
  emit('change', option.value as T)
  close()
}
function move(step: number, from = cursor.value) {
  const n = results.value.length
  if (from < 0 && step < 0) from = n
  for (let k = 1; k <= n; k++) {
    const i = (from + step * k + n) % n
    if (!results.value[i].disabled) {
      highlight(i)
      return
    }
  }
}
function keyboard(e: KeyboardEvent) {
  if (e.isComposing || e.keyCode === 229) return
  if (!open.value) {
    if (['ArrowDown', 'ArrowUp', 'Enter', ' '].includes(e.key)) {
      e.preventDefault()
      void expand()
    }
    return
  }
  if (e.key === 'Tab') {
    if (moreButton.value && (e.target === moreButton.value) === e.shiftKey) {
      e.preventDefault()
      if (e.shiftKey) (search.value ?? trigger.value)?.focus({ preventScroll: true })
      else moreButton.value.focus({ preventScroll: true })
      return
    }
    close()
    return
  }
  if (e.key === 'Escape') close()
  else if (e.target instanceof HTMLButtonElement && e.target !== trigger.value) return
  else if (e.key === 'ArrowDown') move(1)
  else if (e.key === 'ArrowUp') move(-1)
  else if (e.key === 'PageDown' && cursor.value >= 0)
    move(-1, Math.min(results.value.length, cursor.value + 7))
  else if (e.key === 'PageUp' && cursor.value >= 0) move(1, Math.max(-1, cursor.value - 7))
  else if (e.key === 'Enter' || (e.key === ' ' && !search.value)) select(results.value[cursor.value])
  else if (!search.value && e.key === 'Home') move(1, -1)
  else if (!search.value && e.key === 'End') move(-1, results.value.length)
  else return
  e.stopPropagation()
  e.preventDefault()
}
function onInput(e: Event) {
  if ((e as InputEvent).isComposing) return
  if (query.value === (e.target as HTMLInputElement).value) return
  query.value = (e.target as HTMLInputElement).value
  visibleCount.value = stepSize
  if (list.value) list.value.scrollTop = 0
  cursor.value = -1
  emit('search', query.value.trim())
  void nextTick(() => {
    if (open.value && cursor.value < 0) first()
  })
}
function loadMore() {
  ;(search.value ?? trigger.value)?.focus({ preventScroll: true })
  emit('more')
}
</script>
<template>
  <UiButton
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
    <slot name="label" :display="display"
      ><span class="ellipsis grow">{{ display }}</span></slot
    ><ChevronDown class="choice-arrow" />
  </UiButton>
  <Teleport v-if="open && target" :to="target">
    <div
      ref="menu"
      class="choice-menu"
      role="region"
      aria-label="选择菜单"
      popover="manual"
      @keydown="keyboard"
      @click.stop
    >
      <div class="search" v-if="canSearch">
        <Search />
        <UiInput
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
          @compositionend="onInput"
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
          :key="typeof option.value + ':' + String(option.value)"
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
          @pointermove="$event.pointerType === 'mouse' && !option.disabled && (cursor = n)"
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
      <UiButton
        v-else-if="more && visibleCount >= results.length"
        ref="moreButton"
        type="button"
        class="link"
        @click="loadMore"
      >
        加载更多
      </UiButton>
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
  inset: auto;
  margin: 0;
  z-index: 1100;
  display: flex;
  flex-direction: column;
  gap: 5px;
  box-sizing: border-box;
  padding: 6px;
  border: 1px solid var(--border);
  border-radius: 17px;
  animation: ui-pop 0.18s var(--ease-smooth);
  color: var(--text);
  background: var(--surface);
  font-size: 13px;
  font-weight: 450;
  box-shadow: var(--raised);
  overflow: auto;
  overscroll-behavior: contain;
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
  min-height: min-content;
  overflow: auto;
  overscroll-behavior: contain;
}
.choice-list:not(:empty) {
  min-height: 42px;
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
@media (pointer: coarse) {
  .choice-menu .search input {
    font-size: 16px;
  }
  .choice-option {
    min-height: 44px;
  }
}
</style>
