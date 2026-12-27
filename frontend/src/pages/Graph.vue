<script setup lang="ts">
import Choice from '../components/Choice.vue'
import { isQQ } from '../qq'
import QQBadge from '../components/QQBadge.vue'
import { computed, nextTick, ref, shallowRef, watch } from 'vue'
import {
  ArrowRight,
  BookOpen,
  ChevronRight,
  ChevronLeft,
  Orbit,
  UsersRound,
  Expand,
  Filter,
  LocateFixed,
  Network,
  Route,
  Search,
  X,
} from '@lucide/vue'
import { post, useLoad } from '../api'
import { compact } from '../format'
import { adjacency, nodeColor, nodeLabel, shortestPath } from '../network'
import { nodeKinds, type GraphEdge, type NodeKind, type Routes } from '../types'
import { changed, refreshing, personaName, personaOptions, route, showMemory } from '../workspace'
import NetworkMap, { graphIcons } from '../components/NetworkMap.vue'
import State from '../components/State.vue'

const q = ref('')
const persona = ref(route.value.filters?.persona_id || '')
const ranked = ref(true)
const user = ref('')
const group = ref('')
const compactMode = ref(false)
const limit = ref(80)
const selected = ref(route.value.graphFocus ?? '')
const target = ref('')
const category = ref<NodeKind>()
const filters = ref(false)
const map = ref<InstanceType<typeof NetworkMap>>()
const params = shallowRef<Routes['graph'][0]>({
  limit: limit.value,
  focus: route.value.graphFocus,
  persona_id: persona.value || undefined,
})
const countFilters = computed(
  () =>
    [
      params.value.persona_id,
      params.value.user_id,
      params.value.group_id,
      params.value.limit !== 80,
    ].filter(Boolean).length,
)
const sources = ref<HTMLElement>()
const inspector = ref<HTMLElement>()
watch(selected, () => inspector.value?.scrollTo({ top: 0 }), { flush: 'post' })
const graph = useLoad((signal) => post('graph', params.value, signal))
const relationships = computed(() => {
  const edges = graph.value?.edges.filter((e) => e.memory_ids?.length) ?? []
  const ids = new Set(edges.flatMap((e) => [e.source, e.target]))
  return {
    nodes: graph.value?.nodes.filter((n) => ids.has(n.id)) ?? [],
    edges,
    truncated: !!graph.value?.truncated,
  }
})
const visible = computed(() =>
  compactMode.value && relationships.value.nodes.length ? relationships.value : graph.value,
)
const byId = computed(
  () => new Map(visible.value?.nodes.map((n) => [n.id, { ...n, label: nodeLabel(n) }]) ?? []),
)
function locations(exclude: string, placeholder: string) {
  return [
    { value: '', label: placeholder },
    ...nodes.value
      .filter((n) => n.id !== exclude)
      .map((n) => ({
        value: n.id,
        label: nodeKinds[n.kind] + ' · ' + compact(n.label, 25),
        hint: n.kind === 'group' ? n.identity?.group_id : n.identity?.user_id,
        group: n.kind === 'group',
        identity: n.identity,
      })),
  ]
}
const nodes = computed(() => {
  const rank = (kind: NodeKind) => (kind === 'group' ? 0 : kind === 'person' ? 1 : 2)
  return [...byId.value.values()].sort(
    (a, b) => rank(a.kind) - rank(b.kind) || a.label.localeCompare(b.label, 'zh-CN'),
  )
})
const selectedNode = computed(() => byId.value.get(selected.value))
const locationOptions = computed(() => locations('', '定位节点'))
const targetOptions = computed(() => locations(selected.value, '选择终点'))
const neighbors = computed(() => adjacency(visible.value?.edges ?? []))
const directory = computed(() =>
  ranked.value
    ? [...nodes.value].sort(
        (a, b) => (neighbors.value.get(b.id)?.size || 0) - (neighbors.value.get(a.id)?.size || 0),
      )
    : nodes.value,
)
const links = computed(() => {
  const result = new Map<string, GraphEdge>()
  for (const edge of visible.value?.edges ?? []) {
    if (edge.source === selected.value) result.set(edge.target, edge)
    else if (edge.target === selected.value) result.set(edge.source, edge)
  }
  return result
})
const children = computed(() =>
  [...links.value.keys()]
    .filter((k) => byId.value.has(k))
    .sort((a, b) => (links.value.get(b)?.count ?? 0) - (links.value.get(a)?.count ?? 0)),
)
const path = computed(() => shortestPath(selected.value, target.value, neighbors.value))
const evidence = computed(() => links.value.get(target.value))
const witnesses = computed(
  () => evidence.value?.via ?? evidence.value?.memory_ids?.map((id) => 'm:memory:' + id) ?? [],
)
const records = computed(
  () => new Map(graph.value?.nodes.filter((n) => n.id.startsWith('m:')).map((n) => [n.memory_id, n])),
)
function toggleMode() {
  compactMode.value = !compactMode.value
  choose(byId.value.has(selected.value) ? selected.value : '')
}
async function showLink(id: string) {
  target.value = id
  map.value?.fit()
  await nextTick()
  sources.value?.scrollIntoView({ block: 'nearest' })
}
function choose(id: string, focus = false) {
  selected.value = id
  target.value = ''
  if (focus) map.value?.focus(id)
}
async function selectOnMap(id: string) {
  choose(id)
  if (!id || !window.matchMedia('(max-width:780px)').matches) return
  await nextTick()
  inspector.value?.querySelector('.selected')?.scrollIntoView({ block: 'nearest' })
}
async function fetchGraph(focus?: string) {
  const request = {
    q: focus ? undefined : q.value || undefined,
    kind: category.value,
    focus,
    limit: limit.value,
    persona_id: persona.value || undefined,
    user_id: user.value || undefined,
    group_id: group.value || undefined,
  }
  params.value = request
  filters.value = false
  choose('')
  await graph.run(true)
  if (params.value !== request) return
  if (compactMode.value && !relationships.value.nodes.length) compactMode.value = false
  const next =
    focus ||
    nodes.value.find(
      (n) => request.q && (n.kind === 'group' ? n.identity?.group_id : n.identity?.user_id) === request.q,
    )?.id ||
    nodes.value.find((n) => request.q && n.label.includes(request.q))?.id
  if (next && byId.value.has(next)) choose(next)
}
function reset() {
  q.value = ''
  persona.value = ''
  user.value = ''
  group.value = ''
  limit.value = 80
  compactMode.value = false
  category.value = undefined
  void fetchGraph()
}
function setKind(kind: NodeKind) {
  compactMode.value = false
  category.value = category.value === kind ? undefined : kind
  void fetchGraph()
}
watch([changed, refreshing], async () => {
  if (!(await graph.run(true))) return
  if (!byId.value.has(selected.value)) choose('')
  else if (!byId.value.has(target.value)) target.value = ''
})
</script>
<template>
  <div class="page explorer">
    <header class="page-head">
      <div class="row wrap title">
        <h1>记忆图谱</h1>
        <span v-if="visible" class="badge indigo"
          >{{ nodes.length }} 个节点 · {{ visible.edges.length }} 条连线</span
        >
        <span class="badge amber" v-if="visible?.truncated">仅显示局部</span>
      </div>
      <div v-if="relationships.edges.length" v-rail class="segment" role="group" aria-label="图谱展示方式">
        <UiButton :aria-pressed="!compactMode" @click="compactMode && toggleMode()"
          ><Orbit />全部节点</UiButton
        >
        <UiButton
          :aria-pressed="compactMode"
          aria-label="只看人物与群聊"
          @click="!compactMode && toggleMode()"
          ><UsersRound />只看人物与群聊</UiButton
        >
      </div>
    </header>
    <section class="graph-box">
      <div class="canvas" :aria-busy="graph.busy">
        <div class="panel atlas">
          <form class="criteria" @submit.prevent="fetchGraph()">
            <div class="row controls">
              <div class="search grow">
                <Search /><UiInput
                  type="search"
                  v-model.trim="q"
                  maxlength="256"
                  aria-label="搜索图谱"
                  placeholder="搜索人物、群号、项目或记忆"
                />
              </div>
              <UiButton type="submit" class="btn primary" :disabled="graph.busy">搜索</UiButton>
              <UiButton
                type="button"
                class="btn range"
                :class="{ applied: countFilters }"
                aria-label="范围与数量"
                :aria-expanded="filters"
                aria-controls="graph-options"
                @click="filters = !filters"
                ><Filter /><span>范围与数量</span><i v-if="countFilters">{{ countFilters }}</i></UiButton
              >
            </div>
            <div class="expand" :class="{ open: filters }" :inert="!filters" id="graph-options">
              <div>
                <div class="input-line">
                  <label class="field"
                    >人格 ID<Choice v-model="persona" free :options="personaOptions()"
                  /></label>
                  <label class="field"
                    >用户 ID<UiInput type="text" v-model.trim="user" maxlength="256" placeholder="全部用户"
                  /></label>
                  <label class="field"
                    >群聊 ID<UiInput
                      type="text"
                      v-model.trim="group"
                      maxlength="256"
                      placeholder="全部群聊"
                  /></label>
                  <label class="field"
                    >最多显示节点<Choice
                      v-model="limit"
                      :options="[30, 50, 80, 120, 180, 250].map((n) => ({ value: n, label: n + ' 个' }))"
                  /></label>
                  <UiButton class="btn" type="submit" :disabled="graph.busy">应用</UiButton>
                </div>
              </div>
            </div>
            <div class="kinds" role="group" aria-label="按节点类型筛选">
              <UiButton
                type="button"
                title="清除搜索与过滤"
                :aria-pressed="!category && !countFilters && !params.q"
                @click="reset"
                :disabled="graph.busy"
                >全部</UiButton
              >
              <UiButton
                type="button"
                v-for="(label, k) of nodeKinds"
                :key="k"
                :aria-pressed="category === k"
                @click="setKind(k)"
                :disabled="graph.busy"
              >
                <i class="dot" :style="{ background: nodeColor[k] }" />{{ label }}
              </UiButton>
            </div>
            <div v-if="countFilters || params.q || params.focus" class="active-limits row wrap">
              <span v-if="params.focus" class="grow">正在查看所选节点附近的关联</span>
              <span v-else-if="params.q" class="ellipsis" :title="params.q">搜索 · {{ params.q }}</span>
              <span v-if="params.persona_id" class="ellipsis"
                >角色 · {{ personaName(params.persona_id) }}</span
              >
              <span v-if="params.user_id" class="ellipsis">用户 · {{ params.user_id }}</span>
              <span v-if="params.group_id" class="ellipsis">群聊 · {{ params.group_id }}</span>
              <span v-if="params.limit !== 80">最多 {{ params.limit }} 个节点</span>
              <UiButton v-if="params.focus" type="button" class="link" @click="fetchGraph()"
                >返回搜索结果</UiButton
              >
              <UiButton v-else class="link" type="button" @click="reset"><X />清除筛选</UiButton>
            </div>
          </form>
          <State v-if="!graph.value" :busy="graph.busy" :error="graph.error" @retry="graph.run()" />
          <State
            v-else-if="!nodes.length"
            title="没有匹配的节点"
            hint="为记忆添加关联人物、项目或地点，就能在这里查看它们的关系。"
          >
            <template #icon><Network /></template>
            <UiButton class="link" @click="reset">清除条件</UiButton>
          </State>
          <template v-else-if="visible">
            <NetworkMap
              ref="map"
              :graph="visible"
              :selected="selected"
              :neighbors="children"
              :path="path"
              :witnesses="witnesses"
              :inert="graph.busy"
              @select="selectOnMap"
            />
            <div class="foot row between wrap">
              <div class="legend row wrap" v-if="relationships.edges.length">
                <span>共同事件</span><span>群内记录</span><span>跨群参与</span>
              </div>
              <small class="muted">拖动平移 · 滚轮或双指缩放</small>
            </div>
          </template>
        </div>
        <aside class="panel map-menu" v-if="nodes.length" :inert="graph.busy" aria-label="节点与关联">
          <div class="index-head">
            <div class="row between">
              <h2 class="row">
                <span class="icon-tile"><Network /></span>{{ selectedNode ? '节点详情' : '节点索引' }}
              </h2>
              <UiButton v-if="selectedNode" class="link" aria-label="取消选择" @click="choose('')"
                ><ChevronLeft />返回索引</UiButton
              >
              <div class="segment" v-else v-rail role="group" aria-label="排序">
                <UiButton :aria-pressed="ranked" @click="ranked = true">关联数</UiButton>
                <UiButton :aria-pressed="!ranked" @click="ranked = false">名称</UiButton>
              </div>
            </div>
            <Choice
              aria-label="定位节点"
              :model-value="selected"
              @change="choose($event, true)"
              searchable
              :options="locationOptions"
            >
              <template #prefix><LocateFixed class="soft" aria-hidden="true" /></template>
            </Choice>
          </div>
          <section class="inspector stack" ref="inspector" v-if="selectedNode">
            <div class="selected stack">
              <div class="row tight">
                <span class="node-kind"
                  ><i class="dot" :style="{ background: nodeColor[selectedNode.kind] }" />{{
                    nodeKinds[selectedNode.kind]
                  }}</span
                >
                <small class="muted">{{ children.length }} 个关联</small>
              </div>
              <h2 v-if="selectedNode.identity && isQQ(selectedNode.identity)">
                <QQBadge
                  :identity="selectedNode.identity"
                  :group="selectedNode.kind === 'group'"
                  :size="28"
                  show-id
                />
              </h2>
              <h2 v-else-if="!selectedNode.id.startsWith('m:') || !selectedNode.detail">
                {{ compact(selectedNode.label, 160) }}
              </h2>
              <small
                v-if="
                  selectedNode.kind === 'person' &&
                  selectedNode.identity &&
                  !isQQ(selectedNode.identity) &&
                  selectedNode.label !== selectedNode.identity.user_id
                "
                class="hint"
                >用户 ID {{ selectedNode.identity.user_id }}</small
              >
              <p
                class="pre"
                :class="{ muted: !selectedNode.id.startsWith('m:') }"
                v-if="
                  selectedNode.detail &&
                  (selectedNode.id.startsWith('m:') || selectedNode.detail !== selectedNode.label)
                "
              >
                {{ selectedNode.detail }}
              </p>
              <UiButton
                type="button"
                class="btn primary"
                v-if="selectedNode.memory_id"
                @click="showMemory(selectedNode.memory_id)"
              >
                <BookOpen />查看记忆
              </UiButton>
              <div class="row wrap tight">
                <UiButton type="button" class="btn small grow" @click="map?.focus(selected)">
                  <LocateFixed />聚焦
                </UiButton>
                <UiButton type="button" class="btn small grow" @click="fetchGraph(selected)">
                  <Expand />展开关联
                </UiButton>
              </div>
            </div>
            <div class="path-lookup">
              <label class="field"
                ><span class="row"><Route class="accent" />查看路径</span>
                <Choice v-model="target" searchable @change="map?.fit()" :options="targetOptions" />
              </label>
              <div v-if="target" class="route" role="status">
                <p v-if="!path.length" class="hint">当前显示的节点中没有连通路径</p>
                <ol v-else>
                  <li v-for="(id, i) in path" :key="id">
                    <small v-if="i"
                      >{{ neighbors.get(path[i - 1])?.get(id) || '关联' }} <ArrowRight
                    /></small>
                    <UiButton type="button" @click="map?.focus(id)">
                      {{ compact(byId.get(id)?.label || '', 22) }}
                    </UiButton>
                  </li>
                </ol>
                <section
                  v-if="evidence?.memory_ids?.length"
                  ref="sources"
                  class="sources inset stack tight"
                >
                  <h3>关联依据</h3>
                  <p v-if="evidence.kind === 'shared'" class="hint">
                    当前图中有 {{ evidence.count }} 位共同参与者，列出前
                    {{ evidence.via?.length }} 位在两群的记忆
                  </p>
                  <p v-else class="hint">
                    当前图中有 {{ evidence.count }} 条{{ evidence.label }}，最多列出 3 条
                  </p>
                  <template v-for="(id, i) in evidence.memory_ids" :key="i + '-' + id">
                    <UiButton
                      v-if="evidence.via && i % 2 === 0"
                      type="button"
                      class="row"
                      @click="choose(evidence.via[i / 2], true)"
                    >
                      <LocateFixed />{{ byId.get(evidence.via[i / 2])?.label }}
                    </UiButton>
                    <UiButton type="button" class="row" @click="showMemory(id)">
                      <BookOpen /><span
                        ><b v-if="evidence.kind === 'shared'"
                          >{{ byId.get(i % 2 ? evidence.target : evidence.source)?.label }} · </b
                        >{{ compact(records.get(id)?.detail || '查看记忆', 60) }}</span
                      >
                    </UiButton>
                  </template>
                </section>
              </div>
            </div>
            <div class="connections">
              <h3>
                直接关联 <small class="muted">{{ children.length }}</small>
              </h3>
              <p v-if="!children.length" class="hint">当前图中暂无直接关联，可以展开关联继续查找。</p>
              <div class="links">
                <div class="row tight neighbor" v-for="id in children" :key="id">
                  <UiButton class="row grow" @click="choose(id, true)">
                    <i class="dot" :style="{ background: nodeColor[byId.get(id)!.kind] }" />
                    <span class="grow ellipsis" :title="byId.get(id)!.label">{{
                      byId.get(id)!.label
                    }}</span>
                    <small>{{ neighbors.get(selected)?.get(id) }}</small><ChevronRight />
                  </UiButton>
                  <UiButton
                    v-if="links.get(id)?.memory_ids"
                    class="icon-btn ghost"
                    :aria-label="'查看关联依据 · ' + byId.get(id)?.label"
                    title="查看关联依据"
                    @click="showLink(id)"
                  >
                    <BookOpen />
                  </UiButton>
                </div>
              </div>
            </div>
          </section>
          <section class="inspector stack" v-else>
            <p class="hint">先选一个起点，再选终点看关联路径。</p>
            <div class="links index">
              <UiButton v-for="n in directory" :key="n.id" class="row" @click="choose(n.id, true)">
                <span class="symbol" :style="{ '--mark': nodeColor[n.kind] }"
                  ><component :is="graphIcons[n.kind]"
                /></span>
                <span class="grow ellipsis" :title="n.label">{{ n.label }}</span>
                <small>{{ neighbors.get(n.id)?.size || 0 }} 个关联</small><ChevronRight />
              </UiButton>
            </div>
          </section>
        </aside>
      </div>
    </section>
  </div>
</template>
<style scoped>
.title {
  gap: 12px;
}
.explorer .page-head {
  align-items: center;
}
.explorer .segment button svg {
  width: 16px;
  height: 16px;
}
.canvas {
  display: grid;
  grid-template-columns: minmax(0, 1fr) clamp(300px, 28vw, 345px);
  gap: var(--gap);
  align-items: stretch;
  --size: clamp(480px, calc(100dvh - 274px), 840px);
}
.canvas:not(:has(.map-menu)) {
  grid-template-columns: minmax(0, 1fr);
}
.atlas {
  display: grid;
  grid-template-rows: auto minmax(336px, 1fr) auto;
  min-height: var(--size);
  gap: 13px;
  padding: 18px;
}
.criteria {
  display: grid;
  min-width: 0;
  gap: 0;
}
.atlas .search input {
  border-radius: 999px;
}
.atlas .controls {
  gap: 9px;
}
.range {
  position: relative;
}
.range.applied,
.range[aria-expanded='true'] {
  border-color: var(--berry);
  color: var(--brand);
  background: var(--tint);
}
.range i {
  display: inline-grid;
  place-items: center;
  position: absolute;
  right: 0;
  top: -9px;
  min-width: 20px;
  height: 20px;
  border-radius: 999px;
  font-style: normal;
  font-size: 11px;
  background: var(--primary);
  color: var(--surface);
}
.expand {
  display: grid;
  grid-template-rows: 0fr;
  opacity: 0;
  transition:
    grid-template-rows 0.32s var(--ease-smooth),
    opacity 180ms;
}
.expand.open {
  grid-template-rows: 1fr;
  opacity: 1;
}
.expand > div {
  overflow: hidden;
  min-height: 0;
}
.input-line {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr)) auto;
  padding: 13px;
  gap: 9px;
  margin: 14px 0 3px;
  border-radius: 16px;
  align-items: end;
  background: var(--subtle);
}
.input-line .field {
  min-width: 0;
}
.kinds {
  display: flex;
  align-items: center;
  gap: 5px;
  flex-wrap: wrap;
  margin-top: 12px;
}
.kinds button {
  min-height: 32px;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  font-size: 13px;
  color: var(--muted);
  padding: 5px 9px;
  border-radius: 999px;
}
.kinds .dot {
  width: 9px;
  height: 9px;
}
.kinds button:hover {
  background: var(--subtle);
}
.kinds button[aria-pressed='true'] {
  color: var(--brand);
  font-weight: 620;
  background: var(--tint);
}
.active-limits {
  margin-top: 9px;
  gap: 6px 12px;
  min-width: 0;
  font-size: 12px;
  color: var(--muted);
}
.active-limits span {
  max-width: 100%;
}
.active-limits .link {
  margin-inline-start: auto;
  min-height: 28px;
  font-size: 12px;
}
.foot {
  padding-inline: 4px;
  gap: 6px 12px;
}
.legend {
  gap: 8px 15px;
  color: var(--muted);
  font-size: 12px;
}
.legend span {
  display: flex;
  gap: 6px;
  align-items: center;
}
.legend span::before {
  content: '';
  width: 18px;
  border-top: 2px solid var(--plot-teal);
}
.legend span:first-child::before {
  border-color: var(--plot-blue);
}
.legend span:last-child::before {
  border-style: dashed none none;
}
.map-menu {
  display: flex;
  flex-direction: column;
  gap: 12px;
  height: 0;
  min-height: 100%;
  padding: 20px;
}
.index-head {
  display: grid;
  gap: 15px;
  flex: none;
}
.index-head h2 {
  font-size: 17px;
  gap: 8px;
}
.index-head .icon-tile {
  width: 32px;
  height: 32px;
}
.index-head .icon-tile svg {
  width: 17px;
  height: 17px;
}
.index-head .segment {
  padding: 3px;
  gap: 0;
}
.index-head .segment button {
  font-size: 12px;
  padding-inline: 10px;
  min-height: 29px;
}
.index-head .link {
  font-size: 13px;
}
.inspector {
  font-size: 13px;
  overflow-y: auto;
  min-height: 0;
  gap: 13px;
  overscroll-behavior: contain;
  margin-inline: -6px;
  padding: 0 6px;
  outline-offset: 3px;
}
.inspector > * {
  flex: none;
}
.inspector .hint {
  font-size: 13px;
}
.inspector .pre {
  max-height: 130px;
  overflow: auto;
  line-height: 1.75;
  overflow-wrap: anywhere;
}
.inspector .selected {
  background: linear-gradient(145deg, var(--tint), var(--subtle));
  padding: 14px;
  border-radius: 16px;
  gap: 9px;
}
.selected h2 {
  font-size: 17px;
  line-height: 1.5;
}
.selected .btn.small {
  padding-inline: 9px;
}
.node-kind {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 3px 9px;
  background: var(--surface);
  font-size: 12px;
  border-radius: 999px;
}
.links > * {
  content-visibility: auto;
  contain-intrinsic-block-size: auto 48px;
}
.links button:not(.icon-btn) {
  width: 100%;
  padding: 8px;
  min-height: 43px;
  text-align: left;
  gap: 8px;
  border-radius: 13px;
}
.links button:not(.icon-btn):hover {
  background: var(--subtle);
}
.index button {
  font-weight: 540;
  font-size: 14px;
}
.links small,
.links .lucide {
  color: var(--muted);
  flex: none;
}
.links small {
  max-width: 35%;
  font-weight: 450;
  font-size: 12px;
}
.links .lucide {
  width: 15px;
  height: 15px;
}
.index .symbol {
  display: grid;
  place-items: center;
  width: 31px;
  height: 31px;
  border-radius: 11px;
  background: color-mix(in srgb, var(--mark) 13%, var(--surface));
  flex: none;
}
.index .symbol svg {
  color: color-mix(in srgb, var(--mark) 78%, var(--text));
}
.connections h3 {
  margin: 4px 0 9px;
  display: flex;
  align-items: center;
  gap: 7px;
}
.neighbor .icon-btn {
  flex: none;
}
.neighbor .icon-btn svg {
  color: var(--brand);
}
.neighbor + .neighbor {
  border-top: 1px solid var(--line);
}
.path-lookup,
.connections {
  border-top: 1px solid var(--line);
  padding-top: 12px;
}
.path-lookup .field > span {
  color: var(--text);
  font-size: 15px;
  font-weight: 620;
  margin-bottom: 3px;
}
.route {
  margin-top: 11px;
}
.route ol {
  list-style: none;
  padding-left: 0;
  display: grid;
  gap: 5px;
}
.route li {
  display: grid;
  gap: 3px;
  position: relative;
  border-left: 2px dotted var(--line);
  margin-left: 5px;
  padding-left: 13px;
}
.route li::before {
  content: '';
  position: absolute;
  bottom: 7px;
  left: -6px;
  width: 10px;
  height: 10px;
  border-radius: 50%;
  background: var(--berry);
  box-shadow: 0 0 0 3px var(--surface);
}
.route li small {
  display: flex;
  align-items: center;
  color: var(--muted);
  gap: 5px;
}
.route small svg {
  height: 13px;
  width: 13px;
  rotate: 90deg;
}
.route button {
  font-weight: 540;
  color: var(--brand);
  min-height: 25px;
  text-align: left;
  justify-self: start;
}
.route button:hover {
  text-decoration: underline;
}
.sources {
  margin-top: 10px;
  padding: 12px;
}
.sources button {
  align-items: flex-start;
  font-size: 13px;
  line-height: 1.7;
}
.sources button svg {
  flex: none;
  width: 16px;
  height: 16px;
  margin-top: 3px;
}
@media (max-width: 1080px) {
  .atlas,
  .map-menu {
    padding: 15px;
  }
  .canvas {
    gap: 14px;
  }
  .input-line {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .input-line .btn {
    grid-column: 1/-1;
  }
  .kinds {
    gap: 3px;
  }
  .kinds button {
    padding-inline: 8px;
  }
}
@media (max-width: 899px) {
  .canvas {
    grid-template-columns: minmax(0, 1fr) 269px;
  }
  .index-head .row {
    gap: 6px;
  }
  .index-head .icon-tile {
    display: none;
  }
  .index-head .segment button {
    padding-inline: 7px;
  }
  .atlas .range span {
    display: none;
  }
  .atlas .range {
    padding: 0;
    width: 40px;
  }
}
@media (max-width: 780px) {
  .canvas {
    grid-template-columns: minmax(0, 1fr);
  }
  .atlas {
    min-height: 0;
    grid-template-rows: auto clamp(305px, 42dvh, 455px) auto;
  }
  .map-menu {
    height: auto;
    min-height: 0;
    padding: 17px;
  }
  .index-head .icon-tile {
    display: grid;
  }
  .inspector {
    overflow-y: visible;
  }
  .links {
    max-height: 375px;
    overflow-y: auto;
  }
  .index {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(min(220px, 100%), 1fr));
  }
  .selected {
    scroll-margin-top: 12px;
  }
  .title {
    gap: 7px;
  }
}
@media (max-width: 644px) {
  .explorer .page-head {
    gap: 11px;
  }
  .explorer .page-head .segment {
    width: 100%;
  }
  .explorer .page-head .segment button {
    flex: 1;
    padding: 4px 8px;
    font-size: 13px;
  }
  .explorer .page-head h1 {
    font-size: 21px;
  }
  .atlas {
    padding: 13px;
    gap: 10px;
  }
  .atlas .controls {
    gap: 7px;
  }
  .atlas .search input {
    padding: 7px 5px 7px 33px;
    font-size: 13px;
  }
  .atlas .search svg {
    left: 10px;
    width: 16px;
  }
  .atlas .primary {
    padding-inline: 14px;
  }
  .kinds {
    margin-top: 9px;
    gap: 1px;
    display: grid;
    grid-template-columns: repeat(5, minmax(0, 1fr));
  }
  .kinds button {
    font-size: 12px;
    padding: 4px 3px;
    gap: 4px;
    min-height: 31px;
  }
  .kinds button:first-child {
    grid-row: 1/3;
    min-width: 0;
    min-height: 43px;
    border-radius: 14px;
  }
  .kinds .dot {
    width: 8px;
    height: 8px;
  }
  .foot {
    justify-content: center;
  }
  .legend + small {
    display: none;
  }
  .legend {
    gap: 12px;
  }
  .legend span::before {
    width: 13px;
  }
  .selected .btn {
    font-size: 13px;
  }
}
@media (max-width: 370px) {
  .kinds button {
    font-size: 12px;
    gap: 3px;
  }
  .atlas .primary {
    padding-inline: 10px;
  }
  .legend {
    gap: 8px;
  }
  .legend span {
    gap: 4px;
  }
  .title .badge {
    font-size: 11px;
  }
  .explorer .page-head .segment button {
    padding-inline: 5px;
    font-size: 12px;
  }
}
</style>
