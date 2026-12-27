import {
  h,
  vModelDynamic,
  vModelText,
  withDirectives,
  type App,
  type FunctionalComponent,
  type ButtonHTMLAttributes,
  type InputHTMLAttributes,
  type TextareaHTMLAttributes,
} from 'vue'
import DateControl from './DateControl.vue'
import FileControl from './FileControl.vue'
import { rail } from './rail'
import './controls.css'

type ModelBinding = {
  modelValue?: unknown
  modelModifiers?: Record<string, boolean>
  'onUpdate:modelValue'?: (value: any) => void
}

// Keep a single semantic DOM node for labels, forms, IME composition and template refs.
const UiButton: FunctionalComponent<ButtonHTMLAttributes & { busy?: boolean }> = (attrs, { slots }) => {
  const { busy, ...button } = attrs
  if (busy) {
    button['aria-busy'] = true
    button.disabled = true
  }
  return h('button', { type: 'button', ...button, class: ['ui-button', button.class] }, slots.default?.())
}
const UiInput: FunctionalComponent<InputHTMLAttributes & ModelBinding> = (attrs) => {
  const { modelValue, modelModifiers, ...input } = attrs
  const bound = !!input['onUpdate:modelValue']
  if (input.type === 'range') {
    const min = Number(input.min ?? 0)
    const max = Number(input.max ?? 100)
    const value = Number(bound ? modelValue : input.value)
    const percent =
      max > min && Number.isFinite(value)
        ? Math.min(100, Math.max(0, ((value - min) * 100) / (max - min)))
        : 0
    input.style = [input.style, { '--filled': percent + '%' }]
  }
  const node = h('input', { ...input, class: ['ui-input', input.class] })
  return bound ? withDirectives(node, [[vModelDynamic, modelValue, undefined, modelModifiers ?? {}]]) : node
}
const UiTextarea: FunctionalComponent<TextareaHTMLAttributes & ModelBinding> = (attrs) => {
  const { modelValue, modelModifiers, ...input } = attrs
  const node = h('textarea', { ...input, class: ['ui-input', 'ui-textarea', input.class] })
  return input['onUpdate:modelValue']
    ? withDirectives(node, [[vModelText, modelValue, undefined, modelModifiers ?? {}]])
    : node
}
UiButton.inheritAttrs = UiInput.inheritAttrs = UiTextarea.inheritAttrs = false

export function installControls(app: App) {
  app.component('UiButton', UiButton)
  app.component('UiInput', UiInput)
  app.component('UiTextarea', UiTextarea)
  app.component('UiDate', DateControl)
  app.component('UiFile', FileControl)
  app.directive('rail', rail)
}

declare module 'vue' {
  interface GlobalComponents {
    UiButton: typeof UiButton
    UiInput: typeof UiInput
    UiTextarea: typeof UiTextarea
    UiDate: typeof DateControl
    UiFile: typeof FileControl
  }
  interface GlobalDirectives {
    vRail: typeof rail
  }
}
