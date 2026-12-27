<script lang="ts">
import {
  BookOpen,
  Box,
  BriefcaseBusiness,
  CalendarDays,
  HeartHandshake,
  MapPin,
  Tag,
  UserRound,
  UsersRound,
} from '@lucide/vue'
export const graphIcons = {
  person: UserRound,
  group: UsersRound,
  event: CalendarDays,
  place: MapPin,
  project: BriefcaseBusiness,
  topic: Tag,
  relation: HeartHandshake,
  memory: BookOpen,
}
</script>
<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, shallowRef, triggerRef, watch } from 'vue'
import { Focus, LoaderCircle, LocateFixed, Minus, Plus } from '@lucide/vue'
import { arrange, nodeColor, nodeLabel, type MapNode, type MapEdge } from '../network'
import type { Graph } from '../types'
import { compact } from '../format'
import { isQQ, requestQQ } from '../qq'

const props = defineProps<{
  graph: Graph
  selected: string
  neighbors: string[]
  path: string[]
  witnesses: string[]
}>()
const emit = defineEmits<{ select: [id: string] }>()
const view = ref<SVGSVGElement>()
const scene = ref<SVGGElement>()
const width = ref(760)
const height = ref(530)
const layout = shallowRef<{ nodes: MapNode[]; edges: MapEdge[] }>({ nodes: [], edges: [] })
const preparing = ref(true)
const zoom = ref(1)
const portrait = ref(false)
const tx = ref(0)
const ty = ref(0)
const hover = ref('')
let observer: ResizeObserver | undefined
let sequence = 0

// Transform the scene once per frame. Reflow labels and hit targets at rest.
let frame = 0
let settle: ReturnType<typeof setTimeout> | undefined
let dx = 0
let dy = 0
let ratio = 1
let movedNode = false
function draw() {
  frame = 0
  if (movedNode) {
    triggerRef(layout)
    movedNode = false
  }
  if (dx || dy || ratio !== 1)
    scene.value?.setAttribute('transform', `translate(${dx} ${dy}) scale(${ratio})`)
  else scene.value?.removeAttribute('transform')
}
function commitView() {
  clearTimeout(settle)
  if (frame) cancelAnimationFrame(frame)
  frame = 0
  if (movedNode) {
    triggerRef(layout)
    movedNode = false
  }
  scene.value?.removeAttribute('transform')
  if (!dx && !dy && ratio === 1) return
  tx.value = tx.value * ratio + dx
  ty.value = ty.value * ratio + dy
  zoom.value *= ratio
  dx = dy = 0
  ratio = 1
}
function preview(x: number, y: number, factor: number, panX = 0, panY = 0) {
  const next = Math.max(0.09 / zoom.value, Math.min(3.2 / zoom.value, ratio * factor))
  dx = x + ((dx - x) * next) / ratio + panX
  dy = y + ((dy - y) * next) / ratio + panY
  ratio = next
  if (ratio > 2.5 || ratio < 0.4) commitView()
  else if (!frame) frame = requestAnimationFrame(draw)
}

function fit() {
  commitView()
  const ns = layout.value.nodes
  if (!ns.length) return
  const minX = Math.min(...ns.map((n) => n.x - n.r))
  const maxX = Math.max(...ns.map((n) => n.x + n.r))
  const minY = Math.min(...ns.map((n) => n.y - n.r))
  const maxY = Math.max(...ns.map((n) => n.y + n.r))
  const narrow = width.value < 520
  const w = width.value - (narrow ? 46 : 108)
  const h = height.value - (narrow ? 104 : 122)
  const normal = Math.min(w / (maxX - minX), h / (maxY - minY))
  const swapped = Math.min(w / (maxY - minY), h / (maxX - minX))
  // Reuse the same positions in a tall viewport without running the forces again.
  portrait.value = narrow && swapped > normal * 1.08
  zoom.value = Math.max(0.09, Math.min(1.3, portrait.value ? swapped : normal))
  const cx = ((minX + maxX) * zoom.value) / 2
  const cy = ((minY + maxY) * zoom.value) / 2
  tx.value = width.value / 2 - (portrait.value ? cy : cx)
  ty.value = height.value / 2 - (portrait.value ? cx : cy) - (narrow ? 21 : 0)
}
function focus(id: string) {
  commitView()
  const n = layout.value.nodes.find((v) => v.id === id)
  if (!n) return
  zoom.value = Math.max(zoom.value, 1)
  tx.value = width.value / 2 - (portrait.value ? n.y : n.x) * zoom.value
  ty.value = height.value / 2 - (portrait.value ? n.x : n.y) * zoom.value
}
defineExpose({ focus, fit })
function scale(multiplier: number, x = width.value / 2, y = height.value / 2) {
  commitView()
  const next = Math.max(0.09, Math.min(3.2, zoom.value * multiplier))
  tx.value = x - ((x - tx.value) * next) / zoom.value
  ty.value = y - ((y - ty.value) * next) / zoom.value
  zoom.value = next
}
function wheel(event: WheelEvent) {
  if (pointers.size || !event.deltaY) return
  const box = view.value!.getBoundingClientRect()
  preview(event.clientX - box.left, event.clientY - box.top, Math.exp(-Math.sign(event.deltaY) * 0.14))
  clearTimeout(settle)
  settle = setTimeout(commitView, 110)
}

const screen = computed(() =>
  layout.value.nodes.map((n) => {
    const x = (portrait.value ? n.y : n.x) * zoom.value + tx.value
    const y = (portrait.value ? n.x : n.y) * zoom.value + ty.value
    const r = Math.max(5, Math.min(40, n.r * Math.pow(zoom.value, 0.6)))
    return { ...n, label: nodeLabel(n), x, y, r }
  }),
)
const positions = computed(() => new Map(screen.value.map((n) => [n.id, n])))
const highlighted = computed(
  () =>
    new Set(props.path.length ? [...props.path, ...props.witnesses] : [props.selected, ...props.neighbors]),
)
const focusId = computed(() => hover.value || props.selected)
const pathStep = computed(() => new Map(props.path.map((id, index) => [id, index])))
const witnessSet = computed(() => new Set(props.witnesses))
const connections = computed(() =>
  layout.value.edges.map((e) => {
    const a = positions.value.get(e.source.id)!
    const b = positions.value.get(e.target.id)!
    let active = !!focusId.value && (a.id === focusId.value || b.id === focusId.value)
    if (props.path.length) {
      const from = pathStep.value.get(a.id)
      const to = pathStep.value.get(b.id)
      active =
        (from != null && to != null && Math.abs(from - to) === 1) ||
        (from != null && witnessSet.value.has(b.id)) ||
        (to != null && witnessSet.value.has(a.id))
    }
    return { a, b, active, kind: e.kind, width: Math.min(3.4, 1.25 + Math.log2(e.count || 1) * 0.6) }
  }),
)
const labels = computed(() => {
  const priority = (n: MapNode) =>
    n.id === focusId.value
      ? 10000
      : highlighted.value.has(n.id)
        ? 1000 + n.degree
        : n.degree + (n.kind === 'group' ? 90 : n.kind === 'person' ? 12 : n.kind === 'memory' ? 0 : 4)
  const placed: { x: number; y: number; half: number }[] = []
  const out: { id: string; x: number; y: number; label: string; emphasis: boolean }[] = []
  for (const n of [...screen.value].sort((a, b) => priority(b) - priority(a))) {
    const emphasis = n.id === focusId.value || pathStep.value.has(n.id) || witnessSet.value.has(n.id)
    if (n.x < 0 || n.x > width.value || n.y < 0 || n.y > height.value) continue
    if (!emphasis && n.r < 10) continue
    const label = compact(n.label, emphasis ? 12 : 7)
    const half = Math.min([...label].length * 6.7 + 5, width.value / 2 - 2)
    const x = Math.max(half, Math.min(width.value - half, n.x))
    const spots = [
      { x, y: n.y + n.r + 15 },
      { x, y: n.y - n.r - 8 },
    ]
    if (n.kind === 'group' || emphasis) {
      for (const shift of [-half * 0.58, half * 0.58]) {
        spots.push({ x: x + shift, y: spots[0].y }, { x: x + shift, y: spots[1].y })
      }
      spots.push({ x: n.x - n.r - half - 4, y: n.y + 4 }, { x: n.x + n.r + half + 4, y: n.y + 4 })
    }
    const safe = spots.filter(
      ({ x, y }) =>
        x >= half && x <= width.value - half && y >= 13 && y <= height.value - (x - half < 215 ? 65 : 8),
    )
    const spot =
      safe.find(
        ({ x, y }) =>
          !placed.some((l) => Math.abs(l.y - y) < 17 && Math.abs(l.x - x) < l.half + half) &&
          !screen.value.some(
            (m) =>
              m.id !== n.id &&
              Math.max(0, Math.abs(m.y - y + 4) - 7) ** 2 + Math.max(0, Math.abs(m.x - x) - half) ** 2 <
                m.r ** 2,
          ),
      ) ?? (n.id === focusId.value ? safe[0] : undefined)
    if (!spot) continue
    placed.push({ ...spot, half })
    out.push({ ...spot, id: n.id, label, emphasis })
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
    if (!identity || !isQQ(identity)) continue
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
  commitView()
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
    preview(
      (previous[0].x + previous[1].x) / 2,
      (previous[0].y + previous[1].y) / 2,
      distance(pair) / Math.max(2, distance(previous)),
      (p.x - old.x) / 2,
      (p.y - old.y) / 2,
    )
    return
  }
  if (!drag.moved && distance([p, drag.initial]) < 4) return
  drag.moved = true
  if (drag.node) {
    const horizontal = (p.x - old.x) / zoom.value
    const vertical = (p.y - old.y) / zoom.value
    drag.node.x += portrait.value ? vertical : horizontal
    drag.node.y += portrait.value ? horizontal : vertical
    movedNode = true
    if (!frame) frame = requestAnimationFrame(draw)
  } else {
    preview(0, 0, 1, p.x - old.x, p.y - old.y)
  }
}
function end(event: PointerEvent) {
  if (!pointers.has(event.pointerId)) return
  commitView()
  if (event.type === 'pointerup' && drag && !drag.moved) emit('select', drag.node?.id ?? '')
  pointers.delete(event.pointerId)
  if (!pointers.size) drag = undefined
}
function keyboard(e: KeyboardEvent) {
  commitView()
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
  clearTimeout(settle)
  cancelAnimationFrame(frame)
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
      <g ref="scene">
        <g aria-hidden="true" class="edges">
          <line
            v-for="({ a, b, active, kind, width }, i) of connections"
            :key="i"
            v-memo="[a.x, a.y, b.x, b.y, active, kind, width, !!selected]"
            :x1="a.x"
            :x2="b.x"
            :y1="a.y"
            :y2="b.y"
            :class="[kind, { on: active, muted: !!selected && !active }]"
            :style="{ strokeWidth: active ? Math.max(width, 2.5) : width }"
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
            v-if="n.id === focusId || pathStep.has(n.id) || witnessSet.has(n.id)"
            :r="n.r + 7"
            fill="currentColor"
            fill-opacity=".17"
            stroke="currentColor"
            stroke-width="1.4"
          />
          <circle :r="n.r" fill="currentColor" stroke="var(--surface)" stroke-width="2.4" />
          <component
            v-if="n.r > 10"
            :is="graphIcons[n.kind] ?? Box"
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
      </g>
    </svg>
    <div v-if="preparing" class="preparing row"><LoaderCircle class="spin" />正在排列节点</div>
    <div class="map-controls row tight">
      <UiButton class="icon-btn" type="button" aria-label="缩小" title="缩小" @click="scale(0.8)">
        <Minus />
      </UiButton>
      <span>{{ Math.round(zoom * 100) }}%</span>
      <UiButton class="icon-btn" type="button" aria-label="放大" title="放大" @click="scale(1.25)">
        <Plus />
      </UiButton>
      <UiButton class="icon-btn" type="button" aria-label="适合视口" title="适合视口" @click="fit">
        <Focus />
      </UiButton>
      <UiButton
        class="icon-btn"
        type="button"
        aria-label="聚焦选中节点"
        title="聚焦选中节点"
        :disabled="!selected"
        @click="focus(selected)"
      >
        <LocateFixed />
      </UiButton>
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
  background-size: 18px 18px;
  border: 1px solid var(--line);
  border-radius: 18px;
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
.edges .origin {
  stroke: color-mix(in srgb, var(--plot-gray) 24%, transparent);
}
.edges .coevent {
  stroke: color-mix(in srgb, var(--plot-blue) 68%, transparent);
}
.edges .appearance {
  stroke: color-mix(in srgb, var(--plot-teal) 46%, transparent);
}
.edges .shared {
  stroke: var(--plot-teal);
  stroke-dasharray: 6 4;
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
.map-svg .node:focus {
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
  border-radius: 999px;
  box-shadow: var(--ui-pop);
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
  border-radius: 50%;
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
