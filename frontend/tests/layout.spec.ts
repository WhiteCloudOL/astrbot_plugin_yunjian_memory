import { expect, test, type Frame } from '@playwright/test'
import { resolve } from 'node:path'
import { readFileSync, mkdirSync, writeFileSync } from 'node:fs'
import { Sandbox, navigate, pick } from './host'
import { person, sample } from './examples'

async function inspectAccessibility(frame: Frame, tag: string) {
  const failures = await frame.evaluate(async () => {
    const axe = (window as unknown as { axe: typeof import('axe-core') }).axe
    const report = await axe.run(document, {
      runOnly: { type: 'tag', values: ['wcag2a', 'wcag2aa', 'wcag21aa'] },
    })
    return report.violations.map((v) => [
      v.id,
      v.nodes.map((n) => [n.target, n.failureSummary]).slice(0, 3),
    ])
  })
  expect.soft(failures, tag).toEqual([])
}

const views = [
  ['记忆管理', '.entries'],
  ['人物', '.profiles'],
  ['图谱', '.node'],
  ['召回实验室', '.controls'],
  ['生命周期', '.forecast'],
  ['用量', '.model-panel'],
  ['设置', '.config'],
]
const sizes = [
  [1920, 1080],
  [1440, 900],
  [1280, 720],
  [768, 1024],
  [390, 844],
]
async function verifyLayout(frame: Frame, tag: string) {
  await frame.evaluate(
    () =>
      new Promise<void>((resolve) => requestAnimationFrame(() => requestAnimationFrame(() => resolve()))),
  )
  const problems = await frame.evaluate(() => {
    const doc = document.documentElement
    const result: string[] = []
    if (doc.scrollWidth > doc.clientWidth + 1)
      result.push('document width ' + doc.scrollWidth + ' > ' + doc.clientWidth)
    for (const el of document.querySelectorAll<HTMLElement>(
      'button,select,input,textarea,h1,h2,h3,.panel,.panel-head,.badge,dialog,svg[viewBox]',
    )) {
      const box = el.getBoundingClientRect()
      if (!box.width || !box.height || el.closest('.map-svg g')) continue
      const label =
        el.className + ' ' + (el.getAttribute('aria-label') || el.textContent?.trim().slice(0, 24))
      if (box.left < -1 || box.right > doc.clientWidth + 1)
        result.push('outside ' + label + ' ' + box.left + '..' + box.right)
      if (el.tagName === 'DIALOG' && (box.top < -1 || box.bottom > innerHeight + 1))
        result.push('dialog height ' + label)
      if (el.matches('.panel,button,.badge,.dialog-content') && el.scrollWidth > el.clientWidth + 2)
        result.push('overflow ' + label + ' ' + el.scrollWidth + ' > ' + el.clientWidth)
    }
    return result
  })
  expect.soft(problems, tag).toEqual([])
}

test('profile pagination fills the grid and keeps the current person across resizes', async ({ page }) => {
  await page.setViewportSize({ width: 1792, height: 960 })
  const host = new Sandbox(page)
  host.profiles = Array.from({ length: 90 }, (_, i) => ({
    ...person(i % 12),
    name: '档案 ' + (i + 1),
    user_id: String(10000 + i),
  }))
  const frame = await host.open()
  await navigate(frame, '人物', '.profile')
  const names = frame.locator('.profile .person-name strong')
  const next = frame.getByRole('button', { name: '下一页' })
  const seen: string[] = []
  for (let page = 1; page <= 5; page++) {
    await expect(names.first()).toHaveText('档案 ' + ((page - 1) * 20 + 1))
    await expect(names).toHaveCount(page === 5 ? 10 : 20)
    expect(
      await names.evaluateAll((els) => new Set(els.map((el) => el.getBoundingClientRect().x)).size),
    ).toBe(5)
    seen.push(...(await names.allTextContents()))
    if (page < 5) await next.click()
  }
  expect(seen).toEqual(host.profiles.map((p) => p.name))
  await expect(next).toBeDisabled()
  await page.setViewportSize({ width: 1120, height: 960 })
  await expect(names).toHaveCount(18)
  await expect(names.filter({ hasText: '档案 81' })).toBeVisible()
  await page.setViewportSize({ width: 1792, height: 960 })
  await expect(names.first()).toHaveText('档案 81')
  expect(host.requests('people').map((r) => r.size)).toEqual([20, 20, 20, 20, 20, 18, 20])
  await frame.getByLabel('查找人物').fill('尚未提交')
  const jump = frame.getByLabel('跳转页码')
  await jump.fill('1')
  await jump.press('Enter')
  await expect(names.first()).toHaveText('档案 1')
  expect(host.requests('people').at(-1)).toMatchObject({ page: 1, q: '' })
})

for (const [width, height] of sizes) {
  test('responsive ' + width + ' × ' + height, async ({ page }) => {
    await page.setViewportSize({ width, height })
    const host = new Sandbox(page)
    host.large = true
    host.rows[0].text = '超长的中文记忆'.repeat(240)
    host.rows[1].text = 'VeryLongEnglishWord'.repeat(100)
    const frame = await host.open()
    await expect(frame.locator('.trends')).toBeVisible()
    for (const theme of ['light', 'dark']) {
      await pick(frame.getByLabel('显示主题'), theme)
      await expect(frame.locator('html')).toHaveAttribute('data-mode', theme)
      await verifyLayout(frame, theme + ' home')
      await frame.getByRole('button', { name: '新建记忆' }).click()
      await verifyLayout(frame, theme + ' create')
      await frame.getByRole('button', { name: '取消', exact: true }).click()
      for (const [label, ready] of views) {
        await navigate(frame, label, ready)
        await verifyLayout(frame, theme + ' ' + label)
        if (label === '记忆管理') {
          await frame.locator('button.columns').nth(1).click()
          await expect(frame.locator('.body-text')).toBeVisible()
          await verifyLayout(frame, theme + ' record')
          await frame.getByRole('button', { name: '关闭', exact: true }).click()
          await frame.getByRole('button', { name: '筛选', exact: true }).click()
          await verifyLayout(frame, theme + ' filters')
          await pick(frame.getByLabel('每页条数'), '100')
          await expect(frame.locator('article.entry')).toHaveCount(100)
        }
      }
      await frame.getByRole('button', { name: '维护与备份' }).click()
      await expect(frame.getByRole('button', { name: '立即备份' })).toBeVisible()
      await verifyLayout(frame, theme + ' maintenance')
      await navigate(frame, '概览', '.trends')
    }
    expect(host.errors).toEqual([])
  })
}

test('screenshots with demonstration data @screenshot', async ({ page }, info) => {
  const host = new Sandbox(page)
  host.rows = Array.from({ length: 852 }, (_, i) => sample(i))
  const frame = await host.open()
  await expect(frame.locator('.trends')).toBeVisible()
  const docs = process.env.YUNJIAN_DOCS === '1'
  const folder = docs ? resolve('../docs/images') : info.outputDir
  mkdirSync(folder, { recursive: true })
  const save = async (name: string, png: Buffer) => {
    if (!docs) return writeFileSync(resolve(folder, name + '.png'), png)
    const encoded = await page.evaluate(async (source) => {
      const bytes = Uint8Array.from(atob(source), (ch) => ch.charCodeAt(0))
      const bitmap = await createImageBitmap(new Blob([bytes], { type: 'image/png' }))
      const canvas = document.createElement('canvas')
      canvas.width = bitmap.width
      canvas.height = bitmap.height
      canvas.getContext('2d')!.drawImage(bitmap, 0, 0)
      bitmap.close()
      return canvas.toDataURL('image/webp', 0.92)
    }, png.toString('base64'))
    if (!encoded.startsWith('data:image/webp;base64,')) throw new Error('WebP encoder unavailable')
    writeFileSync(resolve(folder, name + '.webp'), Buffer.from(encoded.split(',')[1]!, 'base64'))
  }
  const capture = async (name: string) => {
    await frame.evaluate(() => window.scrollTo(0, 0))
    await frame.evaluate(() => document.fonts.ready.then(() => undefined))
    await page.waitForTimeout(160)
    await save(name, await page.screenshot({ animations: 'disabled' }))
  }
  await capture('overview')
  await frame.locator('summary').filter({ hasText: '待整理窗口' }).click()
  await expect(frame.locator('.pending-window')).toBeVisible()
  await frame.locator('.pending-windows').scrollIntoViewIfNeeded()
  await save('windows', await frame.locator('.pending-windows').screenshot({ animations: 'disabled' }))
  await frame.locator('summary').filter({ hasText: '待整理窗口' }).click()
  await navigate(frame, '记忆管理', '.entries')
  await capture('memories')
  await frame.locator('button.columns').first().click()
  await expect(frame.locator('.body-text')).toBeVisible()
  await capture('detail')
  await frame.getByRole('button', { name: '关闭', exact: true }).click()
  await navigate(frame, '人物', '.profiles')
  await capture('people')
  await navigate(frame, '图谱', '.node')
  await capture('graph')
  await pick(frame.getByLabel('显示主题'), 'dark')
  await capture('graph-dark')
  await navigate(frame, '生命周期', '.forecast')
  await capture('lifecycle-dark')
  await navigate(frame, '用量', '.model-panel')
  await capture('usage-dark')
  await save('cache', await frame.locator('.provider-cache').screenshot({ animations: 'disabled' }))
  await navigate(frame, '设置', '.config')
  await capture('settings-dark')
  await frame.getByRole('button', { name: '配置向导', exact: true }).click()
  await expect(frame.locator('.guide .choices')).toBeVisible()
  await capture('guide')
  await frame.locator('.guide nav button').filter({ hasText: '确认设置' }).click()
  await expect(frame.locator('.guide .summary')).toBeVisible()
  await capture('guide-review')
  await frame.getByRole('button', { name: '完成', exact: true }).click()
  await expect(frame.locator('.config')).toBeVisible()
  await pick(frame.getByLabel('显示主题'), 'light')
  await frame.getByRole('button', { name: '记忆提示词', exact: true }).click()
  await expect(frame.getByLabel('批量提取', { exact: true })).toBeVisible()
  await frame
    .locator('[data-setting=prompt_extract]')
    .evaluate((row) => row.scrollIntoView({ block: 'center' }))
  await save('prompts', await page.screenshot({ animations: 'disabled' }))
  await frame.getByRole('button', { name: '记忆采集', exact: true }).click()
  await frame.locator('[data-setting=instant_llm]').scrollIntoViewIfNeeded()
  await capture('capture')
  await frame.getByRole('button', { name: '记忆范围与联动', exact: true }).click()
  const privateScope = frame.locator('[data-setting=default_scope] .choice')
  await privateScope.click()
  await expect(frame.getByRole('option', { name: '人格', exact: true })).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(frame.getByRole('listbox')).toHaveCount(0)
  await frame
    .locator('[data-setting=default_scope]')
    .evaluate((row) => row.scrollIntoView({ block: 'center' }))
  await save('scope', await page.screenshot({ animations: 'disabled' }))
  await frame.getByRole('button', { name: '维护与备份', exact: true }).click()
  await expect(frame.getByText('按用户、人格或会话清理', { exact: true })).toHaveCount(0)
  await navigate(frame, '记忆管理', '.entries')
  await frame.getByRole('button', { name: '清理记忆', exact: true }).click()
  const form = frame.getByRole('dialog', { name: '清理记忆', exact: true }).locator('form')
  await form.scrollIntoViewIfNeeded()
  await form.getByRole('combobox', { name: '用户 ID', exact: true }).click()
  await expect(frame.getByRole('listbox')).toHaveAttribute('aria-busy', 'false')
  await frame.getByRole('searchbox', { name: '搜索选项' }).fill('ayu')
  await expect(frame.getByRole('option').filter({ hasText: 'ayun' })).toBeVisible()
  await expect(frame.getByRole('listbox')).toHaveAttribute('aria-busy', 'false')
  await save('cleanup', await page.screenshot({ animations: 'disabled' }))
  await page.keyboard.press('Escape')
  await page.keyboard.press('Escape')
  await frame.getByRole('button', { name: '人格绑定', exact: true }).click()
  const bindings = frame.getByRole('dialog', { name: '人格绑定', exact: true })
  await pick(bindings.getByRole('combobox', { name: '记忆来源', exact: true }), '云朵')
  await pick(bindings.getByRole('combobox', { name: '目标人格', exact: true }), '澄月')
  await expect(bindings.getByLabel('确认单独保留目标原有数据')).toBeVisible()
  await capture('personas')
  await page.keyboard.press('Escape')
  await navigate(frame, '召回实验室', '.controls')
  await frame.getByLabel('模拟消息').fill('我最近喜欢喝什么？')
  await frame.getByRole('button', { name: '运行实验' }).click()
  await expect(frame.locator('.summary')).toBeVisible()
  await capture('lab')
  await page.setViewportSize({ width: 390, height: 844 })
  await navigate(frame, '概览', '.trends')
  await capture('mobile')
  host.rows = []
  await page.setViewportSize({ width: 1440, height: 900 })
  const refresh = frame.getByRole('button', { name: '刷新页面数据' })
  await refresh.click()
  await expect(frame.locator('.start-copy')).toContainText('/云笺 记住')
  await capture('welcome')
  host.settings.values.commands_enabled = false
  await refresh.click()
  await expect(frame.locator('.start-copy')).toContainText('聊天命令已关闭')
  await frame.locator('.start-links').getByRole('button', { name: '配置向导' }).click()
  await expect(frame.locator('.guide .choices')).toBeVisible()
  expect(host.errors).toEqual([])
})

test('accessible controls and light/dark text contrast', async ({ page }) => {
  test.setTimeout(100000)
  const host = new Sandbox(page)
  const frame = await host.open()
  await expect(frame.locator('.trends')).toBeVisible()
  await frame.addScriptTag({ content: readFileSync('./node_modules/axe-core/axe.min.js', 'utf8') })
  for (const theme of ['light', 'dark']) {
    await pick(frame.getByLabel('显示主题'), theme)
    for (const [label, ready] of [['概览', '.trends'], ...views]) {
      if (label !== '概览' || theme === 'dark') await navigate(frame, label, ready)
      await inspectAccessibility(frame, theme + ' ' + label)
    }
  }
  expect(host.errors).toEqual([])
})

test('narrow dialogs and advanced settings keep controls reachable and labels accessible', async ({
  page,
}) => {
  test.setTimeout(90000)
  await page.setViewportSize({ width: 390, height: 720 })
  const host = new Sandbox(page)
  host.rows[0].user_id = '户'.repeat(255)
  host.rows[0].persona_id = 'P'.repeat(255)
  host.rows[0].source_session_id = 'session'.repeat(35)
  host.user.name = '名字'.repeat(40)
  host.user.aliases = ['VeryLongNickname'.repeat(5)]
  const f = await host.open()
  await expect(f.locator('.trends')).toBeVisible()
  await f.addScriptTag({ content: readFileSync('./node_modules/axe-core/axe.min.js', 'utf8') })
  await pick(f.getByLabel('显示主题'), 'dark')
  await f.getByRole('button', { name: '新建记忆' }).click()
  await pick(f.getByLabel('记忆类型'), 'plan')
  await pick(f.getByLabel('记忆范围'), 'group')
  await f.getByRole('button', { name: '添加实体' }).click()
  await verifyLayout(f, 'mobile plan and entity editor')
  await inspectAccessibility(f, 'mobile plan and entity editor')
  await f.getByRole('button', { name: '取消', exact: true }).click()
  await verifyLayout(f, 'nested dirty editor confirmation')
  await f.getByRole('button', { name: '舍弃' }).click()
  await navigate(f, '人物', '.profiles')
  await f.locator('.profile').first().click()
  await f.getByRole('button', { name: '编辑档案' }).click()
  await verifyLayout(f, 'long user handles and profile')
  await inspectAccessibility(f, 'profile dialog')
  await f.getByRole('button', { name: '取消', exact: true }).click()
  await f.getByRole('button', { name: '关闭', exact: true }).click()
  await navigate(f, '设置', '.choices')
  await pick(f.getByLabel('设置分组'), 'privacy')
  await f.locator('.config summary').click()
  await verifyLayout(f, 'advanced settings')
  await inspectAccessibility(f, 'advanced settings')
  const rules = f.locator('[data-setting=custom_rules]')
  await pick(rules.getByLabel('选择共享来源'), '0')
  await pick(rules.getByLabel('选择授权对象'), '1')
  await rules.getByRole('button', { name: '加入' }).click()
  await verifyLayout(f, 'pending changes')
  await f.getByRole('button', { name: '检查并保存' }).click()
  await verifyLayout(f, 'rule changes')
  await inspectAccessibility(f, 'rule changes')
  await expect(f.locator('dialog .diff')).toContainText('P'.repeat(255))
  expect(host.requests('configure')).toHaveLength(0)
  expect(host.errors).toEqual([])
})
