<script setup lang="ts">
import { computed, ref, useId, watch } from 'vue'
import { numberText } from '../format'

const props = withDefaults(
  defineProps<{
    labels: string[]
    series: { name: string; color: string; values: number[]; dashed?: boolean }[]
    title: string
    height?: number
    maximum?: number
    unit?: string
    legend?: boolean
  }>(),
  { height: 200, unit: '', legend: true },
)
const uid = useId()
const outer = ref<HTMLDivElement>()
const width = ref(500)
const index = ref<number | null>(null)
const total = computed(() => props.labels.length)
const left = computed(() => (props.maximum === 100 ? 46 : 48))
const right = computed(() => width.value - Math.max(22, (props.labels.at(-1)?.length ?? 0) * 4))
const bottom = computed(() => props.height - 27)
const high = computed(() => {
  if (props.maximum) return props.maximum
  const max = props.series.reduce((largest, s) => s.values.reduce((n, v) => Math.max(v, n), largest), 0)
  const power = 10 ** Math.floor(Math.log10(Math.max(1, max / 4)))
  return Math.max(4, Math.ceil(max / (power * 4)) * power * 4)
})
const ticks = computed(() => {
  if (total.value < 2) return [0]
  const tickWidth = Math.max(46, ...props.labels.map((l) => l.length * 7 + 11))
  const count = Math.min(Math.max(2, Math.floor((right.value - left.value) / tickWidth) + 1), total.value)
  if (props.maximum === 100) {
    const divisions = [10, 8, 6, 5, 4, 3, 2, 1].find((n) => n < count && (total.value - 1) % n === 0) ?? 1
    return Array.from({ length: divisions + 1 }, (_, i) => (i * (total.value - 1)) / divisions)
  }
  return Array.from({ length: count }, (_, i) => Math.round((i * (total.value - 1)) / (count - 1)))
})
const y = (v: number) => bottom.value - ((bottom.value - 12) * v) / high.value
const x = (i: number) => left.value + ((right.value - left.value) * i) / Math.max(total.value - 1, 1)
function path(values: number[]) {
  if (!values.length) return ''
  // Monotone cubic interpolation avoids introducing a false peak between samples.
  const slopes = values.map((v, i) => {
    const a = v - values[i - 1],
      b = values[i + 1] - v
    if (i === 0) return b || 0
    if (i === values.length - 1) return a
    return a * b > 0 ? (2 * a * b) / (a + b) : 0
  })
  return values.reduce((s, v, i) => {
    if (!i) return 'M' + x(0) + ' ' + y(v)
    const dx = (x(i) - x(i - 1)) / 3
    return (
      s +
      ' C' +
      (x(i - 1) + dx) +
      ' ' +
      y(values[i - 1] + slopes[i - 1] / 3) +
      ' ' +
      (x(i) - dx) +
      ' ' +
      y(v - slopes[i] / 3) +
      ' ' +
      x(i) +
      ' ' +
      y(v)
    )
  }, '')
}
const shapes = computed(() => props.series.map((s) => ({ ...s, line: path(s.values) })))
const markers = computed(() =>
  total.value <= 14 && right.value - left.value >= (total.value - 1) * 13
    ? props.labels.map((_, i) => i)
    : [total.value - 1],
)
const current = computed(() => index.value ?? total.value - 1)
const description = computed(() =>
  [
    props.labels[current.value],
    ...props.series.map((s) => s.name + ' ' + numberText(s.values[current.value], 2) + props.unit),
  ].join('，'),
)
const tipPosition = computed(() => {
  const point = x(current.value)
  const box = Math.min(168, width.value * 0.57)
  const start = point > width.value / 2 ? point - box - 12 : point + 12
  return {
    width: box + 'px',
    transform: 'translateX(' + Math.max(0, Math.min(width.value - box, start)) + 'px)',
  }
})
function axis(n: number) {
  if (n >= 1000000) return numberText(n / 1000000, 1) + 'M'
  if (n >= 10000) return numberText(n / 1000, 1) + 'k'
  return numberText(n, 1) + props.unit
}
function move(e: PointerEvent) {
  const local = e.clientX - (outer.value?.getBoundingClientRect().left || 0)
  index.value = Math.min(
    total.value - 1,
    Math.max(
      0,
      Math.round(((local - left.value) / Math.max(1, right.value - left.value)) * (total.value - 1)),
    ),
  )
}
function step(delta: number) {
  index.value = Math.max(0, Math.min(total.value - 1, (index.value ?? total.value - 1) + delta))
}
watch(
  () => props.labels.join('|'),
  () => (index.value = null),
)
watch(
  outer,
  (el, _, cleanup) => {
    if (!el) return
    const observer = new ResizeObserver(([entry]) => (width.value = Math.max(100, entry.contentRect.width)))
    observer.observe(el)
    cleanup(() => observer.disconnect())
  },
  { flush: 'post' },
)
</script>
<template>
  <figure v-if="total && series.length" class="trend">
    <figcaption v-if="legend" class="row wrap">
      <span v-for="s in series" :key="s.name" class="row tight">
        <span class="key" :class="{ dashed: s.dashed }" :style="{ color: s.color }"></span>{{ s.name }}
      </span>
    </figcaption>
    <div
      ref="outer"
      class="chart"
      tabindex="0"
      role="slider"
      :aria-valuemin="1"
      :aria-valuemax="total"
      :aria-valuenow="current + 1"
      :aria-valuetext="description"
      :aria-label="title + '，使用左右方向键浏览'"
      @pointermove="move"
      @pointerdown="move"
      @pointercancel="index = null"
      @pointerleave="index = null"
      @focus="index ??= total - 1"
      @blur="index = null"
      @keydown.left.down.prevent="step(-1)"
      @keydown.right.up.prevent="step(1)"
      @keydown.home.prevent="index = 0"
      @keydown.end.prevent="index = total - 1"
      @keydown.esc="index = null"
    >
      <svg :width="width" :height="height" :viewBox="'0 0 ' + width + ' ' + height" aria-hidden="true">
        <defs>
          <linearGradient
            v-for="(s, i) in shapes"
            :key="s.name"
            :id="uid + 'g' + i"
            x1="0"
            y1="0"
            x2="0"
            y2="1"
          >
            <stop offset="0%" :stop-color="s.color" stop-opacity=".18" />
            <stop offset="100%" :stop-color="s.color" stop-opacity=".008" />
          </linearGradient>
        </defs>
        <g v-for="t in [0, 0.25, 0.5, 0.75, 1]" :key="t">
          <line
            :x1="left"
            :x2="right"
            :y1="y(high * t)"
            :y2="y(high * t)"
            stroke="var(--border)"
            :stroke-dasharray="t ? '3 5' : ''"
          />
          <text :x="left - 10" :y="y(high * t) + 4" text-anchor="end">{{ axis(high * t) }}</text>
        </g>
        <text v-for="i in ticks" :key="i" :x="x(i)" :y="height - 4" text-anchor="middle">
          {{ labels[i] }}
        </text>
        <g v-for="(s, i) in shapes" :key="s.name">
          <path
            v-if="!s.dashed && s.values.length > 1"
            :d="s.line + ' L' + right + ' ' + bottom + ' L' + left + ' ' + bottom + ' Z'"
            :fill="'url(#' + uid + 'g' + i + ')'"
          />
          <path
            :d="s.line"
            :stroke="s.color"
            stroke-width="2.55"
            stroke-linecap="round"
            stroke-linejoin="round"
            fill="none"
            :stroke-dasharray="s.dashed ? '5 5' : ''"
          />
          <circle
            v-for="j in markers"
            :key="j"
            :cx="x(j)"
            :cy="y(s.values[j])"
            :r="j === index ? '5' : '3.4'"
            fill="var(--surface)"
            :stroke="s.color"
            stroke-width="2"
          />
        </g>
        <g v-if="index !== null && index < total">
          <line
            :x1="x(index)"
            :x2="x(index)"
            y1="7"
            :y2="bottom"
            stroke="var(--soft)"
            stroke-dasharray="4 4"
          />
          <circle
            v-for="s in shapes"
            :key="s.name"
            :cx="x(index)"
            :cy="y(s.values[index])"
            r="5"
            :fill="s.color"
            stroke="var(--surface)"
            stroke-width="2"
          />
        </g>
      </svg>
      <div v-if="index !== null && index < total" aria-hidden="true" class="readout" :style="tipPosition">
        <strong>{{ labels[index] }}</strong>
        <div v-for="s in shapes" :key="s.name" class="row between">
          <span><i :style="{ background: s.color }" />{{ s.name }}</span
          ><b>{{ numberText(s.values[index], 2) }}{{ unit }}</b>
        </div>
      </div>
    </div>
  </figure>
</template>
<style scoped>
.trend {
  width: 100%;
  min-width: 0;
}
figcaption {
  font-size: 13px;
  color: var(--muted);
  margin: 0 0 10px 4px;
  gap: 10px 18px;
}
.key {
  height: 8px;
  width: 15px;
  display: inline-block;
  border-radius: 4px;
  background: currentColor;
}
.key.dashed {
  background: repeating-linear-gradient(90deg, currentColor 0 6px, transparent 6px 9px);
}
.chart {
  position: relative;
  cursor: crosshair;
  touch-action: pan-y;
  border-radius: 10px;
}
circle {
  transition: r 0.16s;
}
svg {
  display: block;
  max-width: 100%;
  width: 100%;
  overflow: hidden;
}
text {
  font-size: 11px;
  fill: var(--soft);
}
.readout {
  position: absolute;
  top: 7px;
  left: 0;
  border-radius: 15px;
  border: 1px solid var(--line);
  box-shadow: var(--raised);
  background: var(--surface);
  padding: 10px 13px;
  color: var(--text);
  font-size: 12px;
  pointer-events: none;
  z-index: 1;
  transition: transform 0.2s var(--ease-smooth);
}
.readout .row {
  margin-top: 7px;
  gap: 5px;
  color: var(--muted);
}
.readout i {
  display: inline-block;
  vertical-align: middle;
  width: 8px;
  height: 8px;
  margin-right: 6px;
  border-radius: 50%;
}
.readout b {
  text-align: right;
  color: var(--text);
}
</style>
