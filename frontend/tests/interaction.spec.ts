import { expect, test as base, type Frame, type Locator } from '@playwright/test'
import { readFileSync } from 'node:fs'
import { identityOf } from '../src/format'
import { sample } from './examples'
import { Sandbox, navigate } from './host'

const test = base.extend<{ host: Sandbox }>({
  host: async ({ page }, use) => {
    const host = new Sandbox(page)
    await use(host)
    expect(host.errors).toEqual([])
  },
})

function button(frame: Frame | Locator, name: string) {
  return frame.getByRole('button', { name, exact: true })
}
function upload(content: string, name = 'demo.json') {
  return { name, mimeType: 'application/json', buffer: Buffer.from(content, 'utf8') }
}

test('empty workspace, host theme sync, provider fallback and building index', async ({ page, host }) => {
  host.rows = []
  host.providers = []
  const f = await host.open()
  await expect(f.getByText('从第一条记忆开始')).toBeVisible()
  await expect(f.getByText('本地模式')).toBeVisible()
  const theme = f.getByLabel('显示主题')
  const html = f.locator('html')
  const setTheme = (value: boolean) =>
    page.evaluate(
      (dark) => (window as unknown as { hostTheme: (v: boolean) => void }).hostTheme(dark),
      value,
    )
  await setTheme(true)
  await expect(html).toHaveAttribute('data-mode', 'dark')
  await theme.selectOption('light')
  await setTheme(false)
  await setTheme(true)
  await expect(html).toHaveAttribute('data-mode', 'light')
  await theme.selectOption('auto')
  await expect(html).toHaveAttribute('data-mode', 'dark')
  await navigate(f, '记忆管理', '.empty strong')
  await expect(f.getByText('没有匹配的记忆')).toBeVisible()
  await navigate(f, '人物', '.empty strong')
  await expect(f.getByText('暂无匹配的人物')).toBeVisible()
  await navigate(f, '图谱', '.empty strong')
  await expect(f.locator('.node')).toHaveCount(0)
  host.offline = true
  host.rows = [sample(0)]
  await navigate(f, '概览', '.trends')
  await button(f, '刷新页面数据').click()
  await expect(f.getByText(/当前使用本地检索/)).toBeVisible()
  await expect(f.locator('.badge.failed')).toBeVisible()
  host.offline = false
  host.rebuilding = true
  await button(f, '刷新页面数据').click()
  await expect(f.getByText('重建中')).toBeVisible()
  await expect(f.getByText('待处理 494')).toBeVisible()
  await expect(f.getByText('已处理 358 / 852')).toBeVisible()
})

test('admin-only view clears private content and can reconnect after denial or network loss', async ({
  host,
}) => {
  host.failure = '仅限已认证的 AstrBot 管理员'
  const f = await host.open()
  const reconnect = button(f, '重新连接')
  await expect(f.getByText('无法访问')).toBeVisible()
  await expect(button(f, '记忆管理')).toBeDisabled()
  await expect(f.getByText(host.rows[0].text)).toHaveCount(0)
  host.failure = 'Network Error'
  await reconnect.click()
  await expect(f.getByText(/连接中断/)).toBeVisible()
  host.failure = ''
  await reconnect.click()
  await expect(f.getByText(host.rows[0].text)).toBeVisible()
  await navigate(f, '记忆管理', '.entries')
  host.failure = '403 Forbidden'
  await f.locator('button.columns').first().click()
  await expect(f.getByText('无法访问')).toBeVisible()
  await expect(f.locator('dialog, .entries')).toHaveCount(0)
  await expect(f.getByText(host.rows[0].text)).toHaveCount(0)
  host.failure = ''
  await reconnect.click()
  await expect(f.locator('.trends')).toBeVisible()
})

test('slow list cannot overwrite a newer search, paid ranking is opt-in and never retried after edit', async ({
  host,
}) => {
  const f = await host.open()
  await navigate(f, '记忆管理', '.entries')
  await f.getByLabel('搜索记忆').fill('不会命中')
  host.delay = 700
  await button(f, '搜索').click()
  await expect(button(f, '搜索')).toBeDisabled()
  await expect.poll(() => host.requests('memories').at(-1)?.q).toBe('不会命中')
  host.delay = 0
  await button(f, '重置筛选').click()
  await expect(f.locator('article.entry')).toHaveCount(20)
  await f.waitForTimeout(750)
  await expect(f.locator('article.entry')).toHaveCount(20)
  await button(f, '下一页').click()
  await expect(f.locator('article.entry')).toHaveCount(16)
  await button(f, '时间线').click()
  await expect(f.locator('.group-title').first()).toBeVisible()
  expect(host.requests('memories').at(-1)).toMatchObject({ sort: 'event_at', page: 1 })
  await f.getByLabel('搜索记忆').fill('乌龙茶')
  await f.getByLabel('语义搜索').check()
  await button(f, '搜索').click()
  await button(f, '取消').click()
  expect(host.requests('memories').filter((q) => q.semantic)).toHaveLength(0)
  await button(f, '搜索').click()
  await button(f, '继续搜索').click()
  await expect(f.getByText('按相关性')).toBeVisible()
  await expect(button(f, '时间线')).toBeDisabled()
  await f.locator('button.columns').first().click()
  await button(f, '固定').click()
  await expect(button(f, '解除固定')).toBeVisible()
  await button(f, '关闭').click()
  await expect(f.getByLabel('语义搜索')).not.toBeChecked()
  expect(host.requests('memories').filter((q) => q.semantic)).toHaveLength(1)
  await expect.poll(() => host.requests('memories').at(-1)?.semantic).toBe(false)
})

test('manual write, escaped text, immutable identity, revision check and delete cancellation', async ({
  host,
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 844 })
  const f = await host.open()
  await button(f, '新建记忆').click()
  const payload = '<img src="/demo" onerror="window.bad=1"> 只按文字显示'
  await f.getByLabel('记忆正文').fill(payload)
  await f.getByLabel('从近期会话选择').selectOption('0')
  await f.getByLabel('记忆范围').selectOption('persona')
  await button(f, '保存记忆').click()
  await expect(f.getByText('确认记忆范围')).toBeVisible()
  expect(host.requests('save')).toHaveLength(0)
  await button(f, '确认保存').click()
  await expect(f.locator('.body-text')).toHaveText(payload)
  await expect(f.locator('.body-text img')).toHaveCount(0)
  const saved = host.requests('save')[0]
  expect(saved).toMatchObject({
    identity: identityOf(sample(0)),
    text: payload,
    scope: 'persona',
    confirm: true,
  })
  expect(saved).not.toHaveProperty('entities')
  await button(f, '编辑').click()
  await expect(f.getByLabel('从近期会话选择')).toHaveCount(0)
  await f.getByLabel('记忆正文').fill('日落后散步')
  await button(f, '取消').click()
  await expect(f.getByText('舍弃编辑内容？')).toBeVisible()
  await button(f.getByRole('dialog', { name: '舍弃编辑内容？' }), '取消').click()
  await button(f, '保存记忆').click()
  await button(f, '确认保存').click()
  await expect(f.locator('.body-text')).toHaveText('日落后散步')
  expect(host.requests('save')[1]).toMatchObject({ id: 5000, revision: 1, identity: saved.identity })
  await button(f, '归档').click()
  await button(f, '恢复').click()
  await expect(button(f, '归档')).toBeVisible()
  await button(f, '彻底删除').click()
  await expect(f.getByText(/整条历史版本链/)).toBeVisible()
  await button(f, '取消').click()
  expect(host.requests('batch').filter((q) => q.action === 'delete')).toHaveLength(0)
  await button(f, '彻底删除').click()
  await button(f.getByRole('dialog', { name: '彻底删除这条记忆？' }), '彻底删除').click()
  await expect(f.locator('dialog')).toHaveCount(0)
  expect(host.requests('batch').at(-1)).toEqual({ ids: [5000], action: 'delete', confirm: true })
})

test('batch operations reject different owners, use selected IDs and require explicit scope confirmation', async ({
  host,
}) => {
  const f = await host.open()
  await navigate(f, '记忆管理', '.entries')
  const first = f.getByLabel('选择记忆 1', { exact: true })
  const select = f.getByLabel('批量操作')
  await first.check()
  await f.getByLabel('选择记忆 2', { exact: true }).check()
  await select.selectOption('merge')
  await button(f, '执行').click()
  await expect(f.getByText(/所选记录的身份或范围不同/)).toBeVisible()
  await expect(button(f, '合并记忆')).toBeDisabled()
  await button(f, '取消').click()
  await f.getByLabel('选择记忆 2', { exact: true }).uncheck()
  await f.getByLabel('选择记忆 13', { exact: true }).check()
  await button(f, '执行').click()
  await f.getByLabel('合并后的正文').fill('合并后的演示文本')
  await button(f, '合并记忆').click()
  await button(f.getByRole('dialog', { name: '确认合并记忆？' }), '合并记忆').click()
  await expect(f.locator('dialog')).toHaveCount(0)
  expect(host.requests('batch').at(-1)).toEqual({
    ids: [1, 13],
    action: 'merge',
    text: '合并后的演示文本',
    confirm: true,
  })
  await first.check()
  await select.selectOption('scope')
  await button(f, '执行').click()
  await f.getByLabel('新范围').selectOption('bot')
  await button(f, '调整范围').click()
  await expect(f.getByText(/将 1 条记忆设为/)).toBeVisible()
  expect(host.requests('batch')).toHaveLength(1)
  await button(f.getByRole('dialog', { name: '确认调整范围？' }), '调整范围').click()
  await expect(f.locator('dialog')).toHaveCount(0)
  expect(host.requests('batch').at(-1)).toEqual({ ids: [1], action: 'scope', scope: 'bot', confirm: true })
  await f.getByLabel('选择当前页').check()
  await select.selectOption('delete')
  await button(f, '执行').click()
  await button(f, '彻底删除').click()
  const confirm = button(f.getByRole('dialog', { name: '确认彻底删除？' }), '彻底删除')
  await expect(confirm).toBeDisabled()
  await f.getByLabel('输入「删除」以确认').fill('删除')
  await confirm.click()
  await expect(f.locator('dialog')).toHaveCount(0)
  expect(host.requests('batch').at(-1)?.ids).toHaveLength(20)
})

test('browser downloads, bounded import and explicit exclusion of archived, stale and extraneous data', async ({
  host,
  page,
}) => {
  const f = await host.open()
  await navigate(f, '记忆管理', '.entries')
  await f.getByLabel('选择记忆 1', { exact: true }).check()
  await button(f, '导出').click()
  await button(f, 'JSONL').click()
  const pending = page.waitForEvent('download')
  await button(f, '下载文件').click()
  const file = await pending
  expect(file.suggestedFilename()).toMatch(/\.jsonl$/)
  expect(JSON.parse(readFileSync(await file.path(), 'utf8'))).toEqual(sample(0))
  expect(host.requests('export')[0]).toEqual({ ids: [1], page: 1, size: 100 })
  await button(f, '导入').click()
  const input = f.getByLabel('记忆文件')
  await input.setInputFiles(upload('x'.repeat(1024 * 1024 + 1)))
  await expect(f.getByRole('alert')).toContainText('超过')
  await input.setInputFiles(upload('bad json'))
  await expect(f.getByRole('alert')).toContainText('UTF-8 JSON')
  await input.setInputFiles(upload(JSON.stringify([{ ...sample(0), group_id: {} }])))
  await expect(f.getByRole('alert')).toContainText('无效的身份')
  const rows = ['active', 'superseded', 'expired', 'archived'].map((state, i) => ({
    ...sample(i),
    state,
    unused: 'ignored',
  }))
  await input.setInputFiles(upload(rows.map((row) => JSON.stringify(row)).join('\n'), 'list.jsonl'))
  await expect(f.getByText(/已排除 3 条/)).toBeVisible()
  await button(f, '确认导入').click()
  expect(host.requests('import')).toHaveLength(0)
  await button(f.getByRole('dialog', { name: '导入 1 条记忆？' }), '导入').click()
  await expect(f.locator('dialog')).toHaveCount(0)
  const request = host.requests('import')[0]
  expect(request.confirm).toBe(true)
  expect(request.items).toHaveLength(1)
  expect(request.items[0]).toMatchObject({
    text: sample(0).text,
    state: 'active',
    ...identityOf(sample(0)),
  })
  expect(request.items[0]).not.toHaveProperty('id')
  expect(request.items[0]).not.toHaveProperty('unused')
})

test('identity links are confirmed and irreversible cleanup uses exactly the reviewed snapshot', async ({
  host,
}) => {
  const f = await host.open()
  await navigate(f, '人物', '.profile')
  await f.locator('.profile').first().click()
  await button(f, '共同经历').click()
  await button(f, '编辑档案').click()
  await f.getByLabel('姓名或称呼').fill('小林')
  await f.getByLabel('别名（每行一个').fill('树木\n树木\n林')
  await f.getByLabel('跨平台绑定标识').fill('same-owner')
  await button(f, '保存档案').click()
  await expect(f.getByText(/请先核实均属于同一人/)).toBeVisible()
  expect(host.requests('profile')).toHaveLength(0)
  await button(f.getByRole('dialog', { name: '保存人物档案？' }), '保存档案').click()
  await expect(f.locator('dialog h2').last()).toHaveText('小林')
  expect(host.requests('profile')[0]).toMatchObject({
    identity: identityOf(sample(0)),
    name: '小林',
    aliases: ['树木', '林'],
    binding: 'same-owner',
    confirm: true,
  })
  await f.getByText('清理此人物的记忆').click()
  await button(f, '预览清理范围').click()
  const cleanup = button(f, '彻底清理')
  await expect(cleanup).toBeDisabled()
  await expect(f.getByText(/原文证据 12 条、人物档案 1 份/)).toBeVisible()
  const scope = {
    platform_id: 'webchat',
    adapter_id: 'webchat-01',
    bot_id: 'lumen',
    persona_id: '云朵',
    user_id: 'mori',
  }
  expect(host.requests('purge')).toEqual([scope])
  await f.getByLabel('输入「清理」以确认').fill('清理')
  await cleanup.click()
  await expect(f.locator('dialog')).toHaveCount(0)
  expect(host.requests('purge').at(-1)).toEqual({
    ...scope,
    confirm: true,
    count: 3,
    evidence_count: 12,
    profile_count: 1,
    snapshot: 'preview-handle',
  })
})

test('graph highlights real paths, follows links and bounds a large neighborhood', async ({
  page,
  host,
}) => {
  const f = await host.open()
  await navigate(f, '图谱', '.node')
  const first = f.locator('.node').first()
  const start = await first.boundingBox()
  if (!start) throw new Error('Missing first node')
  const [x, y] = [start.x + start.width / 2, start.y + start.height / 2]
  await page.mouse.move(x, y)
  await page.mouse.down()
  await page.mouse.move(x + 50, y + 30, { steps: 4 })
  await page.mouse.up()
  const end = await first.boundingBox()
  expect(end!.x - start.x).toBeGreaterThan(45)
  expect(end!.y - start.y).toBeGreaterThan(25)
  const zoom = f.locator('.map-controls span')
  const original = await zoom.innerText()
  await button(f, '放大').click()
  await expect(zoom).not.toHaveText(original)
  await button(f, '适合视口').click()
  await f.getByLabel('定位节点').selectOption('m:memory:1')
  await expect(first).toHaveAttribute('aria-pressed', 'true')
  await expect(f.locator('.edges line.on')).toHaveCount(2)
  await f.getByLabel('查看路径').selectOption('p:2:澄月')
  await expect(f.locator('.route li')).toHaveCount(4)
  await expect(f.locator('.edges line.on')).toHaveCount(3)
  await button(f, '查看记忆').click()
  await expect(f.locator('.body-text')).toHaveText(sample(0).text)
  await button(f, '关闭').click()
  await button(f, '展开关联').click()
  await expect(button(f, '返回搜索结果')).toBeVisible()
  await expect.poll(() => host.requests('graph').at(-1)).toMatchObject({ focus: 'm:memory:1', limit: 80 })
  host.large = true
  await button(f, '范围与数量').click()
  await f.getByLabel('最多显示节点').selectOption('250')
  await f.getByLabel('用户 ID').fill('mori')
  await button(f, '应用').click()
  await expect(f.locator('.node')).toHaveCount(250)
  await expect(f.getByText(/仅显示局部/)).toBeVisible()
  expect(host.requests('graph').at(-1)).toEqual({ user_id: 'mori', limit: 250 })
  await button(f.locator('.kinds'), '项目').click()
  await expect.poll(() => host.requests('graph').at(-1)?.kind).toBe('project')
})

test('local lab stays offline, comparing model strategies needs approval, and a group can yield no result', async ({
  host,
}) => {
  const f = await host.open()
  await navigate(f, '召回实验室', '.controls')
  await f.getByLabel('模拟消息').fill('我喜欢喝什么？')
  await button(f, '运行实验').click()
  await expect(f.locator('.summary pre')).toContainText('乌龙茶')
  expect(host.requests('lab')[0]).toMatchObject({
    mode: 'keyword',
    allow_models: false,
    rerank: false,
    budget: 600,
    text: '我喜欢喝什么？',
    identity: identityOf(sample(0)),
  })
  await f.getByLabel('对比策略').check()
  await f.getByLabel('对照策略').selectOption('hybrid')
  await f.getByLabel('启用重排序').check()
  await f.getByText('时间范围与近期对话').click()
  await f.getByLabel('起始日期').fill('2026-11-10')
  await f.getByLabel('结束日期').fill('2026-12-18')
  await f.getByLabel('最近消息').fill('第一\n第二\n第三\n第四\n第五')
  await f.getByLabel('Token 预算').fill('350')
  await button(f, '运行对比').click()
  await button(f, '取消').click()
  expect(host.requests('lab')).toHaveLength(1)
  await button(f, '运行对比').click()
  await button(f, '允许运行').click()
  await expect(f.locator('.comparison button')).toHaveCount(2)
  expect(host.requests('lab')[1]).toMatchObject({
    mode: 'keyword',
    allow_models: false,
    rerank: false,
    budget: 350,
  })
  expect(host.requests('lab')[2]).toMatchObject({
    mode: 'hybrid',
    allow_models: true,
    rerank: true,
    budget: 350,
    recent: ['第二', '第三', '第四', '第五'],
    start: Date.parse('2026-11-10T00:00:00+08:00') / 1000,
    end: Date.parse('2026-12-19T00:00:00+08:00') / 1000,
  })
  await f.locator('.comparison button').last().click()
  await expect(f.locator('.summary .badge')).toHaveText('混合检索')
  await f.locator('summary').filter({ hasText: '过滤' }).first().click()
  await expect(f.getByText('已被替代')).toBeVisible()
  await f.getByLabel('对比策略').uncheck()
  await button(f, '群聊').click()
  await f.getByLabel('群聊 ID').fill('other-room')
  await button(f, '运行实验').click()
  await expect(f.getByText('本次没有注入任何记忆。')).toBeVisible()
  expect(host.requests('lab').at(-1)?.identity).toMatchObject({
    group_id: 'other-room',
    conversation_id: '',
    source_session_id: '',
  })
  expect([...new Set(host.calls.map((c) => c.endpoint))]).toEqual(['overview', 'lab'])
})

test('leaving a slow comparison stops the pending second paid call', async ({ host }) => {
  const f = await host.open()
  await navigate(f, '召回实验室', '.controls')
  host.delay = 500
  await f.getByLabel('模拟消息').fill('演示消息')
  await f.getByLabel('对比策略').check()
  await button(f, '运行对比').click()
  await button(f, '允许运行').click()
  await expect(f.getByText('正在查找相关记忆')).toBeVisible()
  await navigate(f, '概览', '.trends')
  await f.waitForTimeout(550)
  expect(host.requests('lab')).toHaveLength(1)
  expect(host.requests('lab')[0].allow_models).toBe(false)
})

test('lifecycle simulation is read-only, usage separates estimates and sends local date boundaries', async ({
  host,
}) => {
  const f = await host.open()
  await navigate(f, '生命周期', '.forecast')
  await button(f, '365 天').click()
  await expect(f.getByText('未来 365 天')).toBeVisible()
  const multiplier = f.getByLabel('模拟半衰期倍数')
  await multiplier.press('ArrowRight')
  await expect(multiplier).toHaveValue('2.25')
  await expect(f.locator('.forecast .counts')).toHaveAttribute('aria-busy', 'false')
  expect(host.requests('lifecycle')).toEqual([{ days: 30 }, { days: 365 }])
  expect(host.requests('configure')).toHaveLength(0)
  await button(f, '调整半衰期').click()
  await expect(f.locator('[data-setting=half_episode] input')).toBeFocused()
  await navigate(f, '用量', '.model-panel')
  await f.getByLabel('从', { exact: true }).fill('2026-12-01')
  await f.getByLabel('至', { exact: true }).fill('2026-12-18')
  await f.getByLabel('人格', { exact: true }).fill('云朵')
  await f.getByLabel('模型', { exact: true }).fill('bge-text')
  await f.getByLabel('任务类型').selectOption('embedding')
  await button(f, '筛选').click()
  await button(f, '估算').click()
  await expect(f.getByText('估算输入')).toBeVisible()
  expect(host.requests('usage').at(-1)).toEqual({
    persona_id: '云朵',
    model: 'bge-text',
    task: 'embedding',
    start: Date.parse('2026-12-01T00:00:00+08:00') / 1000,
    end: Date.parse('2026-12-19T00:00:00+08:00') / 1000,
  })
  await button(f, '调整模型预算').click()
  await expect(f.locator('[data-setting=daily_calls] input')).toBeFocused()
})

test('strategy presets only edit the draft and retain provider, access and tool decisions', async ({
  host,
}) => {
  host.settings.values.model_timeout = 132
  host.settings.values.activity_log = '关闭'
  const f = await host.open()
  const original = structuredClone(host.settings.values)
  await navigate(f, '设置', '.config')
  const choose = (s: string) => f.locator('.choices button').filter({ hasText: s })
  const review = button(f, '检查并保存')
  await expect(choose('均衡')).toHaveAttribute('aria-pressed', 'true')
  await expect(review).toBeDisabled()
  await choose('轻量').click()
  await expect(choose('轻量')).toHaveAttribute('aria-pressed', 'true')
  await review.click()
  await expect(f.locator('dialog')).toContainText('480')
  await button(f, '返回编辑').click()
  await choose('均衡').click()
  await expect(review).toBeDisabled()
  await choose('深度').click()
  await expect(choose('深度')).toHaveAttribute('aria-pressed', 'true')
  await button(f, '概览').click()
  await expect(f.getByText('放弃未保存的设置？')).toBeVisible()
  await button(f, '取消').click()
  await review.click()
  await expect(f.locator('dialog')).toContainText('可能增加模型调用费用')
  await expect(f.locator('dialog')).toContainText('2000')
  expect(host.requests('configure')).toHaveLength(0)
  expect(host.settings.values).toEqual(original)
  await button(f, '确认保存').click()
  await expect(f.locator('dialog')).toHaveCount(0)
  expect(host.requests('configure')).toHaveLength(1)
  expect(host.requests('configure')[0]).toEqual({
    version: 'fixture-1',
    confirm: true,
    values: { ...original, ...host.settings.presets.deep },
  })
  expect(host.settings.values).toMatchObject({
    embedding_provider: 'bge-text',
    activity_log: '关闭',
    deny_users: ['private-demo'],
    tool_evidence: true,
  })
  await expect(review).toBeDisabled()
})

test('activity logging can be changed without a model or access warning', async ({ host }) => {
  const f = await host.open()
  await navigate(f, '设置', '.config')
  await f.getByLabel('查找设置').fill('记忆日志')
  const level = f.locator('[data-setting=activity_log] select')
  await expect(level).toHaveValue('标准')
  await level.selectOption('详细')
  await button(f, '检查并保存').click()
  await expect(f.locator('dialog')).toContainText('记忆日志详细程度')
  await expect(f.locator('dialog')).not.toContainText('模型调用费用')
  await button(f, '确认保存').click()
  await expect(f.locator('dialog')).toHaveCount(0)
  expect(host.settings.values.activity_log).toBe('详细')
})

test('configuration validation, file preview and replacing the draft with defaults', async ({
  host,
  page,
}) => {
  const f = await host.open()
  await navigate(f, '设置', '.config')
  const review = button(f, '检查并保存')
  await f.getByLabel('查找设置').fill('max_tokens')
  const maxTokens = f.locator('[data-setting=max_tokens] input')
  await maxTokens.fill('-1')
  await review.click()
  await expect(maxTokens).toHaveAttribute('aria-invalid', 'true')
  await expect(f.locator('dialog')).toHaveCount(0)
  await button(f, '撤销').click()
  await expect(review).toBeDisabled()
  const download = page.waitForEvent('download')
  await button(f, '导出配置').click()
  const file = await download
  const raw = JSON.parse(readFileSync(await file.path(), 'utf8'))
  expect(raw).toEqual(host.settings.values)
  const input = f.locator('input[type=file]')
  await input.setInputFiles(upload(JSON.stringify({ ...raw, extra: true })))
  await expect(f.getByRole('alert')).toContainText('未知字段')
  const oldValues = { ...raw, deny_users: ['other-demo'] }
  delete oldValues.activity_log
  await input.setInputFiles(upload(JSON.stringify(oldValues)))
  await expect(f.locator('dialog')).toContainText('other-demo')
  await expect(f.locator('dialog')).toContainText('访问范围或工具权限')
  await button(f, '返回编辑').click()
  await button(f, '恢复默认').click()
  await button(f, '载入默认值').click()
  await expect(f.locator('dialog')).toContainText('bge-text')
  expect(host.requests('configure')).toHaveLength(0)
  await button(f, '确认保存').click()
  await expect(f.locator('dialog')).toHaveCount(0)
  expect(host.settings.values).toEqual(
    Object.fromEntries(Object.entries(host.settings.schema).map(([k, v]) => [k, v.default])),
  )
})

test('restore and index rebuild are gated, backup selection is server-provided', async ({ host, page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  const f = await host.open()
  await navigate(f, '设置', '.config')
  await button(f, '维护与备份').click()
  await button(f, '立即备份').click()
  await expect.poll(() => host.requests('maintenance').at(-1)?.action).toBe('backup')
  await button(f, '恢复').click()
  const restore = button(f, '恢复备份')
  await expect(restore).toBeDisabled()
  await f.getByLabel('输入「恢复」以确认').fill('恢复')
  await restore.click()
  await expect
    .poll(() => host.requests('maintenance').at(-1))
    .toEqual({ action: 'restore', confirm: true, name: 'example-backup.sqlite' })
  await button(f, '重建索引').click()
  await expect(f.locator('dialog')).toContainText('可能产生模型调用费用')
  await button(f, '取消').click()
  expect(host.requests('maintenance')).toHaveLength(2)
  await button(f, '重建索引').click()
  await button(f.getByRole('dialog'), '重建索引').click()
  await expect.poll(() => host.requests('maintenance').at(-1)).toEqual({ action: 'reindex', confirm: true })
  await button(f, '删除备份 example-backup.sqlite').click()
  await button(f, '删除备份').click()
  await expect
    .poll(() => host.requests('maintenance').at(-1))
    .toEqual({ action: 'remove_backup', confirm: true, name: 'example-backup.sqlite' })
})

test('model lab waits beyond three provider budgets and can discard an outstanding comparison', async ({
  host,
  page,
}) => {
  host.controlClock = true
  const f = await host.open()
  await navigate(f, '召回实验室', '.controls')
  await f.getByLabel('模拟消息').fill('演示深度检索')
  await f.getByLabel('检索策略').selectOption('deep')
  await f.getByLabel('对比策略').check()
  await f.getByLabel('对照策略').selectOption('hybrid')
  const resume = host.pauseResponses()
  await button(f, '运行对比').click()
  await button(f, '允许运行').click()
  await expect.poll(() => host.requests('lab').length).toBe(1)
  await page.clock.fastForward(911_000)
  await expect(f.getByRole('alert')).toHaveCount(0)
  await expect(f.getByText(/已等待 91\d 秒/)).toBeVisible()
  await button(f, '停止等待').click()
  await expect(f.getByLabel('检索策略')).toBeEnabled()
  resume()
  await f.getByLabel('对比策略').uncheck()
  await f.getByLabel('检索策略').selectOption('keyword')
  await f.getByLabel('模拟消息').fill('本地新实验')
  await button(f, '运行实验').click()
  await expect(f.locator('.summary')).toContainText('本地新实验')
  expect(host.requests('lab').map((q) => q.mode)).toEqual(['deep', 'keyword'])
  const releaseLocal = host.pauseResponses()
  await button(f, '运行实验').click()
  await expect.poll(() => host.requests('lab').length).toBe(3)
  await page.clock.fastForward(46_000)
  await expect(f.getByRole('alert')).toContainText('超时')
  releaseLocal()
})

test('stopping a long semantic search returns to local results and ignores late replies', async ({
  host,
  page,
}) => {
  host.controlClock = true
  const f = await host.open()
  await navigate(f, '记忆管理', '.entries')
  await f.getByLabel('搜索记忆').fill('乌龙茶')
  await f.getByLabel('语义搜索').check()
  const resume = host.pauseResponses()
  await button(f, '搜索').click()
  await button(f, '继续搜索').click()
  await expect.poll(() => host.requests('memories').at(-1)?.semantic).toBe(true)
  await page.clock.fastForward(911_000)
  await expect(f.getByText(/已等待 91\d 秒/)).toBeVisible()
  host.rows = [{ ...sample(0), text: '停止等待后的本地乌龙茶' }]
  await button(f, '停止等待').click()
  await expect.poll(() => host.requests('memories').at(-1)?.semantic).toBe(false)
  resume()
  await expect(f.locator('.entries')).toContainText('停止等待后的本地乌龙茶')
  await expect(f.locator('article.entry')).toHaveCount(1)
  await expect(f.getByLabel('语义搜索')).not.toBeChecked()
})
