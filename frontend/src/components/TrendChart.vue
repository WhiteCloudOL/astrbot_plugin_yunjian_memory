<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, useId, watch } from 'vue'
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
let observer: ResizeObserver | undefined
const total = computed(() => props.labels.length)
const left = computed(() => (props.maximum === 100 ? 46 : 45))
const right = computed(() => width.value - 22)
const bottom = computed(() => props.height - 27)
const high = computed(() => {
  if (props.maximum) return props.maximum
  const max = props.series.reduce((largest, s) => s.values.reduce((n, v) => Math.max(v, n), largest), 0)
  const power = 10 ** Math.floor(Math.log10(Math.max(1, max / 4)))
  return Math.max(4, Math.ceil(max / (power * 4)) * power * 4)
})
const ticks = computed(() => {
  const count = Math.min(Math.max(2, Math.floor((right.value - left.value) / 68) + 1), total.value)
  if (total.value < 2) return [0]
  if (props.maximum === 100) {
    const divisions = [10, 8, 6, 5, 4, 3, 2, 1].find((n) => n < count && (total.value - 1) % n === 0) ?? 1
    return Array.from({ length: divisions + 1 }, (_, i) => (i * (total.value - 1)) / divisions)
  }
  const step = Math.ceil((total.value - 1) / (count - 1))
  const labels = Array.from(
    { length: Math.floor((total.value - 1) / step) + 1 },
    (_, i) => total.value - 1 - i * step,
  )
  return labels.reverse()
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
  () => props.labels,
  () => (index.value = null),
)
onMounted(() => {
  observer = new ResizeObserver(([entry]) => (width.value = Math.max(100, entry.contentRect.width)))
  if (outer.value) observer.observe(outer.value)
})
onBeforeUnmount(() => observer?.disconnect())
</script>
<template>
  <figure v-if="total && series.length" class="trend">
    <figcaption v-if="legend" class="row wrap">
      <span v-for="s in series" :key="s.name" class="row tight">
        <span class="key" :style="{ background: s.color }"></span>{{ s.name }}
      </span>
    </figcaption>
    <div
      ref="outer"
      class="chart"
      tabindex="0"
      role="group"
      :aria-label="title + '，使用左右方向键浏览'"
      @pointermove="move"
      @pointerdown="move"
      @pointerleave="index = null"
      @focus="index ??= total - 1"
      @blur="index = null"
      @keydown.left.prevent="step(-1)"
      @keydown.right.prevent="step(1)"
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
            v-if="s.values.length > 0"
            :cx="x(total - 1)"
            :cy="y(s.values[total - 1])"
            r="3.7"
            :fill="s.color"
            stroke="var(--surface)"
            stroke-width="1.6"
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
            r="4.2"
            :fill="s.color"
            stroke="var(--surface)"
            stroke-width="2"
          />
        </g>
      </svg>
      <div
        v-if="index !== null && index < total"
        role="status"
        class="readout"
        :style="
          x(index) > width / 2
            ? { right: Math.max(0, width - x(index) + 12) + 'px' }
            : { left: x(index) + 12 + 'px' }
        "
      >
        <strong>{{ labels[index] }}</strong>
        <div v-for="s in shapes" :key="s.name" class="row between">
          <span>{{ s.name }}</span><b>{{ numberText(s.values[index], 2) }}{{ unit }}</b>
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
  font-size: 12px;
  color: var(--muted);
  margin: 0 0 10px 4px;
  gap: 10px 18px;
}
.key {
  height: 8px;
  width: 13px;
  display: inline-block;
  border-radius: 4px;
}
.chart {
  position: relative;
  cursor: crosshair;
}
svg {
  display: block;
  max-width: 100%;
  width: 100%;
  overflow: visible;
}
text {
  font-size: 11px;
  fill: var(--soft);
}
.readout {
  position: absolute;
  top: 3%;
  border-radius: 11px;
  box-shadow: var(--raised);
  background: var(--surface);
  padding: 10px 13px;
  color: var(--text);
  font-size: 12px;
  pointer-events: none;
  z-index: 1;
  max-width: min(165px, 44%);
}
.readout .row {
  margin-top: 4px;
  color: var(--muted);
}
.readout b {
  color: var(--text);
}
</style>
