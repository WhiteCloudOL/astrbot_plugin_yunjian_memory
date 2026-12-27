import type { Field, Settings, Value, Values } from './types'

const aliases: Record<string, string> = {
  default_scope: '按角色记忆 人格 作用范围 共享',
  trusted_plugins: '云栖 受信任插件 联动插件 白名单',
  capture_sessions: '采集范围 群聊白名单 私聊白名单',
  extract_provider: '整理模型 摘要模型 LLM',
  embedding_provider: '嵌入模型 embedding 语义搜索',
  rerank_provider: '排序模型 重排 rerank',
  batch_messages: '窗口消息量 每窗条数',
  max_tokens: '上下文预算 注入上限 token',
  capture_replies: '机器人 发言 自身回复',
}
export function matchesSetting(data: Settings, group: string, key: string, term: string) {
  if (!term) return true
  const field = data.schema[key]
  const haystack = [
    group,
    field.description,
    field.hint || '',
    key,
    aliases[key] || '',
    ...(field.labels ?? []),
  ]
    .join(' ')
    .toLowerCase()
  return term
    .toLowerCase()
    .split(/\s+/)
    .every((word) => haystack.includes(word))
}

export function normalized(field: Field, v: Value): Value {
  if (field.type === 'text' && typeof v === 'string')
    return v.replace(/\r\n?/g, '\n').trim() || field.default
  if (field.type === 'list' && Array.isArray(v)) return [...new Set(v.map((s) => s.trim()).filter(Boolean))]
  return v
}

function sharedEntries(key: string, rows: string[]) {
  if (key !== 'custom_rules') return true
  const valid = (v: unknown, n: number) =>
    Array.isArray(v) &&
    v.length === n &&
    v.every(
      (s: unknown, i) =>
        typeof s === 'string' && (i === 5 || s.trim().length > 0) && s.trim() === s && [...s].length <= 256,
    )
  try {
    return rows.every((line) => {
      const x = JSON.parse(line)
      return x && Object.keys(x).length === 2 && valid(x.from, 6) && valid(x.to, 6)
    })
  } catch {
    return false
  }
}

export function invalid(key: string, v: unknown, settings: Settings) {
  const f = settings.schema[key]
  const limits = settings.bounds[key]
  if (f.type === 'bool') return typeof v === 'boolean' ? '' : '请选择开启或关闭'
  if (f.type === 'int' || f.type === 'float') {
    if (typeof v !== 'number' || !Number.isFinite(v)) return '请填写有效数字'
    if (f.type === 'int' && !Number.isInteger(v)) return '请输入整数'
    if (limits && (v < limits[0] || v > limits[1]))
      return '请输入 ' + limits[0] + ' 至 ' + limits[1] + ' 之间的值'
    return ''
  }
  if (f.type === 'list') {
    if (!Array.isArray(v) || !v.every((s) => typeof s === 'string')) return '请输入字符串列表'
    const cap = key === 'custom_rules' ? 4096 : 256
    if (v.length > 100 || v.some((x) => !x.trim() || [...x].length > cap || x.includes('\0')))
      return '最多 100 项，每项 1 至 ' + cap + ' 字'
    if (
      key === 'capture_sessions' &&
      !v.every((s) => /^[^:\s]+:(?:GroupMessage|FriendMessage):[^\x00-\x1f]+$/.test(s))
    )
      return '请填写完整的群聊或私聊 UMO'
    if (key === 'trusted_plugins' && !v.every((s) => /^[\p{L}\p{N}_.-]{1,128}$/u.test(s)))
      return '请填写精确的插件注册名，不支持通配符'
    if (!sharedEntries(key, v)) return '请按说明填写每行 JSON 数据，检查字段数量及身份'
    return ''
  }
  if (f.type === 'text') {
    if (
      typeof v !== 'string' ||
      [...v].length > (f._max_chars ?? 256) ||
      /[\x00-\x08\x0b-\x1f\x7f\uD800-\uDFFF]/u.test(v)
    )
      return '请输入不含特殊控制字符的文本，最多 ' + (f._max_chars ?? 256) + ' 字'
    return ''
  }
  if (typeof v !== 'string' || [...v].length > 256 || v.includes('\0')) return '请输入不超过 256 字的文本'
  if (f.options && !f.options.includes(v)) return '请选择支持的选项'
  return ''
}

export function validateFile(raw: unknown, settings: Settings): Values {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) throw new Error('配置必须是 JSON 对象')
  const values = { ...(raw as Values) }
  const keys = Object.keys(settings.schema)
  if (Object.keys(values).length !== keys.length || keys.some((k) => !Object.hasOwn(values, k)))
    throw new Error('文件含未知字段或缺少必要字段。请使用当前版本的设置导出文件')
  for (const k of keys) {
    const error = invalid(k, values[k], settings)
    if (error) throw new Error(settings.schema[k].description + ' · ' + error)
  }
  return values
}

export function displayValue(v: Value, field?: Field) {
  const label = field?.labels?.[field.options?.indexOf(String(v)) ?? -1]
  if (label) return label
  if (typeof v === 'boolean') return v ? '开启' : '关闭'
  if (Array.isArray(v)) return v.join('、') || '空列表'
  return v === '' ? '留空' : String(v)
}
