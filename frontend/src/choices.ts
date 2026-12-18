import type { Identity } from './types'

export type ChoiceValue = string | number | boolean | undefined
export interface Option {
  value: ChoiceValue
  label: string
  hint?: string
  disabled?: boolean
  identity?: Identity
  group?: boolean
}
export function choices(labels: Record<string, string>, first?: string, value?: ChoiceValue): Option[] {
  const result: Option[] = Object.entries(labels).map(([value, label]) => ({ value, label }))
  if (first) result.unshift({ label: first, value })
  return result
}
export function suggestions(items: readonly string[] | undefined, all = '全部'): Option[] {
  return [{ value: '', label: all }, ...(items ?? []).map((v) => ({ value: v, label: v }))]
}
