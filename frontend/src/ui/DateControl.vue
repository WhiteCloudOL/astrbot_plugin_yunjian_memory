<script setup lang="ts">
import { computed, nextTick, ref, useAttrs, useId, watch } from 'vue'
import { CalendarDays, ChevronLeft, ChevronRight, Clock3, X } from '@lucide/vue'

defineOptions({ inheritAttrs: false })
const props = defineProps<{
  type: 'date' | 'datetime-local' | 'time'
  modelValue?: string | number | null
  value?: string | number | null
  min?: string
  max?: string
  disabled?: boolean
  readonly?: boolean
  now?: string | (() => string)
  check?: (s: string) => string
}>()
const emit = defineEmits<{
  'update:modelValue': [value: string]
  change: [event: Event]
  invalid: [invalid: boolean]
}>()
const attrs = useAttrs()
const errorId = useId()
const input = ref<HTMLInputElement>()
const picker = ref<HTMLDialogElement>()
const picked = ref('')
const clock = ref('00:00')
const month = computed(() => picked.value.slice(0, 7))
const open = ref(false)
const raw = computed(() => String(props.modelValue ?? props.value ?? ''))
const text = ref('')
const requiresDay = computed(() => props.type !== 'time')
const requiresClock = computed(() => props.type !== 'date')
const pad = (n: number) => String(n).padStart(2, '0')
const iso = (d: Date) =>
  String(d.getUTCFullYear()).padStart(4, '0') + '-' + pad(d.getUTCMonth() + 1) + '-' + pad(d.getUTCDate())
const day = (s: string) => new Date(s + 'T00:00:00Z')
const hint = computed(() =>
  requiresDay.value ? (requiresClock.value ? '年-月-日 时:分' : '年-月-日') : '时:分',
)
const title = computed(() =>
  requiresDay.value ? (requiresClock.value ? '选择日期与时间' : '选择日期') : '选择时间',
)
const draft = computed(() =>
  requiresDay.value ? picked.value + (requiresClock.value ? 'T' + clock.value : '') : clock.value,
)
function issue(s: string) {
  if (!s) return ''
  if (requiresDay.value) {
    const date = s.slice(0, 10)
    if (
      !/^\d{4}-\d\d-\d\d$/.test(date) ||
      date.startsWith('0000') ||
      iso(day(date)) !== date ||
      (!requiresClock.value && s.length !== 10)
    )
      return '日期无效'
  }
  const time = requiresDay.value ? s.slice(11) : s
  if (
    requiresClock.value &&
    ((requiresDay.value && s[10] !== 'T') || !/^([01]\d|2[0-3]):[0-5]\d$/.test(time))
  )
    return '时间无效'
  if (props.min && s < props.min) return '不能早于 ' + props.min.replace('T', ' ')
  if (props.max && s > props.max) return '不能晚于 ' + props.max.replace('T', ' ')
  if (!props.check && props.type === 'datetime-local') {
    const local = new Date(s)
    if (
      local.getDate() !== Number(s.slice(8, 10)) ||
      pad(local.getHours()) + ':' + pad(local.getMinutes()) !== time
    )
      return '当前时区不存在这个时间'
  }
  return props.check?.(s) || ''
}
const error = computed(() => issue(text.value.replace(' ', 'T')))
const draftError = computed(() => issue(draft.value))
function update(s: string) {
  text.value = s.replace('T', ' ')
  if (!error.value && s !== raw.value) emit('update:modelValue', s)
}
watch(
  [raw, () => props.type],
  ([value]) => {
    text.value = value.replace('T', ' ')
  },
  { immediate: true },
)
watch(
  [input, error],
  ([element, message]) => {
    element?.setCustomValidity(message)
    emit('invalid', !!message)
  },
  { flush: 'post' },
)
watch(
  () => [props.min, props.max],
  () => update(text.value.replace(' ', 'T')),
)
function onChange(event: Event) {
  if (error.value) {
    event.stopPropagation()
    return
  }
  emit('change', event)
  // A controlled calendar may map a cleared date back to today without changing its prop.
  if (props.value !== undefined && props.modelValue === undefined)
    void nextTick(() => {
      text.value = raw.value.replace('T', ' ')
    })
}
function onKey(event: KeyboardEvent) {
  if (event.target !== input.value || event.isComposing || !error.value) return
  if (event.key === 'Escape') text.value = raw.value.replace('T', ' ')
  else if (event.key === 'Enter') input.value?.reportValidity()
  else return
  event.stopPropagation()
  event.preventDefault()
}
function now() {
  if (typeof props.now === 'function') return props.now()
  const d = new Date()
  return props.now || new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16)
}
function setDraft(value: string) {
  if (props.min && value < props.min) value = props.min
  if (props.max && value > props.max) value = props.max
  if (requiresDay.value) picked.value = value.slice(0, 10)
  if (requiresClock.value) clock.value = value.slice(-5)
}
function present() {
  const value = now()
  return !requiresDay.value ? value.slice(-5) : requiresClock.value ? value : value.slice(0, 10)
}
function dayDisabled(date: string) {
  return (
    date.length !== 10 ||
    date.startsWith('0000') ||
    date < (props.min?.slice(0, 10) || '0001-01-01') ||
    date > (props.max?.slice(0, 10) || '9999-12-31')
  )
}
const cells = computed(() => {
  if (!month.value) return []
  const first = day(month.value + '-01')
  first.setUTCDate(1 - ((first.getUTCDay() + 6) % 7))
  return Array.from({ length: 42 }, (_, index) => iso(new Date(first.getTime() + index * 86400000)))
})
function shifted(delta: number, date = picked.value) {
  const value = day(date)
  const n = value.getUTCDate()
  value.setUTCMonth(value.getUTCMonth() + delta + 1, 0)
  value.setUTCDate(Math.min(n, value.getUTCDate()))
  const target = iso(value).slice(0, 7)
  return value.getUTCFullYear() >= 1 &&
    value.getUTCFullYear() <= 9999 &&
    target >= (props.min?.slice(0, 7) || '0001-01') &&
    target <= (props.max?.slice(0, 7) || '9999-12')
    ? iso(value)
    : ''
}
function pickDay(date: string) {
  if (!date) return
  if (props.min && date < props.min.slice(0, 10)) date = props.min.slice(0, 10)
  if (props.max && date > props.max.slice(0, 10)) date = props.max.slice(0, 10)
  setDraft(date + (requiresClock.value ? 'T' + clock.value : ''))
}
function moveDay(event: KeyboardEvent) {
  const date = (event.target as HTMLElement).dataset.date
  if (!date || event.altKey || event.metaKey || event.ctrlKey) return
  const value = day(date)
  const weekday = (value.getUTCDay() + 6) % 7
  const steps: Record<string, number> = {
    ArrowLeft: -1,
    ArrowRight: 1,
    ArrowUp: -7,
    ArrowDown: 7,
    Home: -weekday,
    End: 6 - weekday,
  }
  const page = event.key === 'PageUp' || event.key === 'PageDown'
  if (!page && !Object.hasOwn(steps, event.key)) return
  event.preventDefault()
  event.stopPropagation()
  if (page) pickDay(shifted(event.key === 'PageUp' ? -1 : 1, date))
  else {
    value.setUTCDate(value.getUTCDate() + steps[event.key])
    if (value.getUTCFullYear() < 1 || value.getUTCFullYear() > 9999) return
    pickDay(iso(value))
  }
  void nextTick(() =>
    picker.value?.querySelector<HTMLElement>('[data-date="' + picked.value + '"]')?.focus(),
  )
}
async function show() {
  if (input.value?.disabled || input.value?.readOnly) return
  setDraft(raw.value && !issue(raw.value) ? raw.value : present())
  open.value = true
  await nextTick()
  picker.value?.showModal()
  picker.value?.querySelector<HTMLElement>('[data-date][tabindex="0"],input[type=range]')?.focus()
}
function close() {
  picker.value?.close()
  open.value = false
}
watch(
  () => props.disabled || props.readonly,
  (blocked) => {
    if (blocked && open.value) close()
  },
)
async function apply(s: string) {
  if (issue(s) || input.value?.disabled || input.value?.readOnly) return
  update(s)
  close()
  await nextTick()
  input.value?.dispatchEvent(new Event('change', { bubbles: true }))
}
</script>
<template>
  <span class="ui-date" :class="attrs.class" :data-kind="type" @keydown.capture="onKey">
    <input
      ref="input"
      v-bind="$attrs"
      type="text"
      autocomplete="off"
      class="ui-input"
      :value="text"
      :placeholder="hint"
      :readonly="readonly"
      :disabled="props.disabled"
      :aria-invalid="!!error || undefined"
      :aria-errormessage="error ? errorId : undefined"
      @input="update(($event.target as HTMLInputElement).value.replace(' ', 'T'))"
      @change="onChange"
      @keydown.alt.down.prevent="show"
    />
    <UiButton
      :disabled="props.disabled || readonly"
      :title="title"
      :aria-label="title"
      aria-haspopup="dialog"
      :aria-expanded="open"
      @click.prevent="show"
    >
      <CalendarDays v-if="requiresDay" /><Clock3 v-else />
    </UiButton>
    <small v-if="error" class="date-error" role="status" aria-live="polite" :id="errorId">
      {{ error
      }}{{
        raw === text.replace(' ', 'T') ? '，请修改' : '，未应用，原值为' + (raw.replace('T', ' ') || '空')
      }}
    </small>
  </span>
  <Teleport to="body">
    <dialog
      v-if="open"
      class="ui-calendar"
      :aria-label="title"
      ref="picker"
      @cancel.prevent="close"
      @keydown.esc.stop.prevent="close"
      @click.self="close"
    >
      <div class="calendar-body">
        <div class="calendar-top">
          <h3>{{ title }}</h3>
          <UiButton aria-label="关闭选择器" @click="close"><X /></UiButton>
        </div>
        <template v-if="requiresDay">
          <div class="calendar-nav">
            <UiButton aria-label="上个月" :disabled="!shifted(-1)" @click="pickDay(shifted(-1))"
              ><ChevronLeft
            /></UiButton>
            <strong aria-live="polite">{{ month.slice(0, 4) }} 年 {{ Number(month.slice(-2)) }} 月</strong>
            <UiButton aria-label="下个月" :disabled="!shifted(1)" @click="pickDay(shifted(1))"
              ><ChevronRight
            /></UiButton>
          </div>
          <div class="calendar-days" @keydown="moveDay">
            <small v-for="tag in '一二三四五六日'" :key="tag">{{ tag }}</small>
            <UiButton
              v-for="d in cells"
              :key="d"
              :aria-label="
                d.slice(0, 4) + ' 年 ' + Number(d.slice(5, 7)) + ' 月 ' + Number(d.slice(-2)) + ' 日'
              "
              :aria-pressed="picked === d"
              :data-date="d"
              :tabindex="d === picked ? 0 : -1"
              :disabled="dayDisabled(d)"
              :class="{ faint: !d.startsWith(month) }"
              @click="pickDay(d)"
              >{{ Number(d.slice(-2)) }}</UiButton
            >
          </div>
        </template>
        <template v-if="requiresClock">
          <div class="time-control" v-for="(label, i) in ['小时', '分钟']" :key="label">
            <label :for="errorId + '-' + i"
              >{{ label }} <b>{{ clock.split(':')[i] }}</b></label
            >
            <UiInput
              :id="errorId + '-' + i"
              type="range"
              :aria-label="label"
              min="0"
              :max="i === 0 ? 23 : 59"
              step="1"
              :value="Number(clock.split(':')[i])"
              @input="
                clock =
                  i === 0
                    ? pad(Number(($event.target as HTMLInputElement).value)) + clock.slice(2)
                    : clock.slice(0, 3) + pad(Number(($event.target as HTMLInputElement).value))
              "
            />
          </div>
          <div class="calendar-nav minutes">
            <UiButton
              v-for="minute in ['00', '15', '30', '45']"
              :key="minute"
              :aria-pressed="clock.endsWith(minute)"
              @click="clock = clock.slice(0, 3) + minute"
              >{{ minute }} 分</UiButton
            >
          </div>
        </template>
        <small v-if="draftError" class="date-error" role="status">{{ draftError }}</small>
        <div class="calendar-actions">
          <UiButton class="plain" @click="apply('')">清空</UiButton>
          <UiButton :disabled="!!issue(present())" @click="setDraft(present())">{{
            requiresClock ? '现在' : '今天'
          }}</UiButton>
          <UiButton class="primary" :disabled="!!draftError" @click="apply(draft)"
            >确定{{ requiresClock ? ' · ' + clock : '' }}</UiButton
          >
        </div>
      </div>
    </dialog>
  </Teleport>
</template>
<style scoped>
.ui-date {
  min-width: 0;
  position: relative;
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  align-items: center;
  width: 100%;
}
.ui-date > input,
.ui-date > button {
  grid-area: 1/1;
}
.ui-date > input.ui-input[aria-invalid='true'] {
  border-color: var(--danger, var(--brand));
}
.date-error {
  color: var(--danger, var(--brand));
  font-size: 12px;
  line-height: 1.45;
  white-space: normal;
  overflow-wrap: anywhere;
  margin-top: 4px;
}
.ui-date > input.ui-input[type='text'] {
  font-size: 13px;
  padding: 9px 32px 9px 11px;
  min-width: 0;
  max-width: 100%;
  line-height: 1.5;
}
.ui-date > button {
  position: relative;
  justify-self: end;
  margin-inline-end: 3px;
  width: 30px;
  height: 32px;
  display: grid;
  place-items: center;
  background: transparent;
  color: var(--brand);
  border-radius: 10px;
}
.ui-date > button svg {
  height: 16px;
  width: 16px;
}
.ui-date:has(input:disabled) button {
  opacity: 0.45;
  pointer-events: none;
}
.ui-calendar {
  position: fixed;
  inset: 0;
  padding: 0;
  width: min(360px, 94vw);
  max-height: 92dvh;
  border-radius: 23px;
  border: 1px solid var(--line);
  background: var(--surface);
  color: var(--color-text);
  box-shadow: var(--ui-pop);
  margin: auto;
  overflow: auto;
  overscroll-behavior: contain;
}
.ui-calendar[open] {
  animation: ui-pop 0.26s var(--ease-smooth);
}
.ui-calendar::backdrop {
  background: #27182469;
}
.calendar-body {
  padding: 18px;
  display: grid;
  gap: 12px;
}
.calendar-top,
.calendar-nav,
.calendar-actions,
.time-control {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.ui-calendar button:not(.primary) {
  background: transparent;
  color: inherit;
  display: inline-flex;
  justify-content: center;
  align-items: center;
  min-width: 30px;
  min-height: 33px;
  padding: 3px;
  border: 0;
  border-radius: 12px;
  font: inherit;
  font-size: 13px;
}
.calendar-nav {
  background: var(--subtle);
  border-radius: 14px;
  padding: 2px 6px;
}
.calendar-days {
  display: grid;
  grid-template-columns: repeat(7, minmax(0, 1fr));
  gap: 3px;
  text-align: center;
}
.calendar-days small {
  padding: 4px 0;
  color: var(--muted);
}
.calendar-days button.faint {
  color: var(--muted);
}
.ui-calendar .ui-button:not(.primary):is(:hover, [aria-pressed='true']) {
  background: var(--tint);
  color: var(--brand);
}
.ui-calendar .ui-button[aria-pressed='true'] {
  box-shadow: inset 0 0 0 1px var(--berry);
  font-weight: 650;
}
.time-control label {
  white-space: nowrap;
  display: inline-flex;
  gap: 8px;
  align-items: center;
}
.time-control label b {
  color: var(--brand);
  min-width: 20px;
}
.calendar-nav.minutes .ui-button {
  flex: 1;
  font-size: 12px;
}
.calendar-actions {
  border-top: 1px solid var(--line);
  padding-top: 14px;
  justify-content: flex-end;
}
.calendar-actions .plain {
  margin-right: auto;
}
.calendar-actions .ui-button {
  padding: 6px 13px;
  min-height: 38px;
}
@media (max-width: 380px) {
  .calendar-body {
    padding: 13px;
  }
  .calendar-days {
    gap: 1px;
  }
  .calendar-actions .ui-button {
    padding-inline: 7px;
  }
}
@media (pointer: coarse) {
  .ui-calendar button:not(.primary) {
    min-height: 37px;
  }
  .ui-date > input.ui-input[type='text'] {
    font-size: 16px;
  }
}
</style>
