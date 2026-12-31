import { expect, test as base, type Frame, type Locator } from '@playwright/test'
import { readFileSync } from 'node:fs'
import { identityOf } from '../src/format'
import { jobs, sample } from './examples'
import { Sandbox, navigate, pick } from './host'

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
function preventsUnload(frame: Frame) {
  return frame.evaluate(() => !window.dispatchEvent(new Event('beforeunload', { cancelable: true })))
}

test('QQ presentation is lazy and cached, scoped cleanup always previews raw IDs', async ({
  host,
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 844 })
  host.mockQQ = true
  host.rows = Array.from({ length: 18 }, (_, n) => ({
    ...sample(n),
    platform_id: 'aiocqhttp',
    adapter_id: 'one',
    bot_id: '76543210@main',
    persona_id: '云朵',
    user_id: n % 2 ? '22334455' : '11223344',
    group_id: '44556677',
    source_session_id: 'one:GroupMessage:44556677',
  }))
  const f = await host.open()
  await expect(f.locator('select,datalist')).toHaveCount(0)
  await f.locator('.qq-badge').nth(3).scrollIntoViewIfNeeded()
  await expect(f.getByText('云朵同学', { exact: true }).first()).toBeVisible()
  await expect(f.getByText('群 摄影小组', { exact: true }).first()).toBeVisible()
  await expect.poll(() => host.photos.length).toBe(3)
  await expect(f.locator('.qq-badge canvas:visible').first()).toBeVisible()
  await navigate(f, '记忆管理', '.entries')
  await expect(f.locator('.qq-owner').first()).toContainText('摄影小组')
  await expect(f.locator('.qq-badge[title*="22334455"] svg').first()).toBeVisible()
  expect(host.photoPeak).toBeLessThanOrEqual(2)
  expect(host.requests('qq_display').flatMap((r) => r.targets)).toHaveLength(2)
  await button(f, '记忆工具').click()
  await button(f, '清理记忆').click()
  const cleanup = f.getByRole('dialog', { name: '清理记忆', exact: true })
  const form = cleanup.locator('form')
  const choose = (name: string) => form.getByRole('combobox', { name, exact: true })
  await expect(form.getByRole('combobox')).toHaveCount(6)
  await choose('平台').click()
  await expect(f.getByRole('option').filter({ hasText: 'aiocqhttp' })).toBeVisible()
  await expect(f.getByRole('searchbox', { name: '搜索选项' })).toHaveCount(0)
  await f.getByRole('option').filter({ hasText: 'aiocqhttp' }).click()
  await expect(button(form, '预览清理范围')).toBeDisabled()
  await choose('用户 ID').click()
  const search = f.getByRole('searchbox', { name: '搜索选项' })
  await expect(search).toBeFocused()
  await expect(f.getByRole('option').filter({ hasText: '云朵同学' })).toHaveCount(2)
  await search.fill('22334455')
  await expect(f.getByRole('option').filter({ hasText: '11223344' })).toHaveCount(0)
  await expect(f.getByRole('listbox')).toHaveAttribute('aria-busy', 'false')
  await search.press('Enter')
  await expect(choose('用户 ID')).toHaveAttribute('data-value', '22334455')
  await expect(choose('用户 ID')).toBeFocused()
  await choose('来源会话').click()
  await expect(f.getByRole('option').filter({ hasText: '摄影小组' })).toBeVisible()
  await search.press('Escape')
  await expect(choose('来源会话')).toBeFocused()
  expect(host.requests('purge_options').at(-1)?.filters).toEqual({
    platform_id: 'aiocqhttp',
    user_id: '22334455',
  })
  await button(form, '预览清理范围').click()
  await expect(f.getByRole('dialog', { name: '彻底清理所选范围？' })).toContainText('22334455')
  await page.keyboard.press('Escape')
  await expect(choose('用户 ID')).toHaveAttribute('data-value', '22334455')
  await page.keyboard.press('Escape')
  await expect(cleanup).toHaveCount(0)
  await button(f, '记忆工具').click()
  await button(f, '清理记忆').click()
  await expect(button(form, '预览清理范围')).toBeDisabled()
  expect(host.requests('purge')).toEqual([{ platform_id: 'aiocqhttp', user_id: '22334455' }])
  expect(host.photos).toHaveLength(3)
})

test('rebind requires a fresh selection, occupied target consent and final confirmation', async ({
  host,
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 844 })
  const f = await host.open()
  await navigate(f, '记忆管理', '.entries')
  await button(f, '记忆工具').click()
  await button(f, '人格绑定').click()
  const dialog = f.getByRole('dialog', { name: '人格绑定', exact: true })
  const source = dialog.getByRole('combobox', { name: '记忆来源', exact: true })
  const target = dialog.getByRole('combobox', { name: '目标人格', exact: true })
  const apply = button(dialog, '重新绑定')
  await expect(target).toBeDisabled()
  await pick(source, '云朵')
  await expect(dialog.getByLabel('绑定预览')).toContainText('2 份已关联账号')
  await target.click()
  await expect(f.getByRole('option')).toHaveCount(2)
  await page.keyboard.press('Escape')
  await pick(target, '澄月')
  const consent = dialog.getByLabel('确认单独保留目标原有数据')
  await expect(apply).toBeDisabled()
  await consent.check()
  await expect(apply).toBeEnabled()
  await pick(target, '小星')
  await expect(consent).toHaveCount(0)
  await expect(apply).toBeEnabled()
  await pick(target, '澄月')
  await expect(consent).not.toBeChecked()
  await consent.check()
  await apply.click()
  const confirm = f.getByRole('dialog', { name: '确认重新绑定人格？' })
  await expect(confirm).toContainText('目标原有的 18 条记忆')
  await expect(button(confirm, '确认绑定')).toBeDisabled()
  await page.keyboard.press('Escape')
  expect(host.requests('rebind_persona')).toHaveLength(0)
  await apply.click()
  await confirm.getByLabel('输入「绑定」以确认').fill('绑定')
  await button(confirm, '确认绑定').click()
  await expect(dialog).toHaveCount(0)
  expect(host.requests('rebind_persona')).toEqual([
    {
      source: '云朵',
      target: '澄月',
      source_version: 'src',
      target_version: 'dst',
      keep_separate: true,
      confirm: true,
    },
  ])
  await expect(f.locator('button.columns').first()).toContainText('澄月')
})

test('rebind limits role-only sources to their original persona and counts occupied targets', async ({
  host,
  page,
}) => {
  const answer = host.answer.bind(host)
  host.answer = (request) => {
    const data = answer(request)
    if (request.endpoint === 'personas' && data && 'items' in data && data.items) {
      const [mixed, , roleOnly, unbound] = data.items
      Object.assign(mixed, { role_facts: 7, role_targets: ['澄月'] })
      Object.assign(roleOnly, { role_facts: 3, role_targets: ['澄月'] })
      Object.assign(unbound, { memories: 0, evidence: 0, profiles: 0, role_facts: 5, role_targets: [] })
    }
    return data
  }
  await page.setViewportSize({ width: 390, height: 844 })
  const f = await host.open()
  await navigate(f, '记忆管理', '.entries')
  await button(f, '记忆工具').click()
  await button(f, '人格绑定').click()
  const dialog = f.getByRole('dialog', { name: '人格绑定', exact: true })
  const source = dialog.getByRole('combobox', { name: '记忆来源', exact: true })
  const target = dialog.getByRole('combobox', { name: '目标人格', exact: true })
  await source.click()
  await expect(f.getByRole('option')).toHaveCount(3)
  await page.keyboard.press('Escape')
  await pick(source, '小星')
  await target.click()
  await expect(f.getByRole('option')).toHaveCount(1)
  await f.getByRole('option').click()
  await expect(dialog).toContainText('目标是原宿主人格')
  await pick(source, '云朵')
  await pick(target, '小星')
  await expect(dialog).toContainText('3 条角色生活事实')
  await expect(button(dialog, '重新绑定')).toBeDisabled()
  await dialog.getByLabel('确认单独保留目标原有数据').check()
  await button(dialog, '重新绑定').click()
  const confirm = f.getByRole('dialog', { name: '确认重新绑定人格？' })
  await expect(confirm).toContainText('7 条角色生活事实')
  await expect(confirm).toContainText('角色生活事实不会转给目标人格')
  await expect(confirm).toContainText('3 条角色生活事实')
  expect(host.requests('rebind_persona')).toHaveLength(0)
})

test('an open window can populate an idle empty library without a manual refresh', async ({
  page,
  host,
}) => {
  host.controlClock = true
  host.rows = []
  const answer = host.answer.bind(host)
  host.answer = (request) => {
    const data = answer(request)
    if (request.endpoint === 'overview' && data) Object.assign(data, { jobs: [], queue: 0 })
    return data
  }
  const f = await host.open()
  await navigate(f, '记忆管理', '.empty strong')
  await expect(f.getByText('没有匹配的记忆')).toBeVisible()
  const incoming = '周五去看海边的展览'
  host.rows = [{ ...sample(0), text: incoming }]
  await page.clock.fastForward(61_000)
  await expect(f.getByText(incoming)).toBeVisible()
  expect(host.requests('memories').every((r) => !r.semantic)).toBe(true)
  await page.clock.fastForward(61_000)
  await expect.poll(() => host.requests('overview').length).toBeGreaterThanOrEqual(3)
  expect(host.requests('memories')).toHaveLength(2)
})

test('empty workspace, host theme sync, provider fallback and building index', async ({ page, host }) => {
  host.rows = []
  host.providers = []
  const f = await host.open()
  await expect(f.getByText('从第一条记忆开始')).toBeVisible()
  await expect(f.getByText('未配置模型')).toBeVisible()
  expect(host.requests('settings')).toHaveLength(0)
  await button(f, '模型设置').click()
  await expect(f.locator('[data-setting=extract_provider] [role=combobox]')).toBeFocused()
  await navigate(f, '概览', '.trends')
  const theme = f.getByLabel('显示主题')
  const html = f.locator('html')
  const setTheme = (value: boolean) =>
    page.evaluate(
      (dark) => (window as unknown as { hostTheme: (v: boolean) => void }).hostTheme(dark),
      value,
    )
  await setTheme(true)
  await expect(html).toHaveAttribute('data-mode', 'dark')
  await pick(theme, 'light')
  await setTheme(false)
  await setTheme(true)
  await expect(html).toHaveAttribute('data-mode', 'light')
  await pick(theme, 'auto')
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
  await expect(button(f, '导出')).toBeDisabled()
  host.delay = 700
  await button(f, '搜索').click()
  await expect(button(f, '搜索')).toBeDisabled()
  await expect(button(f, '导出')).toBeDisabled()
  await expect.poll(() => host.requests('memories').at(-1)?.q).toBe('不会命中')
  host.delay = 0
  await button(f, '重置筛选').click()
  await expect(f.locator('article.entry')).toHaveCount(20)
  await f.waitForTimeout(750)
  await expect(button(f, '导出')).toBeEnabled()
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
  await f.getByLabel('语义搜索').uncheck()
  await expect(f.getByLabel('每页条数')).toBeDisabled()
  await expect(f.getByLabel('跳转页码')).toBeDisabled()
  await f.getByLabel('语义搜索').check()
  await expect(f.getByLabel('每页条数')).toBeEnabled()
  await expect(f.getByLabel('跳转页码')).toBeEnabled()
  await f.locator('button.columns').first().click()
  await button(f, '固定').click()
  await expect(button(f, '解除固定')).toBeVisible()
  await button(f, '关闭').click()
  await expect(f.getByLabel('语义搜索')).not.toBeChecked()
  expect(host.requests('memories').filter((q) => q.semantic)).toHaveLength(1)
  await expect.poll(() => host.requests('memories').at(-1)?.semantic).toBe(false)
  await expect(button(f, '导出')).toBeEnabled()
  await expect(f.locator('.filter-hint')).toHaveCount(0)
})

test('mobile role filter survives a single card pin and never starts a semantic search', async ({
  host,
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 844 })
  const f = await host.open()
  await navigate(f, '记忆管理', '.entries')
  const roles = f.getByRole('group', { name: '按角色查看记忆' })
  await button(roles, '云朵').click()
  await expect(f.locator('.entry')).toHaveCount(12)
  await button(f, '固定保护 · 记忆 1').click()
  await expect(button(f, '解除固定 · 记忆 1')).toBeVisible()
  expect(host.requests('batch').at(-1)).toEqual({ ids: [1], revisions: [1], action: 'pin', confirm: false })
  expect(host.requests('memories').at(-1)?.persona_id).toBe('云朵')
  await expect(f.locator('.entry')).toHaveCount(12)
  await f.getByLabel('选择记忆 1', { exact: true }).check()
  await expect(f.getByLabel('批量操作')).toBeVisible()
  await f.getByLabel('语义搜索').check()
  await button(roles, '澄月').click()
  await expect(f.getByText(/角色筛选尚未应用/)).toBeVisible()
  await expect(f.getByLabel('批量操作')).toHaveCount(0)
  await expect(f.getByLabel('选择当前页')).toBeDisabled()
  expect(host.requests('memories').at(-1)?.persona_id).toBe('云朵')
  expect(host.requests('memories').some((q) => q.semantic)).toBe(false)
})

test('reset discards invalid date drafts even when the applied range stays the same', async ({ host }) => {
  const f = await host.open()
  await navigate(f, '记忆管理', '.entries')
  await button(f, '筛选').click()
  const start = f.getByLabel('起始日期')
  await start.fill('2026-99-99')
  await expect(button(f, '导出')).toBeDisabled()
  await button(f, '重置筛选').click()
  await expect(start).toHaveValue('')
  await expect(button(f, '导出')).toBeEnabled()
  await navigate(f, '用量', '.model-panel')
  const from = f.getByLabel('从', { exact: true })
  const initial = await from.inputValue()
  await from.fill('2026-02-30')
  await button(f, '清除用量筛选').click()
  await expect(from).toHaveValue(initial)
  expect(await from.evaluate((input: HTMLInputElement) => input.checkValidity())).toBe(true)
})

test('role shortcuts keep the selected persona and manual writes reject an empty persona', async ({
  host,
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 844 })
  const f = await host.open()
  await navigate(f, '记忆管理', '.entries')
  await button(f, '澄月').click()
  await button(f, '角色生活事实').click()
  await expect.poll(() => host.requests('role_facts').at(-1)?.persona_id).toBe('澄月')
  await button(f, '关闭').click()
  await button(f, '新建记忆').click()
  const form = f.locator('#memory-form')
  const persona = form.getByRole('combobox', { name: /人格 ID/ })
  await expect(persona).toHaveAttribute('data-value', '澄月')
  await pick(form.getByLabel('从近期会话选择'), '0')
  await expect(persona).toHaveAttribute('data-value', '云朵')
  await pick(persona, '')
  await f.getByLabel('记忆正文').fill('周末带上手账本')
  await button(f, '保存记忆').click()
  await expect(persona).toBeFocused()
  await expect(persona).toHaveAttribute('aria-invalid', 'true')
  expect(host.requests('save')).toHaveLength(0)
  await pick(persona, '云朵')
  await button(f, '保存记忆').click()
  await expect.poll(() => host.requests('save')[0]?.identity.persona_id).toBe('云朵')
})

test('editing a shared event preserves an oversized merged graph without rewriting its entities', async ({
  host,
}) => {
  host.rows[0].kind = 'episode'
  host.participants = ['alice', 'bob']
  const answer = host.answer.bind(host)
  host.answer = (request) => {
    const result = answer(request)
    if (request.endpoint === 'detail' && result) {
      const entities = Array.from({ length: 26 }, (_, i) => ({
        name: '步骤' + i,
        kind: 'topic',
        relation: '包含',
      }))
      Object.assign(result, { entities })
    }
    return result
  }
  const f = await host.open()
  await navigate(f, '记忆管理', '.entries')
  await f.locator('button.columns').first().click()
  await button(f, '编辑').click()
  await f.getByLabel('记忆类型').click()
  await expect(f.getByRole('option', { name: '偏好', exact: true })).toHaveAttribute(
    'aria-disabled',
    'true',
  )
  await f.getByRole('option', { name: '经历', exact: true }).click()
  await f.getByLabel('记忆正文').fill('手账本已经画完了')
  await button(f, '查看与调整').click()
  await button(f, '移除实体').first().click()
  await button(f, '保存记忆').click()
  await expect(f.getByText(/还需移除 1 个/)).toBeFocused()
  expect(host.requests('save')).toHaveLength(0)
  await button(f, '恢复原关联').click()
  await button(f, '保存记忆').click()
  await expect.poll(() => host.requests('save').length).toBe(1)
  expect(host.requests('save')[0]).not.toHaveProperty('entities')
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
  await pick(f.getByLabel('从近期会话选择'), '0')
  await pick(f.getByLabel('记忆范围'), 'persona')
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
  expect(await preventsUnload(f)).toBe(true)
  await button(f, '取消').click()
  await expect(f.getByText('舍弃编辑内容？')).toBeVisible()
  await button(f.getByRole('dialog', { name: '舍弃编辑内容？' }), '取消').click()
  await button(f, '保存记忆').click()
  await button(f, '确认保存').click()
  await expect(f.locator('.body-text')).toHaveText('日落后散步')
  expect(await preventsUnload(f)).toBe(false)
  expect(host.requests('save')[1]).toMatchObject({ id: 5000, revision: 1, identity: saved.identity })
  await expect(button(f, '归档')).toHaveCount(0)
  await expect(f.getByText('预计删除', { exact: true })).toBeVisible()
  await button(f, '彻底删除').click()
  await expect(f.getByText(/整条历史版本链/)).toBeVisible()
  await button(f, '取消').click()
  expect(host.requests('batch').filter((q) => q.action === 'delete')).toHaveLength(0)
  await button(f, '彻底删除').click()
  await button(f.getByRole('dialog', { name: '彻底删除这条记忆？' }), '彻底删除').click()
  await expect(f.locator('dialog')).toHaveCount(0)
  expect(host.requests('batch').at(-1)).toEqual({
    ids: [5000],
    revisions: [1],
    action: 'delete',
    confirm: true,
  })
})

test('batch operations reject different owners, use selected IDs and require explicit scope confirmation', async ({
  host,
}) => {
  host.rows[12].revision = 7
  const f = await host.open()
  await navigate(f, '记忆管理', '.entries')
  const first = f.getByLabel('选择记忆 1', { exact: true })
  const select = f.getByLabel('批量操作')
  await first.check()
  await f.getByLabel('选择记忆 2', { exact: true }).check()
  await pick(select, 'merge')
  await button(f, '执行').click()
  await expect(f.getByText(/所选记录的身份或范围不同/)).toBeVisible()
  await expect(button(f, '合并记忆')).toBeDisabled()
  await button(f, '取消').click()
  await f.getByLabel('选择记忆 2', { exact: true }).uncheck()
  await f.getByLabel('选择记忆 13', { exact: true }).check()
  await button(f, '执行').click()
  await f.getByLabel('合并后的正文').fill('合并后的演示文本')
  expect(await preventsUnload(f)).toBe(true)
  await f.getByLabel('合并后的正文').press('Escape')
  await button(f.getByRole('dialog', { name: '舍弃合并内容？' }), '取消').click()
  await expect(f.getByLabel('合并后的正文')).toHaveValue('合并后的演示文本')
  await button(f, '合并记忆').click()
  const release = host.pauseResponses()
  try {
    await button(f.getByRole('dialog', { name: '确认合并记忆？' }), '合并记忆').click()
    await expect.poll(() => host.requests('batch').length).toBe(1)
    expect(await f.getByLabel('合并后的正文').isDisabled()).toBe(true)
  } finally {
    release()
  }
  await expect(f.locator('dialog')).toHaveCount(0)
  expect(host.requests('batch').at(-1)).toEqual({
    ids: [1, 13],
    revisions: [1, 7],
    action: 'merge',
    text: '合并后的演示文本',
    confirm: true,
  })
  await first.check()
  await pick(select, 'scope')
  await button(f, '执行').click()
  await f.getByLabel('新范围').click()
  await expect(f.getByRole('option', { name: '当前群聊' })).toHaveAttribute('aria-disabled', 'true')
  await f.getByRole('listbox').press('Escape')
  await pick(f.getByLabel('新范围'), 'bot')
  await button(f, '调整范围').click()
  await expect(f.getByText(/将 1 条记忆设为/)).toBeVisible()
  expect(host.requests('batch')).toHaveLength(1)
  await button(f.getByRole('dialog', { name: '确认调整范围？' }), '调整范围').click()
  await expect(f.locator('dialog')).toHaveCount(0)
  expect(host.requests('batch').at(-1)).toEqual({
    ids: [1],
    revisions: [1],
    action: 'scope',
    scope: 'bot',
    confirm: true,
  })
  await f.getByLabel('选择当前页').check()
  await pick(select, 'delete')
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
  host.user.profile_version = 'opened-profile'
  const f = await host.open()
  await navigate(f, '人物', '.profile')
  await f.locator('.profile').first().click()
  await button(f, '共同经历').click()
  await button(f, '编辑档案').click()
  await f.getByLabel('姓名或称呼').fill('小林')
  expect(await preventsUnload(f)).toBe(true)
  await f.getByLabel('别名（每行一个').fill('树木\n树木\n林')
  await f.getByLabel('跨平台绑定标识').fill('same-owner')
  await button(f, '保存档案').click()
  await expect(f.getByText(/请先核实均属于同一人/)).toBeVisible()
  expect(host.requests('profile')).toHaveLength(0)
  const release = host.pauseResponses()
  try {
    await button(f.getByRole('dialog', { name: '保存人物档案？' }), '保存档案').click()
    await expect.poll(() => host.requests('profile').length).toBe(1)
    expect(await f.getByLabel('跨平台绑定标识').isDisabled()).toBe(true)
  } finally {
    release()
  }
  await expect(f.locator('dialog h2').last()).toHaveText('小林')
  expect(host.requests('person')).toHaveLength(1)
  await button(f, '编辑档案').click()
  await expect(f.getByLabel('跨平台绑定标识')).toHaveValue('same-owner')
  await button(f, '取消').click()
  expect(await preventsUnload(f)).toBe(false)
  expect(host.requests('profile')[0]).toMatchObject({
    identity: identityOf(sample(0)),
    name: '小林',
    aliases: ['树木', '林'],
    binding: 'same-owner',
    profile_version: 'opened-profile',
    confirm: true,
  })
  await f.getByText('清理此人物的记忆').click()
  await button(f, '预览清理范围').click()
  const cleanup = button(f, '彻底清理')
  await expect(cleanup).toBeDisabled()
  await expect(f.getByText(/来源标识 12 条、人物档案 1 份/)).toBeVisible()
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
  await pick(f.getByLabel('定位节点'), 'm:memory:1')
  await expect(first).toHaveAttribute('aria-pressed', 'true')
  await expect(f.locator('.edges line.on')).toHaveCount(2)
  await pick(f.getByLabel('查看路径'), 'p:2:澄月')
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
  await pick(f.getByLabel('最多显示节点'), '250')
  await f.getByLabel('用户 ID').fill('mori')
  await button(f, '应用').click()
  await expect(f.locator('.node')).toHaveCount(250)
  await f.getByLabel('定位节点').click()
  const options = f.getByRole('option')
  expect(await options.count()).toBeLessThan(250)
  const search = f.getByLabel('搜索选项')
  await search.fill('演示节点 249')
  await expect(options).toHaveCount(1)
  await options.first().click()
  await expect(f.locator('.node[aria-pressed="true"]')).toHaveAttribute('aria-label', '演示节点 249')
  await expect(f.getByText(/仅显示局部/)).toBeVisible()
  expect(host.requests('graph').at(-1)).toEqual({ user_id: 'mori', limit: 250, snapshot: '' })
  await button(f.locator('.kinds'), '项目').click()
  await expect.poll(() => host.requests('graph').at(-1)?.kind).toBe('project')
})

test('navigation reuses a pending graph and drops unused large transfers', async ({ host }) => {
  const f = await host.open()
  const release = host.pauseResponses()
  try {
    await navigate(f, '图谱', '.graph-box')
    await expect.poll(() => host.requests('graph').length).toBe(1)
    await navigate(f, '设置', '.page-head')
    await navigate(f, '用量', '.page-head')
    await navigate(f, '图谱', '.graph-box')
    expect(host.requests('settings')).toHaveLength(0)
    expect(host.requests('usage')).toHaveLength(0)
  } finally {
    release()
  }
  await expect(f.locator('.node').first()).toBeVisible()
  expect(host.requests('graph')).toHaveLength(1)
  expect(host.requests('settings')).toHaveLength(0)
  expect(host.requests('usage')).toHaveLength(0)
})

test('profile graph traces joint events and both sides of a shared group connection', async ({
  host,
  page,
}) => {
  const alice = 'p:a:demo',
    bob = 'p:b:demo'
  const x = 'g:["demo","a","bot","demo","101"]',
    y = 'g:["demo","a","bot","demo","102"]'
  host.network = {
    nodes: [
      { id: alice, label: '晴', kind: 'person', memory_id: null, detail: '' },
      { id: bob, label: '雨', kind: 'person', memory_id: null, detail: '' },
      { id: x, label: '一群', kind: 'group', memory_id: null, detail: '' },
      { id: y, label: '二群', kind: 'group', memory_id: null, detail: '' },
      { id: 'm:memory:1', label: '活动', kind: 'event', memory_id: 1, detail: '晴与雨讨论相机' },
      { id: 'm:memory:2', label: '分享', kind: 'event', memory_id: 2, detail: '雨分享摄影经验' },
    ],
    edges: [
      { source: alice, target: bob, kind: 'coevent', label: '共同事件', memory_ids: [1], count: 1 },
      { source: bob, target: x, kind: 'appearance', label: '群内记录', memory_ids: [1], count: 1 },
      { source: bob, target: y, kind: 'appearance', label: '群内记录', memory_ids: [2], count: 1 },
      {
        source: x,
        target: y,
        kind: 'shared',
        label: '共同参与者',
        memory_ids: [1, 2],
        via: [bob],
        count: 1,
      },
      { source: alice, target: 'm:memory:1', kind: 'participant', label: '参与' },
      { source: bob, target: 'm:memory:2', kind: 'participant', label: '参与' },
    ],
    truncated: false,
  }
  const f = await host.open()
  await navigate(f, '人物', '.profile')
  await f.locator('.profile').first().click()
  await button(f, '查看关系图谱').click()
  await expect(f.locator('.node')).toHaveCount(6)
  expect(host.requests('graph').at(-1)).toMatchObject({ focus: alice, persona_id: host.user.persona_id })
  await button(f, '查看关联依据 · 雨').click()
  await f.locator('.sources').getByText('晴与雨讨论相机').click()
  await expect(f.locator('.body-text')).toHaveText(sample(0).text)
  await button(f, '关闭').click()
  await button(f, '只看人物与群聊').click()
  await expect(f.locator('.node')).toHaveCount(4)
  await pick(f.getByLabel('定位节点'), x)
  await button(f, '查看关联依据 · 二群').click()
  await expect(f.locator('.sources')).toContainText('一群 · 晴与雨讨论相机')
  await expect(f.locator('.sources')).toContainText('二群 · 雨分享摄影经验')
  await expect(f.locator('.edges line.shared.on')).toHaveCount(1)
  await expect(f.locator('.edges line.appearance.on')).toHaveCount(2)
  await button(f, '放大').click()
  const before = await f.locator('.map-controls span').innerText()
  await button(f, '刷新页面数据').click()
  await expect.poll(() => host.requests('graph').at(-1)).toMatchObject({ snapshot: 'a'.repeat(64) })
  await expect(f.locator('.canvas')).toHaveAttribute('aria-busy', 'false')
  await expect(f.locator('.map-controls span')).toHaveText(before)
  await expect(f.locator('.edges line.shared.on')).toHaveCount(1)
  await expect(f.locator('.sources')).toContainText('二群 · 雨分享摄影经验')
  await button(f, '展开关联').click()
  await expect.poll(() => host.requests('graph').at(-1)?.focus).toBe(x)
  await page.setViewportSize({ width: 390, height: 844 })
  await button(f, '范围与数量').click()
  await f.getByLabel('群聊 ID').fill('101')
  await button(f, '应用').click()
  await expect.poll(() => host.requests('graph').at(-1)?.group_id).toBe('101')
  await expect(f.locator('.node')).toHaveCount(4)
  expect(await f.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
})

test('recent lab identities switch both the chat form and the submitted scope', async ({ host }) => {
  host.settings.values.max_tokens = 4096
  const dm = sample(0)
  const room = {
    ...dm,
    group_id: 'book-club',
    conversation_id: 'group-window',
    source_session_id: 'webchat-01:GroupMessage:book-club',
  }
  host.rows = [room, dm]
  const f = await host.open()
  await navigate(f, '召回实验室', '.controls')
  await expect(f.getByLabel('Token 预算')).toHaveValue('4096')
  await f.getByLabel('模拟消息').fill('上次聊过什么？')
  const recent = f.getByLabel('从近期会话选择')
  const group = f.getByLabel('群聊 ID')
  await expect(group).toHaveValue(room.group_id)
  for (const [index, expected] of [
    ['1', dm],
    ['0', room],
  ] as const) {
    await pick(recent, index)
    await expect(f.locator('.summary')).toHaveCount(0)
    await expect(button(f, expected.group_id ? '群聊' : '私聊')).toHaveAttribute('aria-pressed', 'true')
    if (expected.group_id) {
      await expect(group).toHaveValue(room.group_id)
      await expect(group).toHaveAttribute('required', '')
    } else await expect(group).toHaveCount(0)
    await button(f, '运行实验').click()
    await expect(f.locator('.summary')).toBeVisible()
    await expect.poll(() => host.requests('lab').at(-1)?.identity).toEqual(identityOf(expected))
  }
  await button(f, '私聊').click()
  await expect(group).toHaveCount(0)
  await expect(f.getByLabel('来源会话')).toHaveValue('')
  await expect(f.getByLabel('对话 ID')).toHaveValue('')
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
    budget: 2048,
    text: '我喜欢喝什么？',
    identity: identityOf(sample(0)),
  })
  await button(f, '使用聊天策略').click()
  await expect(f.getByLabel('检索策略')).toHaveAttribute('data-value', 'hybrid')
  expect(host.requests('lab')).toHaveLength(1)
  await pick(f.getByLabel('检索策略'), 'keyword')
  await f.getByLabel('对比策略').check()
  await pick(f.getByLabel('对照策略'), 'hybrid')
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
  await expect(f.getByText('本次没有注入任何记忆')).toBeVisible()
  expect(host.requests('lab').at(-1)?.identity).toMatchObject({
    group_id: 'other-room',
    conversation_id: '',
    source_session_id: '',
  })
  await f.getByLabel('模拟消息').fill('我在未确定群里说了什么')
  await button(f, '运行实验').click()
  await expect(f.getByText(/无法唯一确定来源群/)).toBeVisible()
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

test('deletion preview opens the due subset without changing the memory state', async ({ host }) => {
  const f = await host.open()
  await button(f, '查看未来 30 天即将删除的记忆').click()
  await expect.poll(() => host.requests('memories').at(-1)?.state).toBe('deleting')
  await expect(f.locator('.entry')).toHaveCount(host.rows.filter((row) => row.kind === 'working').length)
  await expect(f.locator('.entry').first()).toContainText('活跃')
  expect(host.requests('batch')).toHaveLength(0)
})

test('lifecycle simulation is read-only, usage separates estimates and sends local date boundaries', async ({
  page,
  host,
}) => {
  const f = await host.open()
  await navigate(f, '生命周期', '.forecast')
  await button(f, '365 天').click()
  await expect(f.getByText('未来 365 天')).toBeVisible()
  await expect(f.locator('.forecast .deleting')).toContainText('预计删除')
  await expect(f.locator('.stage-item.deleting')).toContainText('365 天')
  const multiplier = f.getByLabel('模拟半衰期倍数')
  await multiplier.press('ArrowRight')
  await expect(multiplier).toHaveValue('2.25')
  await expect(f.locator('.forecast .counts')).toHaveAttribute('aria-busy', 'false')
  expect(host.requests('lifecycle')).toEqual([
    { days: 30, snapshot: '' },
    { days: 365, snapshot: '' },
  ])
  expect(host.requests('configure')).toHaveLength(0)
  await button(f, '调整半衰期').click()
  await expect(f.locator('[data-setting=half_episode]').getByRole('spinbutton')).toBeFocused()
  await navigate(f, '用量', '.model-panel')
  await expect(f.locator('.provider-cache .cache')).toHaveText('38%')
  await expect(f.locator('.provider-cache .source')).toHaveCount(2)
  await expect(f.locator('.provider-cache')).toContainText('记忆提取')
  await expect(f.locator('.provider-cache')).not.toContainText('宿主聊天')
  await f.getByLabel('任务类型').click()
  await expect(f.getByRole('option', { name: '对话', exact: true })).toHaveCount(0)
  await page.keyboard.press('Escape')
  await expect(f.locator('.lower .cache')).toHaveText('72.4%')
  await f.getByLabel('从', { exact: true }).fill('2026-12-01')
  await f.getByLabel('至', { exact: true }).fill('2026-12-18')
  await pick(f.getByLabel('人格', { exact: true }), '云朵')
  await pick(f.getByLabel('模型', { exact: true }), 'bge-text')
  await pick(f.getByLabel('任务类型'), 'embedding')
  const range = f.locator('.usage-filter [role=status]')
  await expect(range).toContainText('筛选条件尚未应用')
  await expect(range).toContainText('全部角色')
  await button(f, '筛选').click()
  await expect(range).toContainText('云朵 · bge-text')
  await button(f, '估算').click()
  await expect(f.getByText('估算输入')).toBeVisible()
  expect(host.requests('usage').at(-1)).toEqual({
    snapshot: '',
    persona_id: '云朵',
    model: 'bge-text',
    task: 'embedding',
    start: Date.parse('2026-12-01T00:00:00+08:00') / 1000,
    end: Date.parse('2026-12-19T00:00:00+08:00') / 1000,
  })
  await button(f, '调整模型预算').click()
  await expect(f.locator('[data-setting=daily_calls]').getByRole('spinbutton')).toBeFocused()
})

test('configuration guide keeps earlier edits on undo and only commits once after review', async ({
  host,
}) => {
  host.settings.values.trusted_plugins = ['astrbot_plugin_fixture']
  const original = structuredClone(host.settings.values)
  const f = await host.open()
  await navigate(f, '设置', '.config')
  await button(f, '记忆采集').click()
  const field = (key: string) => f.locator('[data-setting=' + key + ']')
  await field('full_capture').getByRole('switch').uncheck()
  await button(f, '配置向导').click()
  await f.locator('.choices button').filter({ hasText: '轻量' }).click()
  await button(f, '下一步').click()
  await expect(field('full_capture').getByRole('switch')).toBeChecked()
  await button(f, '撤销向导内的调整').click()
  await expect(field('full_capture').getByRole('switch')).not.toBeChecked()
  await field('capture_whitelist_enabled').getByRole('switch').check()
  await expect(f.locator('.guide .note')).toContainText('名单还是空的')
  await pick(field('capture_sessions').getByRole('combobox'), 'qq:GroupMessage:1000')
  await button(field('capture_sessions'), '加入').click()
  await button(f, '下一步').click()
  await button(f, '跳过选配').click()
  await expect(f.locator('.guide .summary')).toContainText('仅限 1 个会话')
  await f.locator('.guide .summary button').filter({ hasText: '联动与用量' }).click()
  await button(f, '加入云栖').click()
  await button(f, '查看确认').click()
  await button(f, '检查并保存').click()
  await expect(f.locator('dialog')).toContainText('astrbot_plugin_yunqi')
  expect(host.requests('configure')).toHaveLength(0)
  await button(f, '确认保存').click()
  await expect(f.locator('.config')).toBeVisible()
  expect(host.requests('configure')).toHaveLength(1)
  expect(host.settings.values).toEqual({
    ...original,
    full_capture: false,
    capture_whitelist_enabled: true,
    capture_sessions: ['qq:GroupMessage:1000'],
    trusted_plugins: ['astrbot_plugin_fixture', 'astrbot_plugin_yunqi'],
  })
  await button(f, '配置向导').click()
  await expect(button(f, '撤销向导内的调整')).toHaveCount(0)
})

test('returning during a delayed page load cannot revive discarded settings', async ({ host, page }) => {
  const f = await host.open()
  await navigate(f, '设置', '.config')
  const mode = (name: string) => f.locator('.choices button').filter({ hasText: name })
  await mode('增强').click()
  let release!: () => void
  const pending = new Promise<void>((resolve) => (release = resolve))
  await page.route('**/assets/*.js', async (route) => {
    await pending
    await route.fallback()
  })
  try {
    await button(f, '人物').click()
    await button(f, '放弃修改').click()
    await expect(f.locator('main [inert] .config')).toBeVisible()
    await button(f, '设置').click()
    await expect(mode('均衡')).toHaveAttribute('aria-pressed', 'true')
    await expect(button(f, '检查并保存')).toBeDisabled()
  } finally {
    release()
  }
  await navigate(f, '人物', '.profiles')
  expect(host.requests('configure')).toHaveLength(0)
})

test('strategy presets only edit the draft and retain provider, access and tool decisions', async ({
  host,
}) => {
  host.settings.values.model_timeout = 132
  host.settings.values.activity_log = '关闭'
  host.settings.values.capture_sessions = ['qq:GroupMessage:1000']
  host.settings.values.evidence_days = 12
  const f = await host.open()
  const original = structuredClone(host.settings.values)
  await navigate(f, '设置', '.config')
  const choose = (s: string) => f.locator('.choices button').filter({ hasText: s })
  const review = button(f, '检查并保存')
  await expect(choose('均衡')).toHaveAttribute('aria-pressed', 'true')
  await expect(review).toBeDisabled()
  await expect(choose('轻量')).toContainText('本地 + 语义')
  await choose('轻量').click()
  await expect(choose('轻量')).toHaveAttribute('aria-pressed', 'true')
  await review.click()
  await expect(f.locator('dialog')).toContainText('1024')
  await expect(f.locator('dialog .diff').filter({ hasText: '检索策略' })).toHaveCount(0)
  await expect(f.locator('dialog .diff').filter({ hasText: '每个窗口最多消息数' })).toContainText('100')
  await expect(f.locator('dialog .diff').filter({ hasText: '每个窗口最多写入记忆数' })).toContainText('6')
  await button(f, '返回编辑').click()
  await choose('均衡').click()
  await expect(review).toBeDisabled()
  await choose('增强').click()
  await expect(choose('增强')).toHaveAttribute('aria-pressed', 'true')
  await button(f, '概览').click()
  await expect(f.getByText('放弃未保存的设置？')).toBeVisible()
  await button(f, '取消').click()
  await review.click()
  await expect(f.locator('dialog')).toContainText('模型和检索参数将影响请求量与索引更新')
  await expect(f.locator('dialog')).toContainText('4096')
  await expect(f.locator('dialog .diff').filter({ hasText: '即时 LLM' })).toHaveCount(0)
  await expect(f.locator('dialog')).toContainText('候选文本去向')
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
    batch_messages: 30,
    extract_limit: 10,
    idle_seconds: 1800,
    capture_sessions: ['qq:GroupMessage:1000'],
    evidence_days: 12,
    instant_llm: false,
    activity_log: '关闭',
    deny_users: ['private-demo'],
  })
  await expect(review).toBeDisabled()
})

test('window processing, prompt preview, per-field reset and undo stay in the draft', async ({
  host,
  page,
}) => {
  const f = await host.open()
  await navigate(f, '设置', '.config')
  const setting = (name: string) => f.locator('[data-setting=' + name + ']')
  const save = async () => {
    await button(f, '检查并保存').click()
    await button(f, '确认保存').click()
    await expect(f.locator('dialog')).toHaveCount(0)
  }
  const previous = structuredClone(host.settings.values)
  const model = setting('embedding_provider')
  const reset = (name: string) => setting(name).getByRole('button', { name: /重置为默认值/ })
  await reset('embedding_provider').click()
  await expect(reset('embedding_provider')).toHaveCount(0)
  await expect(model.getByRole('combobox')).toHaveAttribute('data-value', '')
  await model.getByRole('button', { name: /撤销/ }).click()
  await expect(model.getByRole('combobox')).toHaveAttribute('data-value', 'bge-text')
  await button(f, '记忆采集').click()
  const policy = setting('use_llm').getByRole('switch')
  const instant = setting('instant_llm').getByRole('switch')
  await expect(policy).toBeChecked()
  await expect(instant).not.toBeChecked()
  await expect(f.locator('.policy')).toContainText('窗口 LLM')
  await policy.uncheck()
  await expect(f.locator('.policy')).not.toContainText('窗口 LLM')
  await expect(f.locator('.config')).toContainText('自动模型处理已暂停')
  await reset('use_llm').click()
  await instant.check()
  await button(f, '检查并保存').click()
  const diff = f.locator('dialog .diff')
  await expect(diff).toHaveCount(1)
  await expect(diff).toContainText('即时 LLM')
  await expect(diff).toContainText('关闭')
  await expect(diff).toContainText('开启')
  await button(f, '返回编辑').click()
  await expect(f.locator('.config')).toContainText('即时 LLM 逐条整理消息')
  await button(f, '记忆提示词').click()
  const input = setting('prompt_extract').locator('textarea')
  const custom = '优先保留我的阅读经历\n不要记录临时调试动作 {keep} <script>不会执行</script>'
  const releasePreview = host.pauseResponses('preview_prompt')
  try {
    await input.fill('旧草稿')
    await button(f, '预览批量提取提示词').click()
    await expect.poll(() => host.requests('preview_prompt').length).toBe(1)
    await input.fill(custom)
  } finally {
    releasePreview()
  }
  await button(f, '预览批量提取提示词').click()
  await expect(f.locator('dialog pre')).toHaveText(custom + '\n示例材料')
  await expect(f.locator('dialog script')).toHaveCount(0)
  await button(f, '返回编辑').click()
  expect(host.requests('configure')).toHaveLength(0)
  expect(host.settings.values).toEqual(previous)
  await save()
  expect(host.settings.values).toMatchObject({
    prompt_extract: custom,
    use_llm: true,
    instant_llm: true,
  })
  await button(f, '记忆采集').click()
  await expect(instant).toBeChecked()
  await reset('instant_llm').click()
  await expect(instant).not.toBeChecked()
  await button(f, '记忆提示词').click()
  await reset('prompt_extract').click()
  await expect(input).toHaveValue(String(previous.prompt_extract))
  await button(f, '撤销批量提取的修改').click()
  await expect(input).toHaveValue(custom)
  await input.fill('字'.repeat(2401))
  await expect(input).toHaveAttribute('aria-invalid', 'true')
  await expect(button(f, '预览批量提取提示词')).toBeDisabled()
  await reset('prompt_extract').click()
  await save()
  expect(host.settings.values).toEqual(previous)
  await page.setViewportSize({ width: 390, height: 844 })
  await expect(input).toBeVisible()
  expect(await f.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBeTruthy()
})

test('capture scope and instant writes can be tuned independently with exact session targets', async ({
  host,
}) => {
  const f = await host.open()
  await navigate(f, '设置', '.config')
  await button(f, '记忆采集').click()
  const setting = (name: string) => f.locator('[data-setting=' + name + ']')
  const whitelist = setting('capture_sessions')
  const save = button(f, '检查并保存')
  await expect(f.getByText(/全量记忆开启时，未唤醒的群消息/)).toBeVisible()
  await expect(f.locator('.policy')).toContainText('bge-text')
  await expect(f.locator('.policy')).toContainText('demo-chat')
  await setting('capture_whitelist_enabled').getByRole('switch').check()
  await expect(f.getByText(/采集白名单已开启且为空/)).toBeVisible()
  await whitelist.getByRole('button', { name: '批量编辑' }).click()
  await whitelist.locator('textarea').fill('小森')
  await save.click()
  await expect(whitelist.locator('textarea')).toHaveAttribute('aria-invalid', 'true')
  await whitelist.locator('textarea').clear()
  for (const session of ['qq:GroupMessage:1000', 'qq:FriendMessage:2000', 'qq:GroupMessage:1000']) {
    await pick(whitelist.getByRole('combobox'), session)
    await whitelist.getByRole('button', { name: '加入' }).click()
  }
  await expect(f.getByText(/采集白名单已开启且为空/)).toHaveCount(0)
  await setting('full_capture').getByRole('switch').uncheck()
  await setting('instant_llm').getByRole('switch').check()
  await save.click()
  await expect(f.locator('dialog')).toContainText('qq:FriendMessage:2000')
  await button(f, '确认保存').click()
  await expect(f.locator('dialog')).toHaveCount(0)
  await expect(save).toBeDisabled()
  expect(host.settings.values).toMatchObject({
    auto_capture: true,
    full_capture: false,
    instant_llm: true,
    capture_whitelist_enabled: true,
    capture_sessions: ['qq:GroupMessage:1000', 'qq:FriendMessage:2000'],
    deny_users: ['private-demo'],
  })
})

test('plugin calls default to all active plugins and can be restricted by registered name', async ({
  host,
}) => {
  const f = await host.open()
  await navigate(f, '设置', '.config')
  await f.getByLabel('查找设置').fill('trusted_plugins')
  const field = f.locator('[data-setting=trusted_plugins]')
  await field.getByRole('button', { name: '批量编辑' }).click()
  await expect(field.locator('textarea')).toHaveValue('')
  await expect(field).toContainText('留空允许全部已启用插件')
  await pick(f.getByLabel('选择受信任插件'), 'astrbot_plugin_fixture')
  await field.getByRole('button', { name: '加入' }).click()
  await expect(field.locator('textarea')).toHaveValue('astrbot_plugin_fixture')
  await button(f, '检查并保存').click()
  await expect(f.locator('dialog')).toContainText('仅允许白名单中的 1 个插件')
  await expect(f.locator('dialog')).toContainText('同步角色生活事实')
  await button(f, '确认保存').click()
  await expect.poll(() => host.settings.values.trusted_plugins).toEqual(['astrbot_plugin_fixture'])
  await field.locator('textarea').fill('')
  await button(f, '检查并保存').click()
  await expect(f.locator('dialog')).toContainText('允许所有已启用插件调用联动接口')
})

test('retrieval mode applies immediately while ordinary records keep a neutral scope', async ({ host }) => {
  const f = await host.open()
  await navigate(f, '设置', '.config')
  await f.getByLabel('查找设置').fill('默认检索范围')
  const field = f.locator('[data-setting=default_scope] .choice')
  await expect(field).toContainText('人格')
  await pick(field, 'session')
  await expect(field).toContainText('会话')
  await pick(field, 'user')
  await button(f, '检查并保存').click()
  const dialog = f.locator('dialog')
  await expect(dialog).toContainText('新旧记忆立即按新检索范围查询')
  await expect(dialog).not.toContainText('访问范围或工具权限将变化')
  await expect(dialog.locator('.diff small')).toHaveText('人格')
  await expect(dialog.locator('.diff span')).toHaveText('用户')
  await button(f, '确认保存').click()
  await expect(dialog).toHaveCount(0)
  expect(host.settings.values.default_scope).toBe('user')
  await navigate(f, '概览', '.trends')
  await button(f, '新建记忆').click()
  await expect(f.getByLabel('记忆范围')).toHaveAttribute('data-value', 'default')
  await button(f, '关闭').click()
  await navigate(f, '记忆管理', '.entries')
  await f.locator('button.columns').first().click()
  await button(f, '编辑').click()
  await expect(f.getByLabel('记忆范围')).toHaveAttribute('data-value', 'default')
})

test('scope settings consolidate recall and role integration', async ({ host }) => {
  const f = await host.open()
  await navigate(f, '设置', '.config')
  await button(f, '记忆范围与联动').click()
  await expect(f.locator('[data-setting=same_user_sessions]')).toHaveCount(0)
  await expect(f.locator('[data-setting=commands_enabled]')).toBeVisible()
  await expect(f.locator('[data-setting=shared_recall_restricted]')).toHaveCount(0)
  await expect(f.locator('[data-setting=role_life_enabled]')).toHaveCount(0)
  await expect(f.locator('[data-setting=default_scope]')).toContainText('人格')
  await expect(f.locator('[data-setting=trusted_plugins]')).toBeVisible()
  await f.locator('[data-setting=plugin_api_enabled]').getByRole('switch').uncheck()
  await expect(f.locator('[data-setting=trusted_plugins]')).toHaveCount(0)
  await f.locator('[data-setting=plugin_api_enabled]').getByRole('switch').check()
  await expect(f.locator('[data-setting=trusted_plugins]')).toBeVisible()
})

test('activity logging can be changed without a model or access warning', async ({ host }) => {
  const f = await host.open()
  await navigate(f, '设置', '.config')
  await f.getByLabel('查找设置').fill('记忆日志')
  const level = f.locator('[data-setting=activity_log] .choice')
  await expect(level).toHaveAttribute('data-value', '标准')
  await pick(level, '详细')
  await button(f, '检查并保存').click()
  await expect(f.locator('dialog')).toContainText('记忆日志详细程度')
  await expect(f.locator('dialog')).not.toContainText('模型调用费用')
  await button(f, '确认保存').click()
  await expect(f.locator('dialog')).toHaveCount(0)
  expect(host.settings.values.activity_log).toBe('详细')
})

test('an incomplete settings import cannot reactivate disabled chat commands', async ({ host }) => {
  const f = await host.open()
  await navigate(f, '设置', '.config')
  await f.getByLabel('查找设置').fill('管理员聊天命令')
  const toggle = f.locator('[data-setting=commands_enabled] input')
  await expect(toggle).toBeChecked()
  await toggle.uncheck()
  await button(f, '检查并保存').click()
  await expect(f.locator('dialog')).toContainText('所有云笺聊天命令将静默关闭')
  await button(f, '确认保存').click()
  await expect(f.locator('dialog')).toHaveCount(0)
  expect(host.settings.values.commands_enabled).toBe(false)
  const older = { ...host.settings.values }
  delete older.commands_enabled
  await f.locator('input[type=file]').setInputFiles(upload(JSON.stringify(older)))
  await expect(f.getByRole('alert')).toContainText('缺少必要字段')
  await expect(toggle).not.toBeChecked()
  await expect(button(f, '检查并保存')).toBeDisabled()
})

test('configuration validation, file preview and replacing the draft with defaults', async ({
  host,
  page,
}) => {
  const f = await host.open()
  await navigate(f, '设置', '.config')
  const review = button(f, '检查并保存')
  await f.getByLabel('查找设置').fill('max_tokens')
  const maxTokens = f.locator('[data-setting=max_tokens]').getByRole('spinbutton')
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
  await input.setInputFiles(upload(JSON.stringify({ ...raw, deny_users: ['other-demo'] })))
  await expect(f.locator('dialog')).toContainText('other-demo')
  await expect(f.locator('dialog .diff')).toHaveCount(1)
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

test('only one settings navigator is reachable across the responsive breakpoint', async ({
  host,
  page,
}) => {
  await page.setViewportSize({ width: 1366, height: 850 })
  const f = await host.open()
  await navigate(f, '设置', '.config')
  const groups = f.locator('.settings .groups')
  const selector = f.locator('[aria-label="设置分组"]')
  const input = f.getByLabel('查找设置')
  await expect(groups).toBeVisible()
  await expect(selector).toBeHidden({ timeout: 1000 })
  await groups.getByRole('button', { name: '记忆采集' }).click()
  await page.setViewportSize({ width: 780, height: 844 })
  await expect(groups).toBeHidden()
  await expect(selector).toBeVisible()
  await expect(selector).toContainText('记忆采集')
  await pick(selector, 'privacy')
  await expect(f.locator('.config h2').first()).toContainText('记忆范围与联动')
  await input.fill('max_tokens')
  await expect(f.locator('[data-setting=max_tokens]')).toBeVisible()
  await expect(selector).toContainText('搜索结果')
  await selector.click()
  await expect(f.locator('.choice-menu')).toBeVisible()
  await page.setViewportSize({ width: 781, height: 844 })
  await expect(f.locator('.choice-menu')).toHaveCount(0)
  await expect(selector).toBeHidden()
  await expect(groups).toBeVisible()
  await expect(input).toHaveValue('max_tokens')
  await input.clear()
  await expect(groups.getByRole('button', { name: '记忆范围与联动' })).toHaveAttribute(
    'aria-pressed',
    'true',
  )
})

test('one group window shows its speaker count and the members of an event', async ({ host }) => {
  host.participants = ['river', 'stone']
  host.speakers = [{ user_id: 'stone', label: '小禾', said_at: 1773701200 }]
  host.rows = [
    {
      ...sample(0),
      group_id: 'garden',
      user_id: 'river',
      kind: 'summary',
      source: 'summary',
      text: '小禾在群里帮忙看了相册上传失败的日志',
    },
  ]
  const f = await host.open()
  await f.locator('summary').filter({ hasText: '待整理窗口' }).click()
  await expect(f.locator('.pending-window')).toContainText('2 位发言者')
  await navigate(f, '记忆管理', '.entries')
  await f.locator('article.entry').first().getByRole('button').first().click()
  const members = f.locator('dialog .row').filter({ hasText: '事件关联成员' }).last()
  await expect(members).toContainText('river')
  await expect(members).toContainText('stone')
  await expect(members.locator('.stack').filter({ hasText: 'stone' })).toContainText('文中为「小禾」')
  await expect(members.locator('.stack').filter({ hasText: 'river' })).not.toContainText('小禾')
})

test('a reported subject is shown separately from the account that spoke', async ({ host }) => {
  host.rows = [
    {
      ...sample(0),
      platform_id: 'demo',
      user_id: 'author-7',
      subject: 'reported',
      subject_name: '小周',
      kind: 'episode',
      text: '小林提到小周不吃辣',
    },
  ]
  const f = await host.open()
  await navigate(f, '记忆管理', '.entries')
  await f.locator('article.entry').first().getByRole('button').first().click()
  const dialog = f.locator('dialog')
  await expect(dialog.locator('dt').filter({ hasText: '发言者' })).toBeVisible()
  await expect(dialog.locator('dd').filter({ hasText: '未经本人确认' })).toContainText('小周')
  await expect(dialog.locator('dd').filter({ hasText: 'author-7' }).first()).toBeVisible()
})

test('delivered replies stay separate from personal facts and organizing shows actual writes', async ({
  host,
}) => {
  const own = {
    ...sample(0),
    subject: 'assistant',
    source: 'assistant',
    kind: 'episode' as const,
    text: '明天我陪你练最后十六小节',
  }
  host.rows = [own, { ...sample(0), id: 2, text: '我昨天调好了琴弦' }]
  const f = await host.open()
  await f.locator('summary').filter({ hasText: '待整理窗口' }).click()
  await expect(f.locator('.pending-window')).toContainText('1 / 50 条')
  await expect(f.locator('.pending-window')).toContainText('预计整理')
  await expect(f.locator('.pending-windows')).toContainText('每窗最多写入 8 条记忆')
  await navigate(f, '记忆管理', '.entries')
  await expect(f.locator('article.entry').first()).toContainText('自身回复')
  await f.locator('article.entry').first().getByRole('button').first().click()
  await expect(f.locator('dialog')).toContainText('来源与会话')
  await expect(f.locator('dialog')).toContainText(host.rows[0].source_session_id)
  await expect(f.locator('dialog .evidence')).toHaveCount(0)
  await f.page().keyboard.press('Escape')
  await f.getByLabel('选择记忆 1', { exact: true }).check()
  await f.getByLabel('选择记忆 2', { exact: true }).check()
  await pick(f.getByLabel('批量操作'), 'merge')
  await button(f, '执行').click()
  await expect(button(f, '合并记忆')).toBeDisabled()
  await button(f, '取消').click()
  await navigate(f, '设置', '.config')
  await button(f, '维护与备份').click()
  const run = f.locator('.job').filter({ hasText: '会话总结' }).first()
  await expect(f.locator('.pending-window')).toContainText('1 / 50 条')
  await expect(run).toContainText('#5')
  await expect(run).toContainText('整理中')
  await expect(run).toContainText('超出每窗上限 1 项')
  await expect(run).toContainText('整理时段')
  await expect(run).toContainText('已处理 5/7 条')
  await expect(run).toContainText('核验跳过 1 项候选（时间不符 1）')
  await expect(run).toContainText('来源重叠 2 项')
  await expect(run).toContainText('新增 1 · 合并 1 · 其中摘要 1')
  await expect(f.locator('.job-list').first()).toContainText('模型未选中')
  await button(f, '整理待处理会话').click()
  expect(host.requests('maintenance')).toHaveLength(0)
  await button(f.getByRole('dialog'), '整理待处理会话').click()
  await expect
    .poll(() => host.requests('maintenance').at(-1))
    .toMatchObject({ action: 'summarize', confirm: true })
})

test('restore and index rebuild are gated, backup selection is server-provided', async ({ host, page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  const f = await host.open()
  await navigate(f, '设置', '.config')
  await button(f, '维护与备份').click()
  await expect(f.getByText('最近处理')).toBeVisible()
  await expect(f.locator('.activity')).toContainText('即时 LLM 落库')
  await expect(f.getByText('2 / 1,000 条')).toBeVisible()
  await expect(f.getByText(/TimeoutError/).first()).toBeVisible()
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

test('failed tasks can be retried or ignored together', async ({ host }) => {
  const original = host.answer.bind(host)
  host.answer = (request) => {
    const result = original(request)
    if (request.endpoint === 'diagnostics' && result)
      Object.assign(result, {
        jobs: [
          ...jobs,
          {
            id: 99,
            state: 'failed',
            kind: 'extract',
            attempts: 3,
            created_at: 1797530000,
            updated_at: 1797534000,
            error: 'ReviewProvider',
          },
        ],
      })
    return result
  }
  const f = await host.open()
  await navigate(f, '设置', '.config')
  await button(f, '维护与备份').click()
  await button(f, '全部重试').click()
  await button(f.getByRole('dialog'), '全部重试').click()
  await expect
    .poll(() => host.requests('maintenance').at(-1))
    .toEqual({
      action: 'retry_failed',
      confirm: true,
    })
  await button(f, '全部忽略').click()
  await button(f.getByRole('dialog'), '忽略失败任务').click()
  await expect
    .poll(() => host.requests('maintenance').at(-1))
    .toEqual({
      action: 'ignore_failed',
      confirm: true,
    })
})

test('model lab waits beyond three provider budgets and can discard an outstanding comparison', async ({
  host,
  page,
}) => {
  host.controlClock = true
  const f = await host.open()
  await navigate(f, '召回实验室', '.controls')
  await f.getByLabel('模拟消息').fill('演示深度检索')
  await pick(f.getByLabel('检索策略'), 'deep')
  await f.getByLabel('对比策略').check()
  await pick(f.getByLabel('对照策略'), 'hybrid')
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
  await pick(f.getByLabel('检索策略'), 'keyword')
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
  await expect(button(f, '导出')).toBeEnabled()
  await f.getByLabel('搜索记忆').fill('未应用的条件')
  await expect(button(f, '导出')).toBeDisabled()
})

test('role facts have a dedicated filtered and revocable management view', async ({ host, page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  host.roleFacts = [
    {
      receipt: 'fixture-receipt',
      persona_id: 'rain',
      persona_name: '雨',
      caller: 'astrbot_plugin_yunqi',
      source_world: 'workshop',
      source_id: 'a'.repeat(64),
      revision: 1,
      scope: 'persona',
      platform_id: null,
      adapter_id: null,
      bot_id: null,
      kind: 'work',
      visibility: 'public',
      occurred_at: 1790000000,
      start_at: null,
      end_at: 1790000000,
      timezone: 'Asia/Shanghai',
      title: '制作银色书签',
      summary: '我打磨了书签',
      location: '工作室',
      state: 'active',
      updated_at: 1790000000,
      subject: 'assistant',
      owner_kind: 'role',
      source_kind: 'partner_role_life',
    },
  ]
  const answer = host.answer.bind(host)
  host.answer = (request) => {
    const data = answer(request)
    if (request.endpoint === 'role_facts' && data && !request.body.kind)
      Object.assign(data, { next_cursor: 'older' })
    return data
  }
  const f = await host.open()
  await navigate(f, '记忆管理', '.entries')
  await button(f, '角色生活事实').click()
  const dialog = f.getByRole('dialog', { name: '角色生活事实', exact: true })
  await expect(dialog.getByText('制作银色书签')).toBeVisible()
  await expect(button(dialog, '加载更多')).toBeEnabled()
  await pick(dialog.getByLabel('角色事实人格'), 'rain')
  await expect(dialog.getByLabel('角色事实人格')).toHaveAttribute('data-value', 'rain')
  await pick(dialog.getByLabel('角色事实人格'), '小星')
  await expect(button(dialog, '删除')).toBeDisabled()
  host.failure = '角色查询失败'
  await button(dialog, '搜索').click()
  await expect(dialog.getByRole('alert')).toContainText('角色查询失败')
  await expect(dialog.locator('.role-fact')).toHaveCount(0)
  await expect(button(dialog, '加载更多')).toHaveCount(0)
  await expect(button(dialog, '导出')).toBeDisabled()
  host.failure = ''
  await pick(dialog.getByLabel('角色事实人格'), '')
  await pick(dialog.getByLabel('角色事实类型'), 'event')
  await button(dialog, '搜索').click()
  await expect(dialog.getByText('暂无角色生活事实')).toBeVisible()
  expect(host.requests('role_facts').at(-1)).toMatchObject({ persona_id: '', after: '' })
  await pick(dialog.getByLabel('角色事实类型'), 'work')
  await button(dialog, '搜索').click()
  await expect(dialog.getByText('制作银色书签')).toBeVisible()
  await button(dialog, '限制为私聊').click()
  const confirm = f.getByRole('dialog', { name: '限制为私聊', exact: true })
  await expect(confirm).toContainText('雨 · astrbot_plugin_yunqi')
  await expect(confirm).toContainText('来源插件后续更新也会保留此限制')
  await button(confirm, '限制为私聊').click()
  await expect(dialog.getByText('私聊', { exact: true })).toBeVisible()
  expect(host.requests('role_fact_action')[0]).toMatchObject({
    receipt: 'fixture-receipt',
    revision: 1,
    action: 'restrict',
    confirm: true,
  })
  await expect(dialog.locator('select')).toHaveCount(0)
  await button(dialog, '关闭').click()
  await expect(dialog).toHaveCount(0)

  // Editing a later fact must retain its page and not cancel the parent role change.
  host.answer = answer
  host.roleFacts = Array.from({ length: 25 }, (_, i) => ({
    ...host.roleFacts[0],
    receipt: 'fixture-' + i,
    persona_id: '小星',
    persona_name: '小星',
    title: '书签 ' + i,
  }))
  const release = host.pauseResponses('memories')
  try {
    await pick(f.getByLabel('人格', { exact: true }), '小星')
    await expect.poll(() => host.requests('memories').at(-1)?.persona_id).toBe('小星')
    await button(f, '角色生活事实').click()
    await button(dialog, '加载更多').click()
    const last = dialog.locator('.role-fact').last()
    await expect(last).toContainText('书签 24')
    await button(last, '删除').click()
    await button(f.getByRole('dialog', { name: '彻底删除', exact: true }), '彻底删除').click()
    await expect(dialog.locator('.role-fact')).toHaveCount(24)
    await expect(last).toContainText('书签 23')
    await button(dialog, '关闭').click()
  } finally {
    release()
  }
  await expect(f.locator('.entry')).toHaveCount(12)
  await expect(f.locator('.entry').first()).toContainText('小星')
})

test('an exact persona ID beats a selected prefix during keyboard search and manual save', async ({
  host,
  page,
}) => {
  host.rows[0].persona_id = 'cat-plus'
  const answer = host.answer.bind(host)
  host.answer = (request) => {
    const data = answer(request)
    if (request.endpoint === 'overview' && data)
      Object.assign(data, {
        personas: ['cat-plus', 'cat'],
        persona_labels: { 'cat-plus': '云朵', cat: '书签' },
      })
    return data
  }
  const f = await host.open()
  await f.locator('main').focus()
  await page.keyboard.press('Control+k')
  const quick = f.getByRole('dialog', { name: '快速查找' }).locator('input')
  await quick.fill('cat')
  await quick.press('Enter')
  await expect.poll(() => host.requests('memories').at(-1)?.persona_id).toBe('cat')
  await button(f, '新建记忆').click()
  await f.getByLabel('记忆正文').fill('我喜欢银色书签')
  await pick(f.getByLabel('从近期会话选择'), '0')
  await f.locator('#memory-form button[data-value="cat-plus"]').click()
  const search = f.getByRole('searchbox', { name: '搜索选项' })
  await search.fill('cat')
  await search.press('Enter')
  await button(f, '保存记忆').click()
  await expect.poll(() => host.requests('save')[0]?.identity.persona_id).toBe('cat')
})

test('quick navigation targets the selected persona before free-text memory searches', async ({
  host,
  page,
}) => {
  host.rows = Array.from({ length: 18 }, (_, i) => sample(i))
  const f = await host.open()
  await navigate(f, '记忆管理', '.entries')
  await pick(f.getByLabel('人格', { exact: true }), '云朵')
  await expect.poll(() => host.requests('memories').at(-1)?.persona_id).toBe('云朵')
  await expect(f.locator('button.columns')).toHaveCount(6)
  await page.keyboard.press('Control+k')
  const search = f.getByRole('dialog', { name: '快速查找' }).locator('input')
  await search.fill('小星')
  await search.press('Enter')
  await expect.poll(() => host.requests('memories').at(-1)?.persona_id).toBe('小星')
  await expect(f.locator('button.columns').filter({ hasText: '云朵' })).toHaveCount(0)
  await expect(f.locator('button.columns').filter({ hasText: '小星' })).toHaveCount(6)
  await button(f, '重置筛选').click()
  await expect.poll(() => host.requests('memories').at(-1)?.persona_id).toBeUndefined()
  await expect(f.locator('button.columns')).toHaveCount(18)
})

test('quick lookup waits for settings instead of misrouting Enter to a memory search', async ({
  host,
  page,
}) => {
  const f = await host.open()
  await f.locator('main').focus()
  const release = host.pauseResponses()
  try {
    await page.keyboard.press('Control+k')
    const search = f.getByRole('dialog', { name: '快速查找' }).locator('input')
    await search.fill('batch_messages')
    await search.press('Enter')
    await expect(f.getByText(/正在匹配设置/)).toBeVisible()
    expect(host.requests('memories')).toHaveLength(0)
  } finally {
    release()
  }
  await expect(f.locator('[data-setting=batch_messages]')).toBeInViewport()
  expect(host.requests('memories')).toHaveLength(0)
})

test('setting shortcuts preserve pending numeric edits across groups and save distinct tags', async ({
  host,
  page,
}) => {
  const f = await host.open()
  await f.locator('main').focus()
  const jump = async (key: string) => {
    await page.keyboard.press('Control+k')
    const dialog = f.getByRole('dialog', { name: '快速查找' })
    const search = dialog.locator('input')
    await expect(search).toBeFocused()
    await search.fill(key)
    await expect(dialog.getByText(host.settings.schema[key].description, { exact: true })).toBeVisible()
    await search.press('Enter')
    await expect(f.locator('[data-setting=' + key + ']')).toBeVisible()
  }
  await jump('batch_messages')
  const row = f.locator('[data-setting=batch_messages]')
  await row.getByRole('button', { name: /设为 30$/ }).click()
  await row.getByRole('slider').press('ArrowRight')
  await expect(row.getByRole('spinbutton')).toHaveValue('31')
  await row.getByRole('spinbutton').fill('37')
  await jump('trusted_plugins')
  const field = f.locator('[data-setting=trusted_plugins]')
  const name = field.locator('.tag-editor input')
  for (const text of ['astrbot_plugin_fixture', 'astrbot_plugin_yunqi', 'astrbot_plugin_yunqi']) {
    await name.fill(text)
    await name.press('Enter')
  }
  await expect(field.locator('.chip')).toHaveCount(2)
  await field.getByRole('button', { name: '移除 astrbot_plugin_fixture' }).click()
  await jump('batch_messages')
  await expect(row.getByRole('spinbutton')).toHaveValue('37')
  await button(f, '检查并保存').click()
  await expect(f.locator('dialog .diff')).toHaveCount(2)
  await button(f, '确认保存').click()
  await expect.poll(() => host.settings.values.trusted_plugins).toEqual(['astrbot_plugin_yunqi'])
  expect(host.settings.values.batch_messages).toBe(37)
  expect(host.requests('configure')).toHaveLength(1)
})
