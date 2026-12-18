import { shallowReactive } from 'vue'
import { post } from './api'
import { emptyIdentity, type Identity, type QQLabels } from './types'

const numeric = /^[1-9][0-9]{3,11}$/
export function isQQ(i: Identity) {
  return (
    i.platform_id === 'aiocqhttp' && numeric.test(i.user_id) && (!i.group_id || numeric.test(i.group_id))
  )
}
function scope(i: Identity) {
  return JSON.stringify([i.platform_id, i.adapter_id, i.bot_id, i.persona_id, i.user_id, i.group_id])
}

const labels = shallowReactive(new Map<string, QQLabels & { expires: number }>())
const pending = new Map<string, { target: Identity; count: number }>()
let working = false

export function qqName(i: Identity, group = false) {
  const current = isQQ(i) ? labels.get(scope(i)) : undefined
  return group ? current?.group || i.group_id : current?.user || i.user_id
}

// Only mounted, visible entries join a batch. Never pass the surrounding
// memory text, profile or UI state to the presentation endpoint.
export function requestQQ(i: Identity) {
  const key = scope(i)
  if (!isQQ(i) || (labels.get(key)?.expires ?? 0) > Date.now()) return
  let task = pending.get(key)
  if (!task) {
    if (pending.size >= 128) return
    const target = { ...emptyIdentity }
    for (const k of Object.keys(target) as (keyof Identity)[]) target[k] = i[k]
    task = { target, count: 0 }
    pending.set(key, task)
  }
  task.count++
  if (!working) {
    working = true
    setTimeout(runBatch, 30)
  }
  return () => {
    if (--task.count === 0 && pending.get(key) === task) pending.delete(key)
  }
}
async function runBatch() {
  const batch = Array.from(pending).slice(0, 4)
  if (!batch.length) {
    working = false
    return
  }
  let rows: QQLabels[] = []
  try {
    rows = (await post('qq_display', { targets: batch.map(([, v]) => v.target) })).items
  } catch {
    // Labels are optional. An unavailable adapter must not hide the actual IDs.
  }
  for (const [index, [key, task]] of batch.entries()) {
    if (pending.get(key) !== task) continue
    pending.delete(key)
    const value = rows?.[index] ?? {}
    const ready = value.user && (!task.target.group_id || value.group)
    labels.delete(key)
    labels.set(key, { ...value, expires: Date.now() + (ready ? 300000 : 60000) })
  }
  while (labels.size > 512) labels.delete(labels.keys().next().value!)
  setTimeout(runBatch, 80)
}

type Picture = HTMLImageElement | null
type Listener = (image: Picture) => void
const photos = new Map<string, { image: Picture; expires: number }>()
const queue = new Map<string, Set<Listener>>()
const active = new Map<string, Set<Listener>>()
let next = 0
let timer: number | undefined
function dispatchPhoto() {
  if (timer !== undefined || active.size >= 2 || !queue.size) return
  timer = window.setTimeout(
    () => {
      timer = undefined
      const item = queue.entries().next().value
      if (!item) return
      const [url, watchers] = item
      queue.delete(url)
      active.set(url, watchers)
      next = Date.now() + 180
      const image = new Image()
      image.referrerPolicy = 'no-referrer'
      image.decoding = 'async'
      const end = (result: Picture) => {
        image.onload = image.onerror = null
        clearTimeout(timeout)
        active.delete(url)
        photos.set(url, { image: result, expires: Date.now() + (result ? 1800000 : 180000) })
        if (photos.size > 192) photos.delete(photos.keys().next().value!)
        for (const notify of watchers) notify(result)
        dispatchPhoto()
      }
      const timeout = window.setTimeout(() => {
        end(null)
        image.removeAttribute('src')
      }, 8000)
      image.onload = () => end(image)
      image.onerror = () => end(null)
      image.src = url
      dispatchPhoto()
    },
    Math.max(0, next - Date.now()),
  )
}

// Reuse one decoded image across many rows without persisting it or
// following arbitrary URLs supplied by providers or imported records.
export function requestPhoto(i: Identity, group: boolean, show: Listener) {
  if (!isQQ(i) || (group && !i.group_id)) return
  const url = group
    ? 'https://p.qlogo.cn/gh/' + i.group_id + '/' + i.group_id + '/100'
    : 'https://q1.qlogo.cn/g?b=qq&nk=' + i.user_id + '&s=100'
  const cached = photos.get(url)
  if (cached && cached.expires > Date.now()) {
    show(cached.image)
    return
  }
  photos.delete(url)
  const watchers = active.get(url) ?? queue.get(url) ?? new Set<Listener>()
  if (!active.has(url) && !queue.has(url)) {
    if (queue.size >= 128) return
    queue.set(url, watchers)
  }
  watchers.add(show)
  dispatchPhoto()
  return () => {
    watchers.delete(show)
    if (!watchers.size && queue.get(url) === watchers) queue.delete(url)
  }
}
