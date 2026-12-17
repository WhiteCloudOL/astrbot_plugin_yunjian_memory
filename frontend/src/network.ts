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
}
export type Neighbors = Map<string, Map<string, string>>

export function adjacency(edges: GraphEdge[]): Neighbors {
  const neighbors: Neighbors = new Map()
  function connect(a: string, b: string, label: string) {
    if (!neighbors.has(a)) neighbors.set(a, new Map())
    neighbors.get(a)!.set(b, label)
  }
  for (const { source, target, label } of edges) {
    connect(source, target, label)
    connect(target, source, label)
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

export async function arrange(graph: Graph, cancelled: () => boolean) {
  const neighbors = adjacency(graph.edges)
  const nodes: MapNode[] = graph.nodes.map((n, i) => {
    const degree = neighbors.get(n.id)?.size ?? 0
    const theta = i * Math.PI * (3 - Math.sqrt(5))
    const radius = 48 * Math.sqrt(i)
    const r =
      (n.kind === 'memory' ? 10 : n.kind === 'person' ? 20 : 15) + Math.min(8, Math.sqrt(degree) * 2.2)
    return { ...n, x: Math.cos(theta) * radius * 1.45, y: Math.sin(theta) * radius, r, degree }
  })
  const map = new Map(nodes.map((n) => [n.id, n]))
  const edges: MapEdge[] = graph.edges
    .filter((e) => map.has(e.source) && map.has(e.target))
    .map((e) => ({ ...e, source: map.get(e.source)!, target: map.get(e.target)! }))
  const simulation = forceSimulation(nodes)
    .stop()
    .force('charge', forceManyBody().strength(-540))
    .force('link', forceLink<MapNode, MapEdge>(edges).distance(113).strength(0.65))
    .force(
      'collision',
      forceCollide<MapNode>()
        .radius((n) => n.r + 22)
        .iterations(2),
    )
    .force('center', forceCenter(0, 0))
    .force('x', forceX().strength(0.046))
    .force('y', forceY().strength(0.12))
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
  return { nodes, edges }
}

export const nodeColor = {
  person: 'var(--plot-blue)',
  event: '#9971c7',
  place: '#ce8549',
  project: '#218f91',
  topic: '#567caf',
  relation: '#c3638a',
  memory: 'var(--plot-gray)',
}
