<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import {
  ArrowDownToLine,
  ArrowUpFromLine,
  Brain,
  Check,
  ChevronRight,
  Cloud,
  Coins,
  Cpu,
  Eye,
  FolderClock,
  Leaf,
  MessageSquareText,
  RotateCcw,
  Save,
  Search,
  Settings2,
  Shield,
  SlidersHorizontal,
  Sparkles,
  Timer,
  TriangleAlert,
  Wrench,
} from '@lucide/vue'
import { download, explain, post, readJsonFile, useLoad } from '../api'
import { displayValue, invalid, normalized, validateFile } from '../configuration'
import { inputDate } from '../format'
import type { Preset, Values } from '../types'
import { confirmAction, dirty, mutate, mutation, notify, route } from '../workspace'
import MaintenanceTools from '../components/MaintenanceTools.vue'
import SettingField from '../components/SettingField.vue'
import State from '../components/State.vue'
import DialogFrame from '../components/DialogFrame.vue'

const settings = useLoad(() => post('settings', {}))
const data = computed(() => settings.value!)
const draft = ref<Values>({})
const group = ref('models')
const query = ref('')
const advanced = ref(false)
const maintenance = ref(route.value.setting === 'maintenance')
const reviewing = ref(false)
const fileInput = ref<HTMLInputElement>()
const icons: Record<string, typeof Cpu> = {
  models: Cpu,
  capture: MessageSquareText,
  privacy: Shield,
  retrieval: Search,
  forgetting: Timer,
  tools: Sparkles,
  limits: Coins,
  retention: FolderClock,
}
const presets = {
  light: { name: '轻量', caption: '降低额外开销', icon: Leaf },
  balanced: { name: '均衡', caption: '推荐默认策略', icon: Cloud },
  deep: { name: '深度', caption: '扩大证据预算', icon: Brain },
}
const keys = computed(() => Object.keys(settings.value?.schema ?? {}))
const matching = computed(() => {
  const term = query.value.trim().toLowerCase()
  return data.value.groups
    .map((g) => {
      const entries = g.keys.filter(
        (k) =>
          !term ||
          [g.title, data.value.schema[k].description, data.value.schema[k].hint || '', k].some((s) =>
            s.toLowerCase().includes(term),
          ),
      )
      const basic = entries.filter((k) => !!term || !g.advanced.includes(k))
      return { ...g, basic, advanced: term ? [] : g.advanced }
    })
    .filter((g) => (term ? g.basic.length : g.key === group.value))
})
const normalizedDraft = computed(() =>
  Object.fromEntries(keys.value.map((k) => [k, normalized(data.value.schema[k], draft.value[k])])),
)
const changedKeys = computed(() =>
  keys.value.filter(
    (k) => JSON.stringify(normalizedDraft.value[k]) !== JSON.stringify(data.value.values[k]),
  ),
)
const warnings = computed(() => {
  if (!changedKeys.value.length) return []
  const groups = data.value.groups
    .filter((g) => g.keys.some((k) => k !== 'activity_log' && changedKeys.value.includes(k)))
    .map((g) => g.key)
  const messages = []
  if (groups.includes('privacy') || groups.includes('tools'))
    messages.push('访问范围或工具权限将变化，请核对允许的身份与授权对象。')
  if (groups.includes('retention') || groups.includes('forgetting'))
    messages.push('缩短保留期可能在下一轮维护时清理原文、摘要或备份。')
  if (groups.some((g) => ['models', 'retrieval', 'limits', 'capture'].includes(g)))
    messages.push('调整模型和检索参数可能增加模型调用费用或触发索引重建。')
  return messages
})
const currentPreset = computed(() =>
  Object.keys(presets).find((k) => {
    const patch = settings.value?.presets[k as Preset]
    return (
      patch &&
      Object.keys(patch).length > 0 &&
      Object.keys(patch).every(
        (key) => JSON.stringify(patch[key]) === JSON.stringify(normalizedDraft.value[key]),
      )
    )
  }),
)
watch(changedKeys, (x) => {
  dirty.value = x.length > 0
})
onBeforeUnmount(() => (dirty.value = false))
watch(
  () => settings.value,
  (cfg) => {
    if (!cfg) return
    draft.value = structuredClone(cfg.values)
    if (route.value.setting && !maintenance.value) void focusField(route.value.setting)
  },
)
async function focusField(key: string) {
  const g = settings.value?.groups.find((item) => item.keys.includes(key))
  if (!g) return
  query.value = ''
  group.value = g.key
  advanced.value = g.advanced.includes(key)
  await nextTick()
  const row = [...document.querySelectorAll<HTMLElement>('[data-setting]')].find(
    (el) => el.dataset.setting === key,
  )
  row?.scrollIntoView({ block: 'center' })
  row?.querySelector<HTMLElement>('input,select,textarea')?.focus({ preventScroll: true })
}
async function changeGroup(key: string) {
  group.value = key
  query.value = ''
  advanced.value = false
  await nextTick()
  const first = document.querySelector<HTMLElement>('.config')
  if (first && first.getBoundingClientRect().top < 60) first.scrollIntoView({ block: 'start' })
}
function applyPreset(key: Preset) {
  const patch = data.value.presets[key]
  for (const [k, v] of Object.entries(patch)) {
    if (
      !Object.hasOwn(data.value.schema, k) ||
      data.value.schema[k]._special ||
      data.value.groups.some((g) => ['privacy', 'tools', 'models'].includes(g.key) && g.keys.includes(k))
    )
      continue
    draft.value[k] = structuredClone(v)
  }
  notify(
    changedKeys.value.length
      ? presets[key].name + '预设已写入草稿。请检查修改后保存。'
      : '当前配置已符合所选预设。',
  )
}
function undo() {
  draft.value = structuredClone(data.value.values)
}
function exportConfig() {
  download('yunjian-settings-' + inputDate() + '.json', [JSON.stringify(data.value.values, null, 2)])
  notify('已导出当前生效的设置，不包含未保存的草稿。')
}
async function importConfig(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file) return
  input.value = ''
  try {
    const values = validateFile(await readJsonFile(file, 1024 * 1024), data.value)
    if (
      dirty.value &&
      !(await confirmAction('替换当前草稿？', '导入的设置将替换所有未保存的修改。', '替换草稿', true))
    )
      return
    draft.value = values
    if (changedKeys.value.length) reviewing.value = true
    else notify('文件与当前设置一致。')
  } catch (e) {
    notify(explain(e), true)
  }
}
async function reset() {
  if (
    !(await confirmAction(
      '恢复默认设置？',
      '将用默认值替换当前草稿，包括已选择的模型和共享规则。保存后才会生效。',
      '载入默认值',
      true,
    ))
  )
    return
  draft.value = Object.fromEntries(
    keys.value.map((k) => [k, structuredClone(data.value.schema[k].default)]),
  )
  if (!changedKeys.value.length) notify('当前设置已是默认值。')
  else reviewing.value = true
}
function review() {
  for (const k of keys.value) {
    const issue = invalid(k, normalizedDraft.value[k], data.value)
    if (issue) {
      notify(data.value.schema[k].description + ' · ' + issue, true)
      void focusField(k)
      return
    }
  }
  reviewing.value = true
}
async function save() {
  await mutate(async () => {
    const response = await post('configure', {
      values: normalizedDraft.value,
      version: data.value.version,
      confirm: true,
    })
    settings.value = response
    reviewing.value = false
    notify('设置已保存并生效。')
  })
}
async function toggle(value: boolean) {
  if (
    value &&
    dirty.value &&
    !(await confirmAction('先放弃未保存的设置？', '维护操作需要使用已生效的配置。', '放弃修改', true))
  )
    return
  if (value && dirty.value) draft.value = structuredClone(data.value.values)
  maintenance.value = value
}
</script>
<template>
  <div class="page">
    <header class="page-head">
      <h1>设置与维护</h1>
      <div class="segment">
        <button type="button" :aria-pressed="!maintenance" @click="toggle(false)" :disabled="mutation">
          <Settings2 />参数设置
        </button>
        <button type="button" :aria-pressed="maintenance" @click="toggle(true)" :disabled="mutation">
          <Wrench />维护与备份
        </button>
      </div>
    </header>
    <MaintenanceTools v-if="maintenance" />
    <State
      v-else-if="!settings.value"
      :busy="settings.busy"
      :error="settings.error"
      @retry="settings.run()"
    />
    <template v-else>
      <section class="panel presets">
        <div class="intro">
          <h2 class="row"><SlidersHorizontal class="accent" />策略预设</h2>
          <p class="hint">
            三种策略都使用相同的身份隔离和联合证据选择。仅修改草稿，保留模型和权限。深度模式可能增加费用。
          </p>
        </div>
        <div class="choices">
          <button
            type="button"
            class="row"
            v-for="(p, key) of presets"
            :key="key"
            :aria-pressed="currentPreset === key"
            @click="applyPreset(key)"
          >
            <component :is="p.icon" />
            <span class="stack grow"
              ><b>{{ p.name }}</b
              ><small>{{ p.caption }}</small></span
            >
            <Check v-if="currentPreset === key" />
          </button>
        </div>
      </section>
      <div class="grid settings">
        <aside class="stack sticky">
          <label class="search"
            ><Search /><input
              type="search"
              v-model.trim="query"
              placeholder="查找设置"
              aria-label="查找设置"
          /></label>
          <div class="groups">
            <button
              type="button"
              v-for="g in data.groups"
              :key="g.key"
              class="row"
              :aria-pressed="!query && group === g.key"
              @click="changeGroup(g.key)"
            >
              <component :is="icons[g.key] || Settings2" /><span class="grow">{{ g.title }}</span>
              <span class="dot accent" v-if="g.keys.some((k) => changedKeys.includes(k))"></span>
              <ChevronRight v-else />
            </button>
          </div>
          <select
            class="compact-groups"
            aria-label="设置分组"
            :value="query ? '' : group"
            @change="changeGroup(($event.target as HTMLSelectElement).value)"
          >
            <option v-if="query" disabled value="">搜索结果</option>
            <option v-for="g in data.groups" :key="g.key" :value="g.key">{{ g.title }}</option>
          </select>
        </aside>
        <div class="stack">
          <section v-for="g in matching" :key="g.key" class="panel config">
            <header class="panel-head">
              <h2><component :is="icons[g.key] || Settings2" />{{ g.title }}</h2>
              <small v-if="g.key === 'models'" class="muted"
                >模型均可选，可复用 AstrBot 已配置的服务。无需安装本地推理引擎。</small
              >
            </header>
            <div>
              <SettingField
                v-for="key of g.basic"
                :name="key"
                :settings="data"
                v-model="draft[key]"
                :key="key"
              />
            </div>
            <details
              class="fold"
              v-if="g.advanced.length"
              :open="advanced"
              @toggle="advanced = ($event.target as HTMLDetailsElement).open"
            >
              <summary>
                高级参数 <small>{{ g.advanced.length }} 项</small>
              </summary>
              <SettingField
                v-for="key of g.advanced"
                :name="key"
                :settings="data"
                v-model="draft[key]"
                :key="key"
              />
            </details>
          </section>
          <State v-if="!matching.length" class="panel" title="没有匹配的设置"
            ><button class="link" @click="query = ''">清除搜索</button></State
          >
        </div>
      </div>
      <footer class="panel tools row wrap between">
        <div class="row wrap tight">
          <button type="button" class="btn small ghost" @click="fileInput?.click()">
            <ArrowUpFromLine />导入配置
          </button>
          <input type="file" hidden accept=".json" ref="fileInput" @change="importConfig" />
          <button type="button" class="btn small ghost" @click="exportConfig">
            <ArrowDownToLine />导出配置
          </button>
          <button type="button" class="btn small ghost" @click="reset"><RotateCcw />恢复默认</button>
        </div>
        <div class="row">
          <span class="hint" aria-live="polite" :class="{ warning: dirty }">{{
            dirty ? changedKeys.length + ' 项未保存' : '当前设置已生效'
          }}</span>
          <button v-if="dirty" class="link" type="button" @click="undo">撤销</button>
          <button type="button" class="btn primary" :disabled="!dirty || mutation" @click="review">
            <Eye />检查并保存
          </button>
        </div>
      </footer>
      <DialogFrame
        v-if="reviewing"
        wide
        :title="'检查 ' + changedKeys.length + ' 项修改'"
        :busy="mutation"
        @close="reviewing = false"
      >
        <p class="notice warning" v-for="warning in warnings" :key="warning">
          <TriangleAlert />{{ warning }}
        </p>
        <div class="diff" v-for="k in changedKeys" :key="k">
          <strong>{{ data.schema[k].description }}</strong>
          <small class="muted">{{ displayValue(data.values[k]) }}</small>
          <span>{{ displayValue(normalizedDraft[k]) }}</span>
        </div>
        <template #footer>
          <button class="btn" type="button" :disabled="mutation" @click="reviewing = false">
            返回编辑
          </button>
          <button class="btn primary" type="button" :disabled="mutation" @click="save">
            <Save />确认保存
          </button>
        </template>
      </DialogFrame>
    </template>
  </div>
</template>
<style scoped>
.presets {
  display: grid;
  grid-template-columns: minmax(255px, 1fr) minmax(500px, 1.6fr);
  align-items: center;
  gap: 22px;
}
.intro h2 {
  margin-bottom: 8px;
}
.choices {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 10px;
}
.choices button {
  background: var(--subtle);
  border: 1px solid transparent;
  border-radius: 14px;
  padding: 16px 13px;
  text-align: left;
  gap: 10px;
}
.choices button:hover {
  background: var(--hover);
}
.choices button[aria-pressed='true'] {
  background: var(--tint);
  color: var(--primary);
  border-color: color-mix(in srgb, var(--primary) 58%, var(--line));
}
.choices small {
  color: var(--muted);
}
.choices .stack {
  gap: 2px;
}
.choices .lucide:first-child {
  width: 21px;
  height: 21px;
  color: var(--primary);
}
.settings {
  grid-template-columns: clamp(195px, 19vw, 290px) minmax(0, 1fr);
  align-items: start;
}
.sticky {
  position: sticky;
  top: calc(var(--top) + 18px);
}
.groups {
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.groups button {
  width: 100%;
  text-align: left;
  color: var(--muted);
  font-weight: 520;
  padding: 11px 12px;
  border-radius: 11px;
}
.groups button:hover {
  background: var(--hover);
}
.groups button[aria-pressed='true'] {
  background: var(--surface);
  color: var(--primary);
  box-shadow: var(--shadow);
  font-weight: 620;
}
.groups .lucide:last-child {
  width: 14px;
  height: 14px;
}
.compact-groups {
  display: none;
}
.config .panel-head {
  border-bottom: 1px solid var(--line);
  padding-bottom: 16px;
}
.config .panel-head + * {
  margin-top: 0;
}
.config .panel-head small {
  flex: 1 1 230px;
  text-align: right;
}
@media (max-width: 600px) {
  .config .panel-head small {
    text-align: left;
  }
}
.config {
  padding-bottom: 14px;
}
.tools {
  position: sticky;
  bottom: 10px;
  z-index: 5;
  backdrop-filter: blur(17px);
  padding: 12px 15px;
  border-radius: 16px;
  box-shadow: 0 10px 28px #263d670e;
}
.diff {
  display: flex;
  flex-direction: column;
  gap: 3px;
}
.diff small {
  text-decoration: line-through;
}
.diff span {
  color: var(--primary);
  font-size: 13px;
}
@media (max-width: 955px) {
  .presets {
    grid-template-columns: minmax(0, 1fr);
    gap: 16px;
  }
  .settings {
    grid-template-columns: 180px minmax(0, 1fr);
  }
}
@media (max-width: 780px) {
  .settings {
    grid-template-columns: minmax(0, 1fr);
  }
  .groups {
    display: none;
  }
  .compact-groups {
    display: block;
  }
  .sticky {
    position: static;
    display: grid;
    grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
  }
  .tools {
    justify-content: center;
  }
  .tools .row {
    justify-content: center;
  }
  .tools .btn.small {
    padding-inline: 6px;
  }
}
@media (max-width: 540px) {
  .choices {
    gap: 6px;
  }
  .choices button {
    flex-direction: column;
    position: relative;
    gap: 6px;
    text-align: center;
    padding: 10px 2px;
  }
  .choices small {
    font-size: 11px;
  }
  .choices .lucide:last-child {
    position: absolute;
    top: 6px;
    right: 4px;
    width: 14px;
    height: 14px;
  }
  .tools {
    padding: 8px;
    gap: 6px;
  }
  .tools .btn.small {
    font-size: 12px;
    padding-inline: 4px;
  }
  .tools .btn.small .lucide {
    display: none;
  }
}
</style>
