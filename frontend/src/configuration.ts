import type { Field, Settings, Value, Values } from './types'

export function normalized(field: Field, v: Value): Value {
  if (field.type === 'list' && Array.isArray(v)) return [...new Set(v.map((s) => s.trim()).filter(Boolean))]
  return v
}

function sharedEntries(key: string, rows: string[]) {
  if (!['shared_bots', 'custom_rules'].includes(key)) return true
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
      return key === 'shared_bots'
        ? valid(x, 3)
        : x && Object.keys(x).length === 2 && valid(x.from, 6) && valid(x.to, 6)
    })
  } catch {
    return false
  }
}

export function invalid(key: string, v: unknown, settings: Settings) {
  const f = settings.schema[key]
  const limits = settings.bounds[key]
  if (f.type === 'bool') return typeof v === 'boolean' ? '' : '请选择开启或关闭。'
  if (f.type === 'int' || f.type === 'float') {
    if (typeof v !== 'number' || !Number.isFinite(v)) return '请填写有效数字。'
    if (f.type === 'int' && !Number.isInteger(v)) return '请输入整数。'
    if (limits && (v < limits[0] || v > limits[1]))
      return '请输入 ' + limits[0] + ' 至 ' + limits[1] + ' 之间的值。'
    return ''
  }
  if (f.type === 'list') {
    if (!Array.isArray(v) || !v.every((s) => typeof s === 'string')) return '请输入字符串列表。'
    const cap = ['custom_rules', 'shared_bots'].includes(key) ? 4096 : 256
    if (v.length > 100 || v.some((x) => !x.trim() || [...x].length > cap || x.includes('\0')))
      return '最多 100 项，每项 1 至 ' + cap + ' 字。'
    if (!sharedEntries(key, v)) return '请按说明填写每行 JSON 数据，检查字段数量及身份。'
    return ''
  }
  if (typeof v !== 'string' || [...v].length > 256 || v.includes('\0')) return '请输入不超过 256 字的文本。'
  if (f.options && !f.options.includes(v)) return '请选择支持的选项。'
  return ''
}

export function validateFile(raw: unknown, settings: Settings): Values {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) throw new Error('配置必须是 JSON 对象。')
  const values = { ...(raw as Values) }
  // Older exports lack the activity setting. Preserve the current log preference.
  if (settings.schema.activity_log && !Object.hasOwn(values, 'activity_log'))
    values.activity_log = settings.values.activity_log
  const keys = Object.keys(settings.schema)
  if (Object.keys(values).length !== keys.length || keys.some((k) => !Object.hasOwn(values, k)))
    throw new Error('文件含未知字段或缺少必要字段。请使用当前版本的设置导出文件。')
  for (const k of keys) {
    const error = invalid(k, values[k], settings)
    if (error) throw new Error(settings.schema[k].description + ' · ' + error)
  }
  return values
}

export function displayValue(v: Value) {
  if (typeof v === 'boolean') return v ? '开启' : '关闭'
  if (Array.isArray(v)) return v.join('、') || '空列表'
  return v === '' ? '留空' : String(v)
}
