<script setup lang="ts">
import Choice from '../components/Choice.vue'
import { isQQ } from '../qq'
import QQBadge from '../components/QQBadge.vue'
import { computed, nextTick, ref, shallowRef, watch } from 'vue'
import {
  ArrowRight,
  BookOpen,
  ChevronRight,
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
import { changed, refreshing, personaOptions, route, showMemory } from '../workspace'
import NetworkMap from '../components/NetworkMap.vue'
import State from '../components/State.vue'

const q = ref('')
const persona = ref('')
const user = ref('')
const group = ref('')
const compactMode = ref(false)
const limit = ref(80)
const selected = ref(route.value.graphFocus ?? '')
const target = ref('')
const category = ref<NodeKind>()
const filters = ref(false)
const map = ref<InstanceType<typeof NetworkMap>>()
const params = shallowRef<Routes['graph'][0]>({ limit: limit.value, focus: route.value.graphFocus })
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
  choose('')
  await graph.run(true)
  if (params.value !== request) return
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
  <div class="page">
    <header class="page-head">
      <div>
        <h1>记忆图谱</h1>
        <p>选择人物或群聊，查看共同事件、来源记忆和关联路径</p>
      </div>
      <button type="button" class="btn" :aria-expanded="filters" @click="filters = !filters">
        <Filter />范围与数量
      </button>
    </header>
    <section class="panel graph-box stack">
      <form class="stack" @submit.prevent="fetchGraph()">
        <div class="row wrap">
          <label class="search grow"
            ><Search /><input
              type="search"
              v-model.trim="q"
              maxlength="256"
              aria-label="搜索图谱"
              placeholder="人物、群号、项目或记忆"
          /></label>
          <button class="btn primary" type="submit" :disabled="graph.busy">搜索</button>
          <button class="btn" type="button" title="清除搜索与过滤" @click="reset" :disabled="graph.busy">
            全部
          </button>
          <div class="locate">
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
        </div>
        <div v-if="filters" class="input-line inset">
          <label class="field">人格 ID<Choice v-model="persona" free :options="personaOptions()" /></label>
          <label class="field"
            >用户 ID<input type="text" v-model.trim="user" maxlength="256" placeholder="全部用户"
          /></label>
          <label class="field"
            >群聊 ID<input type="text" v-model.trim="group" maxlength="256" placeholder="全部群聊"
          /></label>
          <label class="field"
            >最多显示节点<Choice
              v-model="limit"
              :options="[30, 50, 80, 120, 180, 250].map((n) => ({ value: n, label: n + ' 个' }))"
          /></label>
          <button class="btn" type="submit">应用</button>
        </div>
      </form>
      <div class="kinds row wrap tight">
        <button
          type="button"
          v-for="(label, k) of nodeKinds"
          :key="k"
          :aria-pressed="category === k"
          @click="setKind(k)"
        >
          <i class="dot" :style="{ background: nodeColor[k] }" />{{ label }}
        </button>
        <button
          v-if="relationships.edges.length"
          type="button"
          class="relation-mode"
          :aria-pressed="compactMode"
          @click="toggleMode"
        >
          <Network />只看人物与群聊
        </button>
        <small v-if="visible" class="muted push"
          >{{ nodes.length }} 个节点 · {{ visible.edges.length }} 条连线{{
            visible.truncated ? ' · 仅显示局部' : ''
          }}</small
        >
      </div>
      <State v-if="!graph.value" :busy="graph.busy" :error="graph.error" @retry="graph.run()" />
      <State
        v-else-if="!nodes.length"
        title="没有匹配的节点"
        hint="记忆关联到人物、项目或地点后，就能在图谱中查看它们的关系"
      >
        <template #icon><Network /></template>
        <button type="button" class="link" @click="reset">清除条件</button>
      </State>
      <div class="canvas" v-else-if="visible" :aria-busy="graph.busy" :inert="graph.busy">
        <NetworkMap
          ref="map"
          :graph="visible"
          :selected="selected"
          :neighbors="children"
          :path="path"
          :witnesses="witnesses"
          @select="choose"
        />
        <section class="inspector stack" v-if="selectedNode" ref="inspector">
          <div class="row between">
            <span class="badge"
              ><i class="dot" :style="{ background: nodeColor[selectedNode.kind] }" />{{
                nodeKinds[selectedNode.kind] || selectedNode.kind
              }}</span
            >
            <button type="button" class="icon-btn ghost" aria-label="取消选择" @click="choose('')">
              <X />
            </button>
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
          <button
            type="button"
            class="btn primary"
            v-if="selectedNode.memory_id"
            @click="showMemory(selectedNode.memory_id)"
          >
            <BookOpen />查看记忆
          </button>
          <div class="row wrap tight">
            <button type="button" class="btn small grow" @click="map?.focus(selected)">
              <LocateFixed />聚焦
            </button>
            <button type="button" class="btn small grow" @click="fetchGraph(selected)">
              <Expand />展开关联
            </button>
          </div>
          <hr class="divider" />
          <label class="field"
            ><span class="row"><Route class="accent" />查看路径</span>
            <Choice v-model="target" searchable @change="map?.fit()" :options="targetOptions" />
          </label>
          <div v-if="target" class="route" role="status">
            <p v-if="!path.length" class="hint">当前显示的节点中没有连通路径</p>
            <ol v-else>
              <li v-for="(id, i) in path" :key="id">
                <small v-if="i">{{ neighbors.get(path[i - 1])?.get(id) || '关联' }} <ArrowRight /></small>
                <button type="button" @click="map?.focus(id)">
                  {{ compact(byId.get(id)?.label || '', 22) }}
                </button>
              </li>
            </ol>
            <section v-if="evidence?.memory_ids?.length" ref="sources" class="sources inset stack tight">
              <h3>关联依据</h3>
              <p v-if="evidence.kind === 'shared'" class="hint">
                当前图中有 {{ evidence.count }} 位共同参与者，列出前
                {{ evidence.via?.length }} 位在两群的记忆
              </p>
              <p v-else class="hint">
                当前图中有 {{ evidence.count }} 条{{ evidence.label }}，最多列出 3 条
              </p>
              <template v-for="(id, i) in evidence.memory_ids" :key="i + '-' + id">
                <button
                  v-if="evidence.via && i % 2 === 0"
                  type="button"
                  class="row"
                  @click="choose(evidence.via[i / 2], true)"
                >
                  <LocateFixed />{{ byId.get(evidence.via[i / 2])?.label }}
                </button>
                <button type="button" class="row" @click="showMemory(id)">
                  <BookOpen /><span
                    ><b v-if="evidence.kind === 'shared'"
                      >{{ byId.get(i % 2 ? evidence.target : evidence.source)?.label }} · </b
                    >{{ compact(records.get(id)?.detail || '查看记忆', 60) }}</span
                  >
                </button>
              </template>
            </section>
          </div>
          <hr class="divider" />
          <h3>
            直接关联 <small class="muted">{{ children.length }}</small>
          </h3>
          <div class="links">
            <div class="row tight neighbor" v-for="id in children" :key="id">
              <button type="button" class="row grow" @click="choose(id, true)">
                <i class="dot" :style="{ background: nodeColor[byId.get(id)!.kind] }" />
                <span class="grow ellipsis">{{ byId.get(id)!.label }}</span>
                <small>{{ neighbors.get(selected)?.get(id) }}</small><ChevronRight />
              </button>
              <button
                v-if="links.get(id)?.memory_ids"
                class="icon-btn ghost"
                type="button"
                :aria-label="'查看关联依据 · ' + byId.get(id)?.label"
                title="查看关联依据"
                @click="showLink(id)"
              >
                <BookOpen />
              </button>
            </div>
          </div>
        </section>
        <section v-else class="inspector stack">
          <h2 class="row"><Network class="accent" />节点索引</h2>
          <div v-if="relationships.edges.length" class="legend inset row wrap">
            <span>共同事件</span><span>群内记录</span><span>跨群参与</span>
          </div>
          <p class="hint">选择节点查看直接关联，再选一个终点查看路径</p>
          <div class="links">
            <button type="button" v-for="n in nodes" :key="n.id" class="row" @click="choose(n.id, true)">
              <i class="dot" :style="{ background: nodeColor[n.kind] }" />
              <span class="grow ellipsis">{{ n.label }}</span>
              <small>{{ neighbors.get(n.id)?.size || 0 }} 个关联</small><ChevronRight />
            </button>
          </div>
        </section>
      </div>
      <div class="row between wrap" v-if="params.focus">
        <span class="hint">当前仅展示所选节点附近的关联</span>
        <button class="link" type="button" @click="fetchGraph()">返回搜索结果</button>
      </div>
    </section>
  </div>
</template>
<style scoped>
.graph-box {
  padding: clamp(14px, 1.5vw, 22px);
}
.search {
  min-width: min(220px, 100%);
}
.locate {
  max-width: 265px;
  width: 25%;
  min-width: 0;
}
.input-line .btn {
  align-self: end;
}
.kinds button {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  border-radius: 10px;
  padding: 6px 9px;
  font-size: 13px;
  color: var(--muted);
}
.kinds button:hover,
.kinds button[aria-pressed='true'] {
  background: var(--tint);
  color: var(--primary);
}
.kinds .dot {
  width: 9px;
  height: 9px;
}
.kinds .relation-mode {
  border: 1px solid var(--border);
}
.kinds .lucide,
.sources .lucide {
  width: 16px;
  height: 16px;
  flex: none;
}
.canvas {
  display: grid;
  grid-template-columns: minmax(0, 1fr) clamp(246px, 24vw, 345px);
  gap: var(--gap);
  height: clamp(450px, calc(100dvh - 310px), 900px);
}
.inspector {
  min-width: 0;
  overflow-y: auto;
  overscroll-behavior: contain;
  padding: 5px 9px 10px 1px;
  gap: 13px;
  font-size: 13px;
}
.inspector h2 {
  font-size: 16px;
}
.legend {
  font-size: 12px;
  padding: 9px 12px;
  gap: 8px 14px;
  color: var(--muted);
}
.legend span {
  display: inline-flex;
  align-items: center;
  gap: 5px;
}
.legend span::before {
  content: '';
  width: 18px;
  border-top: 2px solid #198660;
}
.legend span:first-child::before {
  border-color: var(--plot-blue);
}
.legend span:last-child::before {
  border-style: dashed none none;
}
.links > * {
  content-visibility: auto;
  contain-intrinsic-block-size: auto 42px;
}
.inspector > * {
  flex: none;
}
.links button:not(.icon-btn) {
  padding: 10px 7px;
  text-align: left;
  border-bottom: 1px solid var(--line);
  width: 100%;
  gap: 7px;
}
.neighbor .icon-btn {
  flex: none;
}
.neighbor .icon-btn .lucide {
  color: var(--primary);
}
.sources {
  margin-top: 10px;
  padding: 12px;
}
.sources button {
  text-align: left;
  font-size: 13px;
}
.sources button:hover {
  text-decoration: underline;
}
.links button:hover {
  background: var(--hover);
}
.links small,
.links .lucide {
  color: var(--muted);
  flex: none;
}
.links small {
  max-width: 35%;
}
.links .lucide {
  width: 15px;
  height: 15px;
}
.route ol {
  padding-left: 18px;
}
.route li {
  margin: 3px 0;
}
.route li > * {
  text-align: left;
  display: block;
  overflow-wrap: anywhere;
}
.route button {
  color: var(--primary);
  min-height: 25px;
}
.route small {
  color: var(--muted);
}
@media (max-width: 760px) {
  .canvas {
    grid-template-columns: minmax(0, 1fr);
    grid-template-rows: clamp(330px, 52dvh, 530px) auto;
    height: auto;
  }
  .inspector {
    max-height: none;
    overflow-y: visible;
  }
  .links {
    max-height: 300px;
    overflow-y: auto;
  }
  .locate {
    width: 100%;
    max-width: none;
  }
  .kinds {
    gap: 4px;
  }
  .kinds button {
    padding-inline: 6px;
  }
  .kinds small {
    margin-left: 0;
  }
}
@media (max-width: 480px) {
  .page-head p {
    display: none;
  }
  .page-head {
    align-items: center;
    flex-direction: row;
  }
  .page-head .btn {
    padding-inline: 10px;
  }
  .search {
    min-width: 115px;
  }
}
</style>
