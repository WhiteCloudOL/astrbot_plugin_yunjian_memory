<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, shallowRef, triggerRef, watch } from 'vue'
import {
  BookOpen,
  Box,
  BriefcaseBusiness,
  CalendarDays,
  Focus,
  HeartHandshake,
  LoaderCircle,
  LocateFixed,
  MapPin,
  Minus,
  Plus,
  Tag,
  UserRound,
} from '@lucide/vue'
import { arrange, nodeColor, type MapNode, type MapEdge } from '../network'
import type { Graph } from '../types'
import { compact } from '../format'
import { qqName, requestQQ } from '../qq'

const props = defineProps<{ graph: Graph; selected: string; neighbors: string[]; path: string[] }>()
const emit = defineEmits<{ select: [id: string] }>()
const icons = {
  person: UserRound,
  event: CalendarDays,
  place: MapPin,
  project: BriefcaseBusiness,
  topic: Tag,
  relation: HeartHandshake,
  memory: BookOpen,
}
const view = ref<SVGSVGElement>()
const width = ref(760)
const height = ref(530)
const layout = shallowRef<{ nodes: MapNode[]; edges: MapEdge[] }>({ nodes: [], edges: [] })
const preparing = ref(true)
const zoom = ref(1)
const tx = ref(0)
const ty = ref(0)
const hover = ref('')
let observer: ResizeObserver | undefined
let sequence = 0

function fit() {
  const ns = layout.value.nodes
  if (!ns.length) return
  const minX = Math.min(...ns.map((n) => n.x - n.r))
  const maxX = Math.max(...ns.map((n) => n.x + n.r))
  const minY = Math.min(...ns.map((n) => n.y - n.r))
  const maxY = Math.max(...ns.map((n) => n.y + n.r))
  zoom.value = Math.max(
    0.09,
    Math.min(1.3, (width.value - 108) / (maxX - minX), (height.value - 122) / (maxY - minY)),
  )
  tx.value = width.value / 2 - ((minX + maxX) * zoom.value) / 2
  ty.value = height.value / 2 - ((minY + maxY) * zoom.value) / 2
}
function focus(id: string) {
  const n = layout.value.nodes.find((v) => v.id === id)
  if (!n) return
  zoom.value = Math.max(zoom.value, 1)
  tx.value = width.value / 2 - n.x * zoom.value
  ty.value = height.value / 2 - n.y * zoom.value
}
defineExpose({ focus, fit })
function scale(multiplier: number, x = width.value / 2, y = height.value / 2) {
  const next = Math.max(0.09, Math.min(3.2, zoom.value * multiplier))
  tx.value = x - ((x - tx.value) * next) / zoom.value
  ty.value = y - ((y - ty.value) * next) / zoom.value
  zoom.value = next
}
function wheel(event: WheelEvent) {
  const box = view.value!.getBoundingClientRect()
  scale(Math.exp(-Math.sign(event.deltaY) * 0.14), event.clientX - box.left, event.clientY - box.top)
}

const screen = computed(() =>
  layout.value.nodes.map((n) => {
    const x = n.x * zoom.value + tx.value
    const y = n.y * zoom.value + ty.value
    const r = Math.max(5, Math.min(40, n.r * Math.pow(zoom.value, 0.6)))
    return { ...n, label: n.identity ? qqName(n.identity) : n.label, x, y, r }
  }),
)
const positions = computed(() => new Map(screen.value.map((n) => [n.id, n])))
const highlighted = computed(
  () => new Set(props.path.length ? props.path : [props.selected, ...props.neighbors]),
)
const focusId = computed(() => hover.value || props.selected)
const connections = computed(() =>
  layout.value.edges.map((e) => {
    const a = positions.value.get(e.source.id)!
    const b = positions.value.get(e.target.id)!
    let active = !!((props.selected || hover.value) && [a.id, b.id].some((id) => id === focusId.value))
    if (props.path.length)
      active =
        props.path.includes(a.id) &&
        props.path.includes(b.id) &&
        Math.abs(props.path.indexOf(a.id) - props.path.indexOf(b.id)) === 1
    return { a, b, active }
  }),
)
const labels = computed(() => {
  const priority = (n: MapNode) =>
    n.id === focusId.value
      ? 10000
      : highlighted.value.has(n.id)
        ? 1000 + n.degree
        : n.degree + (n.kind === 'memory' ? 0 : 4)
  const placed: { x: number; y: number; half: number }[] = []
  const out: { id: string; x: number; y: number; label: string; emphasis: boolean }[] = []
  for (const n of [...screen.value].sort((a, b) => priority(b) - priority(a))) {
    const emphasis = n.id === focusId.value || props.path.includes(n.id)
    if (n.x < 0 || n.x > width.value || n.y < 0 || n.y > height.value) continue
    if (!emphasis && n.r < 10) continue
    const label = compact(n.label, emphasis ? 12 : 7)
    const half = Math.min([...label].length * 6.7 + 5, width.value / 2 - 2)
    const x = Math.max(half, Math.min(width.value - half, n.x))
    const y = n.y + n.r + 17 > height.value - (x - half < 215 ? 65 : 8) ? n.y - n.r - 14 : n.y + n.r + 17
    if (
      n.id !== focusId.value &&
      (placed.some((l) => Math.abs(l.y - y) < 17 && Math.abs(l.x - x) < l.half + half) ||
        screen.value.some(
          (m) => m.id !== n.id && Math.abs(m.y - y + 4) < m.r + 7 && Math.abs(m.x - x) < m.r + half,
        ))
    )
      continue
    placed.push({ x, y, half })
    out.push({ x, y, id: n.id, label, emphasis })
  }
  return out
})

// Only visible labels need directory lookups. Keep the in-flight entries
// across pan, zoom and layout updates instead of re-queuing the graph.
const visibleNames = new Map<string, () => void>()
watch(labels, (shown) => {
  const next = new Set<string>()
  for (const node of shown) {
    const identity = positions.value.get(node.id)?.identity
    if (!identity) continue
    const key = JSON.stringify(identity)
    next.add(key)
    if (!visibleNames.has(key)) {
      const cancel = requestQQ(identity)
      if (cancel) visibleNames.set(key, cancel)
    }
    if (next.size >= 20) break
  }
  for (const [key, cancel] of visibleNames) {
    if (!next.has(key)) {
      cancel()
      visibleNames.delete(key)
    }
  }
})
onBeforeUnmount(() => visibleNames.forEach((cancel) => cancel()))

type Point = { x: number; y: number }
const pointers = new Map<number, Point>()
let drag: { node?: MapNode; initial: Point; moved: boolean } | undefined
const distance = ([a, b]: Point[]) => Math.hypot(a.x - b.x, a.y - b.y)
function point(event: PointerEvent) {
  const rect = view.value!.getBoundingClientRect()
  return { x: event.clientX - rect.left, y: event.clientY - rect.top }
}
function start(event: PointerEvent, id?: string) {
  if (event.button !== 0 || pointers.size >= 2) return
  const p = point(event)
  view.value!.setPointerCapture(event.pointerId)
  pointers.set(event.pointerId, p)
  drag = {
    initial: p,
    node: pointers.size === 1 ? layout.value.nodes.find((n) => n.id === id) : undefined,
    moved: pointers.size > 1,
  }
}
function move(event: PointerEvent) {
  const old = pointers.get(event.pointerId)
  if (!old || !drag) return
  const p = point(event)
  const previous = [...pointers.values()]
  pointers.set(event.pointerId, p)
  if (pointers.size === 2) {
    const pair = [...pointers.values()]
    scale(
      distance(pair) / Math.max(2, distance(previous)),
      (pair[0].x + pair[1].x) / 2,
      (pair[0].y + pair[1].y) / 2,
    )
    return
  }
  if (!drag.moved && distance([p, drag.initial]) < 4) return
  drag.moved = true
  if (drag.node) {
    drag.node.x += (p.x - old.x) / zoom.value
    drag.node.y += (p.y - old.y) / zoom.value
    triggerRef(layout)
  } else {
    tx.value += p.x - old.x
    ty.value += p.y - old.y
  }
}
function end(event: PointerEvent) {
  if (!pointers.has(event.pointerId)) return
  if (event.type === 'pointerup' && drag && !drag.moved) emit('select', drag.node?.id ?? '')
  pointers.delete(event.pointerId)
  if (!pointers.size) drag = undefined
}
function keyboard(e: KeyboardEvent) {
  if (e.key === '+') scale(1.2)
  else if (e.key === '-') scale(0.83)
  else if (e.key === 'Home') fit()
  else if (e.key === 'Escape') emit('select', '')
  else if (e.key === 'ArrowUp') ty.value += 35
  else if (e.key === 'ArrowDown') ty.value -= 35
  else if (e.key === 'ArrowLeft') tx.value += 35
  else if (e.key === 'ArrowRight') tx.value -= 35
  else return
  e.preventDefault()
}

watch(
  () => props.graph,
  async (graph) => {
    const id = ++sequence
    preparing.value = true
    const result = await arrange(graph, () => id !== sequence)
    if (!result || id !== sequence) return
    layout.value = result
    preparing.value = false
    fit()
  },
  { immediate: true },
)
onMounted(() => {
  observer = new ResizeObserver(([entry]) => {
    width.value = entry.contentRect.width
    height.value = entry.contentRect.height
    fit()
  })
  if (view.value) observer.observe(view.value)
})
onBeforeUnmount(() => {
  ++sequence
  observer?.disconnect()
})
</script>
<template>
  <div class="map-area">
    <svg
      ref="view"
      role="group"
      tabindex="0"
      aria-label="记忆图谱。方向键平移，加减键缩放，Home 复位"
      class="map-svg"
      :viewBox="'0 0 ' + width + ' ' + height"
      @wheel.prevent="wheel"
      @keydown="keyboard"
      @pointerdown="start($event)"
      @pointermove="move"
      @pointerup="end"
      @pointercancel="end"
      @lostpointercapture="end"
    >
      <g aria-hidden="true" class="edges">
        <line
          v-for="({ a, b, active }, i) of connections"
          :key="i"
          :x1="a.x"
          :x2="b.x"
          :y1="a.y"
          :y2="b.y"
          :class="{ on: active, muted: !!selected && !active }"
        />
      </g>
      <g
        v-for="n in screen"
        :key="n.id"
        class="node"
        role="button"
        :aria-label="n.label"
        :aria-pressed="selected === n.id"
        tabindex="0"
        :style="{ color: nodeColor[n.kind] }"
        :class="{ fade: selected && !highlighted.has(n.id) && hover !== n.id }"
        :transform="'translate(' + n.x + ',' + n.y + ')'"
        @pointerdown.stop="start($event, n.id)"
        @pointerenter="hover = n.id"
        @pointerleave="hover = ''"
        @keydown.enter.stop.prevent="emit('select', n.id)"
        @keydown.space.stop.prevent="emit('select', n.id)"
      >
        <title>{{ n.label }}</title>
        <circle :r="Math.max(n.r + 5, 12)" class="target" fill="transparent" />
        <circle
          v-if="n.id === focusId || path.includes(n.id)"
          :r="n.r + 7"
          fill="currentColor"
          fill-opacity=".17"
          stroke="currentColor"
          stroke-width="1.4"
        />
        <circle :r="n.r" fill="currentColor" stroke="var(--surface)" stroke-width="2.4" />
        <component
          v-if="n.r > 10"
          :is="icons[n.kind] ?? Box"
          :x="-n.r * 0.53"
          :y="-n.r * 0.53"
          :size="n.r * 1.06"
          stroke="var(--surface)"
        />
      </g>
      <g class="node-label" aria-hidden="true">
        <text
          v-for="n in labels"
          :key="n.id"
          :x="n.x"
          :y="n.y"
          text-anchor="middle"
          :class="{ faded: selected && !highlighted.has(n.id), bold: n.emphasis }"
        >
          {{ n.label }}
        </text>
      </g>
    </svg>
    <div v-if="preparing" class="preparing row"><LoaderCircle class="spin" />正在排列节点</div>
    <div class="map-controls row tight">
      <button class="icon-btn" type="button" aria-label="缩小" title="缩小" @click="scale(0.8)">
        <Minus />
      </button>
      <span>{{ Math.round(zoom * 100) }}%</span>
      <button class="icon-btn" type="button" aria-label="放大" title="放大" @click="scale(1.25)">
        <Plus />
      </button>
      <button class="icon-btn" type="button" aria-label="适合视口" title="适合视口" @click="fit">
        <Focus />
      </button>
      <button
        class="icon-btn"
        type="button"
        aria-label="聚焦选中节点"
        title="聚焦选中节点"
        :disabled="!selected"
        @click="focus(selected)"
      >
        <LocateFixed />
      </button>
    </div>
  </div>
</template>
<style scoped>
.map-area {
  position: relative;
  min-width: 0;
  min-height: 0;
  background-color: color-mix(in srgb, var(--subtle) 65%, var(--surface));
  background-image: radial-gradient(
    color-mix(in srgb, var(--soft) 23%, transparent) 0.8px,
    transparent 0.8px
  );
  background-size: 19px 19px;
  border-radius: 16px;
  overflow: hidden;
}
.map-svg {
  width: 100%;
  height: 100%;
  position: absolute;
  inset: 0;
  touch-action: none;
  user-select: none;
  cursor: grab;
}
.map-svg:active {
  cursor: grabbing;
}
.map-svg:focus-visible {
  outline-offset: -3px;
  border-radius: 16px;
}
.edges line {
  stroke: color-mix(in srgb, var(--plot-gray) 58%, transparent);
  stroke-width: 1.3;
}
.edges line.on {
  stroke: var(--primary);
  stroke-width: 2.2;
}
.edges line.muted {
  opacity: 0.38;
}
.node {
  cursor: pointer;
  transition: opacity var(--ease);
}
.node .lucide {
  width: revert-layer;
  height: revert-layer;
}
.node.fade {
  opacity: 0.36;
}
.node:focus-visible {
  outline: none;
  opacity: 1;
}
.node:focus-visible .target {
  stroke: var(--primary);
  stroke-width: 2px;
}
.node-label {
  pointer-events: none;
  fill: var(--text);
  font-size: 12px;
  font-weight: 540;
  stroke: var(--subtle);
  stroke-width: 4px;
  paint-order: stroke;
}
.node-label text.faded {
  opacity: 0.45;
}
.node-label text.bold {
  font-weight: 680;
  opacity: 1;
}
.map-controls,
.preparing {
  position: absolute;
  bottom: 12px;
  left: 12px;
  background: var(--glass);
  padding: 5px;
  border-radius: 13px;
  box-shadow: var(--shadow);
  color: var(--muted);
  font-size: 12px;
  border: 1px solid var(--line);
}
.preparing {
  top: 12px;
  bottom: auto;
  padding: 10px;
}
.map-controls .icon-btn {
  border: none;
  width: 33px;
  min-height: 33px;
  background: transparent;
}
.map-controls .icon-btn:hover {
  background: var(--tint);
}
.map-controls span {
  min-width: 35px;
  text-align: center;
}
</style>
