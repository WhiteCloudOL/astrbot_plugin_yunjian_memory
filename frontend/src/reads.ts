import type { GraphNode, GraphEdge, Routes } from './types'

type Payload = Record<string, unknown>
type Link = [number, number, string, GraphEdge['kind'] | null, number?, number[]?, number[]?]
type Entry = {
  key: string
  endpoint: keyof Routes
  epoch: number
  bulky: boolean
  readers: Set<AbortSignal | undefined>
  promise: Promise<Payload>
  resolve: (value: Payload) => void
  reject: (error: unknown) => void
  send: () => Promise<Payload>
}

const views = new Set<keyof Routes>([
  'overview',
  'memories',
  'detail',
  'graph',
  'people',
  'person',
  'lifecycle',
  'usage',
  'settings',
  'diagnostics',
])
const bulky = new Set<keyof Routes>([
  'person',
  'graph',
  'usage',
  'settings',
  'diagnostics',
  'lifecycle',
  'export',
])
const cache = new Map<string, { tag: string; value: Payload }>()
const pending = new Map<string, Entry>()
const queue: Entry[] = []
let active = 0
let transferring = false
let epoch = 0

export function invalidateReads(operation?: keyof Routes) {
  if (operation === 'role_fact_action') {
    // Role facts are independently paged. Their writes affect the binding counts,
    // not an in-flight search over user memories or its applied persona.
    for (const [key, item] of pending) {
      if (item.endpoint !== 'role_facts' && item.endpoint !== 'personas') continue
      item.epoch = -1
      pending.delete(key)
    }
    drain()
    return
  }
  epoch++
  cache.clear()
  pending.clear()
  drain()
}

function unused(entry: Entry) {
  return entry.epoch !== epoch || [...entry.readers].every((signal) => signal?.aborted)
}

// The host bridge cannot recall a postMessage already sent. Drop stale work
// before dispatch and retain the slot until an outstanding request settles.
function drain() {
  for (let i = queue.length - 1; i >= 0; i--) {
    const item = queue[i]
    if (unused(item)) {
      queue.splice(i, 1)
      if (pending.get(item.key) === item) pending.delete(item.key)
      item.reject(new DOMException('请求已取消', 'AbortError'))
    }
  }
  while (active < 2) {
    const next = queue.findIndex((item) => !item.bulky || !transferring)
    if (next < 0) return
    const [item] = queue.splice(next, 1)
    active++
    if (item.bulky) transferring = true
    void item
      .send()
      .then(item.resolve, item.reject)
      .finally(() => {
        active--
        if (item.bulky) transferring = false
        if (pending.get(item.key) === item) pending.delete(item.key)
        drain()
      })
  }
}

export function readPage(
  endpoint: keyof Routes,
  body: Payload,
  signal: AbortSignal | undefined,
  send: (body: Payload) => Promise<Payload>,
) {
  const key = JSON.stringify([endpoint, body])
  const same = pending.get(key)
  if (same) {
    same.readers.add(signal)
    return same.promise
  }
  let resolve!: Entry['resolve']
  let reject!: Entry['reject']
  const promise = new Promise<Payload>((ok, fail) => {
    resolve = ok
    reject = fail
  })
  const item: Entry = {
    key,
    endpoint,
    epoch,
    promise,
    resolve,
    reject,
    readers: new Set([signal]),
    bulky: bulky.has(endpoint) || Number(body.size) > 30,
    async send() {
      const view = views.has(endpoint)
      const cached = cache.get(key)
      // A matching key alone never authorizes reuse. Every hit goes through
      // the host's permission check and the server's current content tag.
      const response = await send(view ? { ...body, snapshot: cached?.tag ?? '' } : body)
      if (unused(item)) throw new DOMException('请求已取消', 'AbortError')
      if (!view || typeof response.snapshot !== 'string') return response
      const { snapshot, unchanged, ...fields } = response
      if (unchanged && cached?.tag !== snapshot) throw new Error('页面数据已过期，请刷新')
      if (endpoint === 'graph' && Array.isArray(fields.links)) {
        const nodes = fields.nodes as GraphNode[]
        fields.edges = (fields.links as Link[]).map(([from, to, label, kind, count, memory_ids, via]) => ({
          source: nodes[from].id,
          target: nodes[to].id,
          label,
          kind: kind ?? undefined,
          count,
          memory_ids,
          via: via?.map((index) => nodes[index].id),
        }))
        delete fields.links
      }
      const value =
        unchanged && cached
          ? Object.keys(fields).length
            ? { ...cached.value, ...fields }
            : cached.value
          : fields
      cache.delete(key)
      cache.set(key, { tag: snapshot, value })
      if (cache.size > 10) cache.delete(cache.keys().next().value!)
      return value
    },
  }
  drain()
  if (queue.length >= 12) return Promise.reject(new Error('页面查询较多，请稍后重试'))
  pending.set(key, item)
  if (endpoint === 'detail') queue.unshift(item)
  else queue.push(item)
  drain()
  return promise
}
