import { nextTick, ref, shallowRef, watch, type Ref } from 'vue'
import { explain, locked } from './api'
import type { Identity, MemoryFilter, Overview } from './types'

export const pages = {
  home: '概览',
  memories: '记忆管理',
  people: '人物',
  graph: '图谱',
  lab: '召回实验室',
  lifecycle: '生命周期',
  usage: '用量',
  settings: '设置',
} as const
export type PageKey = keyof typeof pages
export const current = ref<PageKey>('home')
export const changed = ref(0)
export const refreshing = ref(0)
export const monitoringJobs = ref(false)
export const overviewPoll = ref(0)
export const overview = shallowRef<Overview | null>(null)
export function personaName(id: string) {
  const labels = overview.value?.persona_labels
  return labels && Object.hasOwn(labels, id) ? labels[id] : id
}
export function personaOptions(empty = '全部人格') {
  return [
    { label: empty, value: '' },
    ...(overview.value?.personas ?? []).map((id) => ({
      value: id,
      label: personaName(id),
      hint: personaName(id) !== id ? '记忆标识 · ' + id : undefined,
    })),
  ]
}
export const route = shallowRef<{ filters?: MemoryFilter; setting?: string; graphFocus?: string }>({})
export const dirty = ref(false)
// An editor can be open over a separate settings draft. Its guard must not clear that draft.
export function guardDraft(changed: Readonly<Ref<boolean>>) {
  watch(
    changed,
    (pending, _, clear) => {
      if (!pending) return
      const warn = (event: BeforeUnloadEvent) => {
        event.preventDefault()
        event.returnValue = true
      }
      window.addEventListener('beforeunload', warn)
      clear(() => window.removeEventListener('beforeunload', warn))
    },
    { immediate: true },
  )
}
export const mutation = ref(false)
export const drawer = shallowRef<{ id?: number; identity?: Identity } | null>(null)
export const confirmation = shallowRef<{
  title: string
  text: string
  action: string
  destructive?: boolean
  phrase?: string
  finish: (ok: boolean) => void
} | null>(null)
export const toast = shallowRef<{ text: string; error: boolean } | null>(null)
let toastTimer: ReturnType<typeof setTimeout>

export function notify(text: string, error = false) {
  if (locked.value) return
  clearTimeout(toastTimer)
  toast.value = { text, error }
  toastTimer = setTimeout(() => (toast.value = null), error ? 8000 : 3500)
}

export function confirmAction(
  title: string,
  text: string,
  action: string,
  destructive = false,
  phrase = '',
) {
  if (confirmation.value) return Promise.resolve(false)
  return new Promise<boolean>((resolve) => {
    confirmation.value = {
      title,
      text,
      action,
      destructive,
      phrase,
      finish: (ok: boolean) => {
        confirmation.value = null
        resolve(ok)
      },
    }
  })
}

export async function mayLeave() {
  return (
    !mutation.value &&
    (!dirty.value ||
      (await confirmAction('放弃未保存的设置？', '离开后，未保存的修改将丢失', '放弃修改', true)))
  )
}

export async function go(page: PageKey, options: typeof route.value = {}) {
  if (!(await mayLeave())) return
  dirty.value = false
  route.value = options
  current.value = page
  await nextTick()
  window.scrollTo({ top: 0 })
  document.querySelector<HTMLElement>('main')?.focus({ preventScroll: true })
}

export function showMemory(id: number) {
  drawer.value = { id }
}

export function createMemory(identity?: Identity) {
  drawer.value = { identity }
}

export async function mutate(operation: () => Promise<void>) {
  if (mutation.value) return
  mutation.value = true
  try {
    await operation()
    changed.value++
  } catch (e) {
    notify(explain(e), true)
  } finally {
    mutation.value = false
  }
}
