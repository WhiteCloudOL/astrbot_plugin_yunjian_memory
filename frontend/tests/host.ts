import { readFileSync, existsSync } from 'node:fs'
import { extname, resolve, sep } from 'node:path'
import { expect, type Page, type Frame } from '@playwright/test'
import { identityOf } from '../src/format'
import type { Memory, Model, Routes } from '../src/types'
import { demoSettings, exampleGraph, jobs, labResult, models, person, sample, trend } from './examples'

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
  controlClock = false
  settings = demoSettings()
  rows = Array.from({ length: 36 }, (_, i) => sample(i))
  providers: Model[] = models
  user = person(0)
  constructor(readonly page: Page) {}

  pauseResponses() {
    let release!: () => void
    this.hold = new Promise<void>((resolve) => (release = resolve))
    return () => {
      this.hold = undefined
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
          total: !this.rows.length ? 0 : this.large ? 100000 : 852,
          active: this.rows.length ? (this.large ? 99496 : 486) : 0,
          fading: this.rows.length ? 172 : 0,
          dormant: this.rows.length ? 126 : 0,
          archived: this.rows.length ? 68 : 0,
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
        }
      }
      case 'settings':
        return this.settings
      case 'configure': {
        this.settings = { ...this.settings, version: 'fixture-2', values: request.body.values }
        return this.settings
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
            (!f.state || m.state === f.state) &&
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
          entities: [{ name: '乌龙茶', kind: 'topic', relation: '喜欢' }],
          versions: [],
          evidence: [
            {
              id: 1,
              message_id: 'msg-001',
              text: m.text,
              sender: m.user_id,
              at: m.created_at,
              role: 'user',
              reply_to: '',
              source_session_id: m.source_session_id,
            },
          ],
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
            if (action === 'archive') m.state = 'archived'
            if (action === 'restore') m.state = 'active'
            if (action === 'pin' || action === 'unpin') m.pinned = action === 'pin'
          }
        return { count: ids.length }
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
      case 'people':
        return {
          items: this.rows.length
            ? [this.user, ...Array.from({ length: 11 }, (_, i) => person(i + 1))]
            : [],
          total: this.rows.length ? 12 : 0,
        }
      case 'person':
        return {
          person: this.user,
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
              archive_days: Number(h) * 5,
            })),
          upcoming: recent.slice(0, 2).map((m) => ({ ...m, deadline: m.event_at + 12 * 86400 })),
          protected: recent.slice(3, 4),
          jobs,
          forecast: { active: 408, fading: 185, dormant: 159, archived: 100 },
        }
      case 'usage': {
        const sum = (k: keyof Omit<(typeof trend)[number], 'day'>) =>
          trend.reduce((s, row) => s + row[k], 0)
        return {
          ...state,
          models: ['demo-chat', 'bge-text'],
          tasks: ['recall', 'chat'],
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
          cache_read: null,
          cache_miss: null,
          cache_rate: 0.724,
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
          schema_version: 1,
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
      if (this.hold) await this.hold
      if (this.delay) await new Promise((resolve) => setTimeout(resolve, this.delay))
      return error ? { ok: false, error } : { ok: true, data }
    })
    await page.route('**/*', async (route) => {
      const url = new URL(route.request().url())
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
