import {
  forceCenter,
  forceCollide,
  forceLink,
  forceManyBody,
  forceSimulation,
  forceX,
  forceY,
} from 'd3-force'
import type { Graph, GraphEdge, GraphNode } from './types'
import { isQQ, qqName } from './qq'
export interface MapNode extends GraphNode {
  x: number
  y: number
  r: number
  degree: number
}
export interface MapEdge {
  source: MapNode
  target: MapNode
  label: string
  kind?: GraphEdge['kind']
  count?: number
}
export type Neighbors = Map<string, Map<string, string>>

export function nodeLabel(node: GraphNode) {
  const who = node.identity
  if (!who || !isQQ(who)) return node.label
  const group = node.kind === 'group'
  const label = qqName(who, group)
  return label === (group ? who.group_id : who.user_id) ? node.label : label
}

export function adjacency(edges: GraphEdge[]): Neighbors {
  const neighbors: Neighbors = new Map()
  function connect(a: string, b: string, label: string) {
    if (!neighbors.has(a)) neighbors.set(a, new Map())
    neighbors.get(a)!.set(b, label)
  }
  for (const { source, target, label, count } of edges) {
    const caption = count && count > 1 ? label + ' × ' + count : label
    connect(source, target, caption)
    connect(target, source, caption)
  }
  return neighbors
}

// Shortest undirected path within the bounded, currently visible subgraph.
export function shortestPath(from: string, to: string, map: Neighbors) {
  if (!from || !to) return []
  const previous = new Map<string, string>([[from, '']])
  const queue = [from]
  for (let i = 0; i < queue.length; i++) {
    const id = queue[i]
    if (id === to) {
      const result: string[] = []
      for (let p = id; p; p = previous.get(p)!) result.push(p)
      return result.reverse()
    }
    for (const next of map.get(id)?.keys() ?? []) {
      if (previous.has(next)) continue
      previous.set(next, id)
      queue.push(next)
    }
  }
  return []
}

const layouts = new WeakMap<Graph, { nodes: MapNode[]; edges: MapEdge[] }>()
export async function arrange(graph: Graph, cancelled: () => boolean) {
  const existing = layouts.get(graph)
  if (existing) return existing
  const neighbors = adjacency(graph.edges)
  const nodes: MapNode[] = graph.nodes.map((n, i) => {
    const degree = neighbors.get(n.id)?.size ?? 0
    const theta = i * Math.PI * (3 - Math.sqrt(5))
    const radius = 48 * Math.sqrt(i)
    const r =
      (n.kind === 'group' ? 25 : n.kind === 'memory' ? 10 : n.kind === 'person' ? 20 : 15) +
      Math.min(8, Math.sqrt(degree) * 2.2)
    return { ...n, x: Math.cos(theta) * radius * 1.45, y: Math.sin(theta) * radius, r, degree }
  })
  const map = new Map(nodes.map((n) => [n.id, n]))
  const edges: MapEdge[] = graph.edges
    .filter((e) => map.has(e.source) && map.has(e.target))
    .map((e) => ({ ...e, source: map.get(e.source)!, target: map.get(e.target)! }))
  // Give each room a soft center. A participant in multiple rooms belongs
  // between those centers, with only one draggable node for the account.
  const groups = nodes.filter((n) => n.kind === 'group')
  const centers = new Map<string, { x: number; y: number }>()
  if (groups.length > 1) {
    const radius = Math.min(540, 90 + 24 * Math.sqrt(nodes.length))
    groups.forEach((group, i) => {
      const angle =
        groups.length <= 8
          ? (2 * Math.PI * i) / groups.length - (groups.length % 2 ? Math.PI / 2 : 0)
          : i * Math.PI * (3 - Math.sqrt(5))
      const scale = groups.length <= 8 ? radius : radius * Math.sqrt((i + 1) / groups.length)
      centers.set(group.id, { x: Math.cos(angle) * scale * 1.48, y: Math.sin(angle) * scale * 0.78 })
    })
    for (const node of nodes) {
      if (node.kind === 'group') continue
      const rooms = [...(neighbors.get(node.id)?.keys() ?? [])].filter(
        (id) => map.get(id)?.kind === 'group',
      )
      if (rooms.length)
        centers.set(node.id, {
          x: rooms.reduce((sum, id) => sum + centers.get(id)!.x, 0) / rooms.length,
          y: rooms.reduce((sum, id) => sum + centers.get(id)!.y, 0) / rooms.length,
        })
    }
  }
  const strength = (n: MapNode) => (n.kind === 'group' ? 0.42 : 0.115)
  const simulation = forceSimulation(nodes)
    .stop()
    .force('charge', forceManyBody().strength(-540))
    .force(
      'link',
      forceLink<MapNode, MapEdge>(edges)
        .distance((e) => (e.kind === 'shared' ? 235 : e.kind === 'appearance' ? 145 : 113))
        .strength((e) =>
          e.kind === 'shared' ? 0.08 : e.kind === 'origin' ? 0.14 : e.kind === 'coevent' ? 0.26 : 0.65,
        ),
    )
    .force(
      'collision',
      forceCollide<MapNode>()
        .radius((n) => n.r + (n.kind === 'group' ? 46 : 22))
        .iterations(2),
    )
    .force('center', forceCenter(0, 0))
    .force(
      'x',
      forceX<MapNode>((n) => centers.get(n.id)?.x ?? 0).strength((n) =>
        centers.has(n.id) ? strength(n) : 0.046,
      ),
    )
    .force(
      'y',
      forceY<MapNode>((n) => centers.get(n.id)?.y ?? 0).strength((n) =>
        centers.has(n.id) ? strength(n) : 0.12,
      ),
    )
    .alphaDecay(0.062)
  let slice = performance.now()
  for (let i = 0; i < 82; i++) {
    if (cancelled()) return null
    simulation.tick()
    if (performance.now() - slice > 10) {
      await new Promise(requestAnimationFrame)
      slice = performance.now()
    }
  }
  const layout = { nodes, edges }
  layouts.set(graph, layout)
  return layout
}

export const nodeColor = {
  person: 'var(--plot-blue)',
  group: '#198660',
  event: '#9971c7',
  place: '#ce8549',
  project: '#218f91',
  topic: '#567caf',
  relation: '#c3638a',
  memory: 'var(--plot-gray)',
}
