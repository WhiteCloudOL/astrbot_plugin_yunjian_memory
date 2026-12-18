<script setup lang="ts">
import Choice from '../components/Choice.vue'
import { suggestions } from '../choices'
import { isQQ, qqName } from '../qq'
import QQBadge from '../components/QQBadge.vue'
import { computed, ref, shallowRef, watch } from 'vue'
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
import { adjacency, nodeColor, shortestPath } from '../network'
import { nodeKinds, type NodeKind, type Routes } from '../types'
import { changed, overview, showMemory } from '../workspace'
import NetworkMap from '../components/NetworkMap.vue'
import State from '../components/State.vue'

const q = ref('')
const persona = ref('')
const user = ref('')
const limit = ref(80)
const selected = ref('')
const target = ref('')
const category = ref<NodeKind>()
const filters = ref(false)
const map = ref<InstanceType<typeof NetworkMap>>()
const params = shallowRef<Routes['graph'][0]>({ limit: limit.value })
const graph = useLoad(() => post('graph', params.value))
const byId = computed(
  () =>
    new Map(
      graph.value?.nodes.map((n) => [n.id, n.identity ? { ...n, label: qqName(n.identity) } : n]) ?? [],
    ),
)
function locations(exclude: string, placeholder: string) {
  return [
    { value: '', label: placeholder },
    ...nodes.value
      .filter((n) => n.id !== exclude)
      .map((n) => ({
        value: n.id,
        label: nodeKinds[n.kind] + ' · ' + compact(n.label, 25),
        hint: n.identity?.user_id,
        identity: n.identity,
      })),
  ]
}
const nodes = computed(() =>
  [...byId.value.values()].sort((a, b) => a.label.localeCompare(b.label, 'zh-CN')),
)
const selectedNode = computed(() => byId.value.get(selected.value))
const neighbors = computed(() => adjacency(graph.value?.edges ?? []))
const children = computed(() =>
  [...(neighbors.value.get(selected.value)?.keys() ?? [])].filter((k) => byId.value.has(k)),
)
const path = computed(() => shortestPath(selected.value, target.value, neighbors.value))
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
  }
  params.value = request
  choose('')
  await graph.run()
  if (params.value !== request) return
  const next = focus || nodes.value.find((n) => request.q && n.label.includes(request.q))?.id
  if (next && byId.value.has(next)) choose(next)
}
function reset() {
  q.value = ''
  persona.value = ''
  user.value = ''
  category.value = undefined
  void fetchGraph()
}
function setKind(kind: NodeKind) {
  category.value = category.value === kind ? undefined : kind
  void fetchGraph()
}
watch(changed, () => {
  choose('')
  void graph.run()
})
</script>
<template>
  <div class="page">
    <header class="page-head">
      <div>
        <h1>记忆图谱</h1>
        <p>拖动节点或空白处，滚轮和双指可缩放。选择节点查看邻居和记忆来源</p>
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
              placeholder="搜索人物、项目或记忆"
          /></label>
          <button class="btn primary" type="submit" :disabled="graph.busy">搜索</button>
          <button class="btn" type="button" title="清除搜索与过滤" @click="reset" :disabled="graph.busy">
            全部
          </button>
          <label class="locate">
            <LocateFixed />
            <Choice
              aria-label="定位节点"
              :model-value="selected"
              @change="choose($event, true)"
              searchable
              :options="locations('', '定位节点')"
            />
          </label>
        </div>
        <div v-if="filters" class="input-line inset">
          <label class="field"
            >人格 ID<Choice v-model="persona" free :options="suggestions(overview?.personas, '全部人格')"
          /></label>
          <label class="field"
            >用户 ID<input type="text" v-model.trim="user" maxlength="256" placeholder="全部用户"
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
        <small v-if="graph.value" class="muted push"
          >{{ nodes.length }} 个节点 · {{ graph.value.edges.length }} 条连线{{
            graph.value.truncated ? ' · 仅显示局部' : ''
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
      <div class="canvas" v-else>
        <NetworkMap
          ref="map"
          :graph="graph.value"
          :selected="selected"
          :neighbors="children"
          :path="path"
          @select="choose"
        />
        <section class="inspector stack" v-if="selectedNode">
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
            <QQBadge :identity="selectedNode.identity" :size="28" show-id />
          </h2>
          <h2 v-else>{{ compact(selectedNode.label, 160) }}</h2>
          <p class="muted pre" v-if="selectedNode.detail && selectedNode.detail !== selectedNode.label">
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
            <Choice
              v-model="target"
              searchable
              @change="map?.fit()"
              :options="locations(selected, '选择终点')"
            />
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
          </div>
          <hr class="divider" />
          <h3>
            直接关联 <small class="muted">{{ children.length }}</small>
          </h3>
          <div class="links">
            <button type="button" class="row" v-for="id in children" :key="id" @click="choose(id, true)">
              <i class="dot" :style="{ background: nodeColor[byId.get(id)!.kind] }" />
              <span class="grow ellipsis">{{ byId.get(id)!.label }}</span>
              <small>{{ neighbors.get(selected)?.get(id) }}</small><ChevronRight />
            </button>
          </div>
        </section>
        <section v-else class="inspector stack">
          <h2 class="row"><Network class="accent" />节点索引</h2>
          <p class="hint">选择一个节点，查看关联记忆或查找两个节点之间的最短路径</p>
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
  position: relative;
  display: flex;
  align-items: center;
}
.locate .choice {
  padding-left: 36px !important;
}
.locate .lucide {
  position: absolute;
  left: 11px;
  pointer-events: none;
  color: var(--soft);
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
.inspector > * {
  flex: none;
}
.links button {
  padding: 10px 7px;
  text-align: left;
  border-bottom: 1px solid var(--line);
  width: 100%;
  gap: 7px;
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
  .search {
    min-width: 115px;
  }
}
</style>
