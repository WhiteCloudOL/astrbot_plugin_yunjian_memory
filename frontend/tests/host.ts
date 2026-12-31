import { readFileSync, existsSync } from 'node:fs'
import { extname, resolve, sep } from 'node:path'
import { expect, type Page, type Frame, type Locator } from '@playwright/test'
import { identityOf } from '../src/format'
import type { Detail, Memory, Model, Routes } from '../src/types'
import { demoSettings, exampleGraph, jobs, labResult, models, now, person, sample, trend } from './examples'

export async function pick(trigger: Locator, value: string) {
  await trigger.click()
  await expect(trigger).toHaveAttribute('aria-expanded', 'true')
  const list = trigger.locator('xpath=ancestor::html').getByRole('listbox')
  await list.locator('[role="option"][data-value=' + JSON.stringify(value) + ']').click()
  await expect(list).toHaveCount(0)
}

type Command = { [K in keyof Routes]: { endpoint: K; body: Routes[K][0] } }[keyof Routes]
const parentOrigin = 'https://yunjian.test'
const path = '/api/v1/plugins/astrbot_plugin_yunjian_memory/views/dashboard/_t/test-token/'
const base = resolve('../views/dashboard')
const sdkPath = resolve('../../../../astrbot/dashboard/plugin_page_bridge.js')
const channel = 'astrbot-plugin-page'
const simBridge = `
  const pending=new Map()
  let session=''
  let resolveContext,ctx,listener,id=0
  const ready=new Promise(resolve=>resolveContext=resolve)
  window.AstrBotPluginView={
    ready:()=>ready,
    onContext:fn=>{listener=fn;return ()=>listener=undefined},
    apiPost:(endpoint,body)=>new Promise((resolve,reject)=>{
      const requestId=++id
      pending.set(requestId,{resolve,reject})
      parent.postMessage({channel:'${channel}',kind:'request',action:'api:post',requestId,endpoint,body,session},'*')
    })
  }
  addEventListener('message',({data:m})=>{
    if(m.channel!=='${channel}')return
    if(m.kind==='context'){ctx=m.context;session=m.session;resolveContext(ctx);listener?.(ctx)}
    else if(m.kind==='response'){
      const job=pending.get(m.requestId)
      pending.delete(m.requestId)
      if(m.ok)job.resolve(m.data)
      else job.reject(new Error(m.error))
    }
  })
  parent.postMessage({channel:'${channel}',kind:'ready'},'*')
`
const sdk =
  process.env.YUNJIAN_TEST_BRIDGE !== 'standalone' && existsSync(sdkPath)
    ? readFileSync(sdkPath, 'utf8')
    : simBridge
const shell = `<!DOCTYPE html><html lang="zh-CN"><head><title>测试宿主</title></head><body style="margin:0">
  <iframe style="display:block;border:0;width:100vw;height:100dvh" name="plugin"
    referrerpolicy="no-referrer" sandbox="allow-scripts allow-forms allow-downloads" title="云笺记忆" src="${path}"></iframe>
  <script>
    const frame=document.querySelector('iframe')
    const session='test-bridge-session'
    const send=payload=>frame.contentWindow.postMessage({session,channel:'${channel}',...payload},'*')
    function hostTheme(isDark){send({kind:'context',context:{target:'plugin_page',pageName:'dashboard',isDark,themeColors:{},locale:'zh-CN'}})}
    addEventListener('message',async e=>{
      if(e.source!==frame.contentWindow || e.data.channel!=='${channel}')return
      const msg=e.data
      if(msg.kind==='ready')return hostTheme(false)
      if(msg.kind!=='request')return
      if(msg.session!==session)throw new Error('Wrong Bridge session')
      if(msg.action!=='api:post')throw new Error('Unexpected API method')
      const response=await __api({endpoint:msg.endpoint,body:msg.body})
      send({kind:'response',requestId:msg.requestId,...response})
    })
  </script>
</body></html>`

export async function navigate(frame: Frame, label: string, ready: string) {
  const mobile = frame.locator('.mobile-nav')
  if (await mobile.isVisible()) await mobile.click()
  await frame
    .getByRole('navigation', { name: '云笺记忆' })
    .getByRole('button', { name: label, exact: true })
    .click()
  await expect(frame.locator(ready).first()).toBeVisible()
}

export class Sandbox {
  calls: Command[] = []
  errors: string[] = []
  failure = ''
  offline = false
  rebuilding = false
  large = false
  delay = 0
  private hold?: Promise<void>
  private heldEndpoint?: keyof Routes
  photos: string[] = []
  photoActive = 0
  photoPeak = 0
  mockQQ = false
  participants: string[] = []
  speakers: Detail['speakers'] = []
  rebound = false
  controlClock = false
  settings = demoSettings()
  rows = Array.from({ length: 36 }, (_, i) => sample(i))
  roleFacts: Routes['role_facts'][1]['items'] = []
  providers: Model[] = models
  user = person(0)
  profiles?: ReturnType<typeof person>[]
  network?: Routes['graph'][1]
  constructor(readonly page: Page) {}

  pauseResponses(endpoint?: keyof Routes) {
    let release!: () => void
    this.heldEndpoint = endpoint
    this.hold = new Promise<void>((resolve) => (release = resolve))
    return () => {
      this.hold = undefined
      this.heldEndpoint = undefined
      release()
    }
  }

  requests<K extends keyof Routes>(endpoint: K): Routes[K][0][] {
    return this.calls.filter((c) => c.endpoint === endpoint).map((c) => c.body)
  }

  answer(request: Command) {
    const recent = this.rows.slice(0, 7)
    const index = {
      state: this.rebuilding ? 'building' : this.offline ? 'failed' : 'ready',
      total: 852,
      indexed: this.rebuilding ? 358 : 852,
      pending: this.rebuilding ? 494 : 0,
      dimension: 1024,
      fingerprint: 'index-v1',
      error: this.offline ? '向量模型暂时不可用，已降级至本地检索。' : '',
      bytes: 4032000,
    }
    const warnings = this.offline ? ['已选向量模型不可用，当前使用本地检索。'] : []
    const state = {
      window_counts: {
        messages: 50,
        chars: 6000,
        max_writes: 8,
        windows: [
          {
            size: this.participants.length || 1,
            speakers: this.participants.length || 1,
            chars: 36,
            first_at: 1797534000,
            last_at: 1797534000,
            ready_at: 1797537600,
          },
        ],
        open: 1,
        pending: 1,
        running: 0,
        failed: 1,
        active: 2,
        limit: 1000,
        paused: false,
        quota_exhausted: false,
      },
      models: this.providers,
      db_bytes: 28475392,
      jobs,
      queue: this.rebuilding ? 2 : 0,
      index,
      warnings,
    }
    switch (request.endpoint) {
      case 'overview': {
        return {
          ...state,
          default_scope: this.settings.values.default_scope,
          commands_enabled: this.settings.values.commands_enabled,
          max_tokens: this.settings.values.max_tokens,
          retrieval_mode: this.settings.values.mode,
          rerank_enabled: Boolean(this.settings.values.rerank && this.settings.values.rerank_provider),
          window_sources: [identityOf(sample(0))],
          total: !this.rows.length ? 0 : this.large ? 100000 : 852,
          active: this.rows.length ? (this.large ? 99496 : 486) : 0,
          fading: this.rows.length ? 172 : 0,
          dormant: this.rows.length ? 126 : 0,
          deleting: this.rows.length ? 16 : 0,
          fading_30d: this.rows.length ? 185 : 0,
          dormant_30d: this.rows.length ? 159 : 0,
          people: this.rows.length ? 12 : 0,
          today_new: this.rows.length ? 15 : 0,
          today_hits: this.rows.length ? 32 : 0,
          avg_tokens: this.rows.length ? 162 : 0,
          latency_ms: this.rows.length ? 18.6 : 0,
          cache_rate: this.rows.length ? 0.724 : null,
          providers: {
            extract_provider: '',
            embedding_provider: this.providers.length || this.offline ? 'bge-text' : '',
            rerank_provider: '',
            deep_provider: '',
          },
          recent,
          trend: this.rows.length ? trend : [],
          identities: recent.map(identityOf),
          personas: ['云朵', '澄月', '小星'],
          persona_labels: this.rebound ? { 云朵: '澄月', 澄月: '澄月（未绑定）' } : {},
        }
      }
      case 'personas':
        return {
          items: [
            {
              slot: '云朵',
              name: '云朵',
              active: true,
              version: 'src',
              memories: 96,
              evidence: 230,
              pending: 4,
              profiles: 12,
              linked: 2,
            },
            {
              slot: '澄月',
              name: '澄月',
              active: true,
              version: 'dst',
              memories: 18,
              evidence: 43,
              pending: 2,
              profiles: 5,
              linked: 0,
            },
            {
              slot: '小星',
              name: '小星',
              active: true,
              version: 'new',
              memories: 0,
              evidence: 0,
              pending: 0,
              profiles: 0,
              linked: 0,
            },
            {
              slot: '澄月#old',
              name: '澄月',
              active: false,
              version: 'prev',
              memories: 3,
              evidence: 8,
              pending: 0,
              profiles: 1,
              linked: 0,
            },
          ],
        }
      case 'rebind_persona':
        this.rebound = true
        return { message: '已重新绑定人格' }
      case 'settings':
        return this.settings
      case 'preview_prompt':
        return {
          text: String(request.body.values[request.body.field]) + '\n示例材料',
          estimated_tokens: 120,
          counter: 'AstrBot',
        }
      case 'configure': {
        this.settings = { ...this.settings, version: 'fixture-2', values: request.body.values }
        return this.settings
      }
      case 'role_facts': {
        const filter = request.body
        const items = this.roleFacts.filter(
          (row) =>
            (!filter.q || (row.title + row.summary).includes(filter.q)) &&
            (!filter.kind || row.kind === filter.kind) &&
            (!filter.caller || row.caller === filter.caller) &&
            (!filter.persona_id || row.persona_id === filter.persona_id),
        )
        const offset = Number(filter.after || 0)
        const end = offset + (filter.limit ?? 20)
        return {
          items: items.slice(offset, end),
          next_cursor: end < items.length ? String(end) : null,
          sources: [...new Set(this.roleFacts.map((row) => row.caller))],
        }
      }
      case 'role_fact_action': {
        const row = this.roleFacts.find((row) => row.receipt === request.body.receipt)
        if (row) {
          if (request.body.action === 'delete')
            this.roleFacts = this.roleFacts.filter((item) => item !== row)
          else row.visibility = 'character'
        }
        return { message: '角色事实已更新' }
      }
      case 'memories':
      case 'export': {
        const f = request.body
        const size = f.size ?? 20,
          page = f.page ?? 1,
          offset = (page - 1) * size
        const filtered = this.rows.filter(
          (m) =>
            (!f.q || m.text.includes(f.q)) &&
            (!f.kind || f.kind === m.kind) &&
            (!f.state ||
              (f.state === 'deleting'
                ? m.deadline != null && m.deadline > now && m.deadline <= now + 30 * 86400
                : m.state === f.state)) &&
            (!f.persona_id || f.persona_id === m.persona_id) &&
            (!f.ids || f.ids.includes(m.id)),
        )
        const items = this.large
          ? Array.from({ length: size }, (_, i) => ({
              ...this.rows[i % this.rows.length],
              id: i + 1 + offset,
            }))
          : filtered.slice(offset, offset + size)
        return {
          items,
          total: this.large ? 100000 : filtered.length,
          page,
          size,
          degraded: this.offline ? ['已使用本地关键词检索。'] : [],
        }
      }
      case 'detail': {
        const m = this.rows.find((m) => m.id === request.body.id) ?? this.rows[0]
        return {
          memory: m,
          participants: this.participants,
          speakers: this.speakers,
          entities: [{ name: '乌龙茶', kind: 'topic', relation: '喜欢' }],
          versions: [],
          related: this.rows.slice(1, 4),
          reason: '用户偏好 · 全文与事实命中',
        }
      }
      case 'save': {
        const { identity, id, ...rest } = request.body
        const m = { ...sample(0), ...identity, ...rest, id: id ?? 5000 } as Memory
        this.rows = [m, ...this.rows.filter((row) => row.id !== m.id)]
        return { memory: m }
      }
      case 'batch': {
        const { ids, action } = request.body
        if (action === 'delete') this.rows = this.rows.filter((row) => !ids.includes(row.id))
        else
          for (const m of this.rows.filter((row) => ids.includes(row.id))) {
            if (action === 'pin' || action === 'unpin') m.pinned = action === 'pin'
          }
        return { count: ids.length }
      }
      case 'qq_display':
        return {
          items: request.body.targets.map((i) => ({
            user: i.group_id ? '云朵同学' : '晴空',
            group: i.group_id ? '摄影小组' : '',
          })),
        }
      case 'purge_options': {
        const { field, filters, q, after } = request.body
        const rows = new Map()
        for (const m of this.rows) {
          if (Object.entries(filters).some(([k, v]) => m[k as keyof Memory] !== v)) continue
          const value = m[field]
          if (value > after && value.includes(q)) rows.set(value, { value, identity: identityOf(m) })
        }
        return { items: Array.from(rows.values()).slice(0, 60), more: rows.size > 60 }
      }
      case 'purge':
        return {
          count: this.rows.filter((m) => m.user_id === request.body.user_id).length,
          evidence_count: 12,
          profile_count: 1,
          snapshot: 'preview-handle',
        }
      case 'import':
        return { count: request.body.items.length }
      case 'people': {
        const rows =
          this.profiles ??
          (this.rows.length ? [this.user, ...Array.from({ length: 11 }, (_, i) => person(i + 1))] : [])
        const { page = 1, size = 24 } = request.body
        return { items: rows.slice((page - 1) * size, page * size), total: rows.length }
      }
      case 'person':
        return {
          person: this.user,
          graph_focus: this.network?.nodes[0]?.id,
          memories: recent,
          relations: [{ name: '阿昀', kind: 'person', relation: '摄影搭档', memory_id: 2 }],
          history: trend.map((d) => ({ day: d.day, count: d.new })),
        }
      case 'profile': {
        const { name, aliases, binding } = request.body
        this.user = { ...this.user, name, binding, aliases }
        return { person: this.user }
      }
      case 'graph': {
        if (this.network) {
          const { edges, ...rest } = this.network
          const snapshot = 'a'.repeat(64)
          if ('snapshot' in request.body && request.body.snapshot === snapshot)
            return { unchanged: true, snapshot }
          const index = (id: string) => rest.nodes.findIndex((n) => n.id === id)
          const links = edges.map((e) => [
            index(e.source),
            index(e.target),
            e.label,
            e.kind,
            e.count,
            e.memory_ids,
            e.via?.map(index),
          ])
          return { ...rest, links, snapshot }
        }
        if (!this.rows.length) return { nodes: [], edges: [], truncated: false }
        const graph = exampleGraph()
        if (this.large) {
          for (let i = graph.nodes.length; i < (request.body.limit ?? 80); i++) {
            const item = graph.nodes[i % 26]
            const id = item.id + ':' + i
            graph.nodes.push({ ...item, id, label: '演示节点 ' + i })
            for (const n of [i - 1, Math.floor(i / 2), i % 26])
              graph.edges.push({ source: id, target: graph.nodes[n].id, label: '关联' })
          }
          graph.truncated = true
        }
        return graph
      }
      case 'lab': {
        const { identity, text, mode, budget } = request.body
        const result = labResult(identity, text, mode, budget)
        if (text.includes('未确定群') && result.selected.length === 0)
          result.miss_reason = 'group_unresolved'
        if (this.offline) result.degraded.push('向量模型不可用。')
        return result
      }
      case 'lifecycle':
        return {
          curves: Object.entries(this.settings.values)
            .filter(([k]) => k.startsWith('half_'))
            .map(([k, h]) => ({
              kind: k.slice(5),
              half_life: h,
              fading_days: h,
              dormant_days: Number(h) * 3,
              retention_days: k === 'half_summary' ? 180 : 365,
            })),
          upcoming: recent.slice(0, 2).map((m) => ({ ...m, deadline: m.event_at + 12 * 86400 })),
          protected: recent.slice(3, 4),
          jobs,
          historical: 84,
          forecast: { active: 408, fading: 185, dormant: 159, deleting: 16 },
        }
      case 'usage': {
        const sum = (k: keyof Omit<(typeof trend)[number], 'day'>) =>
          trend.reduce((s, row) => s + row[k], 0)
        return {
          ...state,
          models: ['memory-llm', 'bge-text'],
          tasks: ['recall', 'extract', 'embedding', 'rerank', 'deep', 'tool'],
          trend,
          input: sum('input'),
          output: sum('output'),
          estimated_input: sum('estimated_input'),
          estimated_output: sum('estimated_output'),
          injected: sum('injected'),
          embedding: sum('embedding'),
          rerank: sum('rerank'),
          extract: sum('extract'),
          deep: sum('deep'),
          cache_read: Math.round(sum('input') * 0.38),
          cache_miss: sum('input') - Math.round(sum('input') * 0.38),
          cache_write: null,
          cache_rate: 0.724,
          checks: 250,
          hits: 181,
          estimate_source: 'AstrBot',
          provider_cache_rate: 0.38,
          sources: [
            {
              task: 'extract',
              input: sum('input') - 8_000,
              output: sum('output') - 400,
              cache_read: Math.round(sum('input') * 0.38) - 2000,
              cache_miss: sum('input') - Math.round(sum('input') * 0.38) - 6000,
              cache_write: null,
              reported: 60,
              samples: 60,
              provider_cache_rate: (Math.round(sum('input') * 0.38) - 2000) / (sum('input') - 8000),
            },
            {
              task: 'deep',
              input: 8000,
              output: 400,
              cache_read: 2000,
              cache_miss: 6000,
              cache_write: null,
              reported: 8,
              samples: 8,
              provider_cache_rate: 0.25,
            },
          ],
          p50: 12.4,
          p95: 59.6,
          p99: 113.5,
          index_bytes: 4096025,
          failures: 3,
          degraded: 4,
          calls: 226,
        }
      }
      case 'diagnostics':
        return {
          ...state,
          fts: true,
          schema_version: 7,
          counter: { source: 'AstrBot', hits: 33, checks: 50 },
          activity: [
            { state: 'waiting', at: 1797534000 },
            { state: 'instant', at: 1797533999 },
            { state: 'online_timeout', at: 1797533998 },
          ],
          pending_evidence: 3,
          failure_counts: [{ category: 'TimeoutError', total: 3, last_at: 1797533999 }],
          integrity: 'ok',
          backups: [{ name: 'example-backup.sqlite', bytes: 5898253, created_at: 1797534000 }],
        }
      case 'maintenance':
        return { message: '已加入后台队列，可在任务记录查看结果。' }
    }
  }

  async open() {
    const page = this.page
    page.on('pageerror', (err) => this.errors.push(err.message))
    page.on('console', (msg) => {
      if (msg.type() === 'error') this.errors.push(msg.text().slice(0, 300))
    })
    const time = new Date('2026-12-18T10:20:00+08:00')
    if (this.controlClock) await page.clock.install({ time })
    else await page.clock.setFixedTime(time)
    await page.exposeFunction('__api', async (request: Command) => {
      this.calls.push(request)
      const data = this.answer(request)
      const error = this.failure
      if (this.hold && (!this.heldEndpoint || request.endpoint === this.heldEndpoint)) await this.hold
      if (this.delay) await new Promise((resolve) => setTimeout(resolve, this.delay))
      return error ? { ok: false, error } : { ok: true, data }
    })
    await page.route('**/*', async (route) => {
      const url = new URL(route.request().url())
      if (this.mockQQ && ['https://p.qlogo.cn', 'https://q1.qlogo.cn'].includes(url.origin)) {
        if (route.request().headers().referer) this.errors.push('Referrer sent to avatar host')
        this.photos.push(url.href)
        this.photoPeak = Math.max(this.photoPeak, ++this.photoActive)
        await new Promise((resolve) => setTimeout(resolve, 250))
        this.photoActive--
        if (url.searchParams.get('nk') === '22334455')
          return route.fulfill({ contentType: 'image/png', body: 'unavailable' })
        return route.fulfill({
          contentType: 'image/svg+xml',
          body: '<svg xmlns="http://www.w3.org/2000/svg" width="100" height="100"><circle cx="50" cy="50" r="50" fill="#435ac8"/><path d="M24 60L45 40L56 50L66 40L81 60Z" fill="white"/></svg>',
        })
      }
      if (url.origin !== parentOrigin) {
        this.errors.push('Unexpected external request')
        return route.abort()
      }
      const headers = {
        'Access-Control-Allow-Origin': '*',
        'Cache-Control': 'no-store',
        'X-Content-Type-Options': 'nosniff',
        'Content-Security-Policy': "frame-ancestors 'self'; object-src 'none'; base-uri 'self'",
      }
      if (url.pathname === '/')
        return route.fulfill({ contentType: 'text/html;charset=utf-8', body: shell })
      if (url.pathname === '/sdk.js')
        return route.fulfill({ headers, contentType: 'text/javascript;charset=utf-8', body: sdk })
      if (!url.pathname.startsWith(path)) return route.fulfill({ status: 404 })
      const file = resolve(base, url.pathname.slice(path.length) || 'index.html')
      if (!file.startsWith(base + sep)) return route.abort()
      if (extname(file) === '.html') {
        const body = readFileSync(file, 'utf8').replace('</body>', '<script src="/sdk.js"></script></body>')
        return route.fulfill({ headers, body, contentType: 'text/html;charset=utf-8' })
      }
      return route.fulfill({ headers, path: file })
    })
    await page.goto(parentOrigin + '/')
    const frame = page.frame('plugin')
    if (!frame) throw new Error('Plugin iframe did not load')
    await expect(frame.locator('.brand')).toBeVisible()
    return frame
  }
}
