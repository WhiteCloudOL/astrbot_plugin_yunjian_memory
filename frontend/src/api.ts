import { onMounted, onScopeDispose, ref, shallowReactive } from 'vue'
import type { MemoryRow, Routes } from './types'
import { invalidateReads, readPage } from './reads'

interface Host {
  ready(): Promise<{ target: string; isDark: boolean }>
  onContext(callback: (ctx: { isDark: boolean }) => void): () => void
  apiPost<T>(endpoint: string, body: object): Promise<T>
}

declare global {
  interface Window {
    AstrBotPluginView?: Host
  }
}

let session = 0
export const locked = ref('')
export const loadingViews = ref(0)
export const hostDark = ref(globalThis.document?.documentElement.dataset.theme === 'dark')

export function explain(err: unknown) {
  const message = err instanceof Error ? err.message : ''
  if (/network|failed to fetch|networkerror|502|503|无法连接|网络异常/i.test(message))
    return '与 AstrBot 的连接中断，请检查网络和宿主运行状态'
  if (/importing a module|module script|chunkloaderror|_t\//i.test(message))
    return '页面资源未能加载。请重新打开云笺记忆以更新访问凭证'
  if (
    /401|403|forbidden|unauthori[sz]ed|permission denied|登录已失效|无权限|无权访问|权限不足|需要.*管理员|仅.*管理员/i.test(
      message,
    )
  )
    return '需要 AstrBot 控制台管理员权限，请重新登录并检查授权'
  if (/timeout|超时/i.test(message)) return '请求超时。若正在修改数据，请先刷新查看结果，避免重复提交'
  if (!message || /https?:|authorization|cookie|api[-_ ]?key|bearer /i.test(message))
    return '请求未完成，请检查插件状态后重试'
  return message.slice(0, 240)
}

async function limited<T>(promise: Promise<T>, ms: number) {
  let timer: ReturnType<typeof setTimeout> | undefined
  const limit = new Promise<never>((_, reject) => {
    timer = setTimeout(() => reject(new Error('timeout')), ms)
  })
  try {
    return await Promise.race([promise, limit])
  } finally {
    clearTimeout(timer)
  }
}

export async function connect() {
  const bridge = window.AstrBotPluginView
  if (!bridge) throw new Error('请从 AstrBot 管理面板的扩展功能中打开云笺记忆')
  ++session
  invalidateReads()
  const ctx = await limited(bridge.ready(), 12000)
  if (ctx.target !== 'plugin_page') throw new Error('请在独立插件页面中打开云笺记忆')
  hostDark.value = ctx.isDark
  return bridge.onContext((ctx) => {
    hostDark.value = ctx.isDark
  })
}

// Keep revisions in the exact selection order, including the merge destination.
export function batchSelection(rows: readonly Pick<MemoryRow, 'id' | 'revision'>[]) {
  const ids = rows.map((row) => row.id)
  const revisions = rows.map((row) => row.revision)
  if (revisions.every((revision) => revision == null)) return { ids }
  if (!revisions.every((revision): revision is number => Number.isSafeInteger(revision)))
    throw new Error('部分记忆缺少修订号，请刷新后重新选择')
  return { ids, revisions }
}

export async function post<K extends keyof Routes>(
  endpoint: K,
  payload: Routes[K][0],
  signal?: AbortSignal,
): Promise<Routes[K][1]> {
  const bridge = window.AstrBotPluginView
  const id = session
  if (!bridge || locked.value) throw new Error(locked.value || '宿主未连接')
  try {
    // postMessage cannot clone Vue reactive proxies. Keep requests JSON-only.
    const body = JSON.parse(JSON.stringify(payload)) as Record<string, unknown>
    // The server enforces the timeout of each model call. A single search can
    // span multiple providers, so the view must not impose a shorter deadline.
    const usesModels =
      (endpoint === 'lab' && body.allow_models === true) ||
      ((endpoint === 'memories' || endpoint === 'export') && body.semantic === true)
    const send = async (data: Record<string, unknown>) => {
      if (id !== session || locked.value) throw new Error('当前请求已过期')
      const request = bridge.apiPost<Record<string, unknown>>(endpoint, data)
      const response = usesModels
        ? await request
        : await limited(request, endpoint === 'maintenance' ? 120000 : 45000)
      if (id !== session) throw new Error('当前请求已过期')
      if (!response || typeof response !== 'object' || Array.isArray(response))
        throw new Error('响应格式异常，请核对插件前后端版本')
      return response
    }
    const writing =
      [
        'save',
        'batch',
        'profile',
        'import',
        'maintenance',
        'rebind_persona',
        'configure',
        'role_fact_action',
      ].includes(endpoint) ||
      (endpoint === 'purge' && body.confirm === true)
    const response =
      writing || usesModels || endpoint === 'lab' || endpoint === 'purge'
        ? await send(body)
        : await readPage(endpoint, body, signal, send)
    if (writing) invalidateReads(endpoint)
    return response as Routes[K][1]
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') throw error
    const message = explain(error)
    if (id === session && message.startsWith('需要 AstrBot 控制台管理员权限')) {
      ++session
      invalidateReads()
      locked.value = message
    }
    throw new Error(message)
  }
}

// A late response must never overwrite a newer filter, identity or detail view.
export function useLoad<T>(load: (signal: AbortSignal) => Promise<T>, immediate = true) {
  let sequence = 0
  let controller: AbortController | undefined
  let disposed = false
  const result = shallowReactive({
    value: null as T | null,
    busy: immediate,
    error: '',
    async run(retain = false) {
      if (disposed) return false
      const id = ++sequence
      controller?.abort()
      controller = new AbortController()
      const signal = controller.signal
      result.busy = true
      result.error = ''
      if (!retain) result.value = null
      loadingViews.value++
      const finish = () => loadingViews.value--
      signal.addEventListener('abort', finish, { once: true })
      try {
        const next = await load(signal)
        if (id === sequence) result.value = next
      } catch (e) {
        if (id === sequence && !signal.aborted) {
          // An unrelated write can invalidate this read without replacing the
          // current request. Never expose retained rows under a different filter.
          result.error =
            e instanceof DOMException && e.name === 'AbortError' ? '数据已变化，请刷新后重试' : explain(e)
          result.value = null
        }
      } finally {
        signal.removeEventListener('abort', finish)
        if (!signal.aborted) finish()
        if (id === sequence) result.busy = false
      }
      return id === sequence
    },
  })
  if (immediate) onMounted(() => void result.run())
  onScopeDispose(() => {
    disposed = true
    controller?.abort()
    ++sequence
  })
  return result
}

export function download(file: string, parts: BlobPart[], format = 'application/json') {
  const url = URL.createObjectURL(new Blob(parts, { type: format + ';charset=utf-8' }))
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = file
  document.body.appendChild(anchor)
  anchor.click()
  anchor.remove()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}

export async function readJsonFile(file: File, limit: number, lines = false): Promise<unknown> {
  if (!file.size || file.size > limit)
    throw new Error('文件为空或超过 ' + Math.round(limit / 1024) + ' KB 的限制')
  if (!(lines ? /\.jsonl$/i : /\.json$/i).test(file.name)) throw new Error('请选择相应格式的 JSON 文件')
  try {
    const raw = new TextDecoder('utf-8', { fatal: true }).decode(await file.arrayBuffer())
    return lines
      ? raw
          .split(/\r?\n/)
          .filter((row) => row.trim())
          .map((row) => JSON.parse(row))
      : JSON.parse(raw)
  } catch {
    throw new Error('文件不是有效的 UTF-8 JSON，请核对文件内容')
  }
}
