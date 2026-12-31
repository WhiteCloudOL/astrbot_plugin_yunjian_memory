<script setup lang="ts">
import Choice from '../components/Choice.vue'
import StrategyPresets from '../components/StrategyPresets.vue'

import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import {
  ArrowDownToLine,
  ArrowUpFromLine,
  ArrowRight,
  Compass,
  CircleCheck,
  ChevronRight,
  Pencil,
  Coins,
  Cpu,
  Eye,
  FolderClock,
  Undo2,
  MessageSquareText,
  RotateCcw,
  Save,
  Search,
  Settings2,
  Shield,
  Sparkles,
  TextQuote,
  Timer,
  TriangleAlert,
  Wrench,
  X,
} from '@lucide/vue'
import { download, explain, post, readJsonFile, useLoad } from '../api'
import { displayValue, invalid, matchesSetting, normalized, validateFile } from '../configuration'
import { inputDate } from '../format'
import { type Preset, type Values } from '../types'
import { confirmAction, dirty, refreshing, mutate, mutation, notify, route } from '../workspace'
import CapturePolicy from '../components/CapturePolicy.vue'
import MaintenanceTools from '../components/MaintenanceTools.vue'
import SettingField from '../components/SettingField.vue'
import State from '../components/State.vue'
import DialogFrame from '../components/DialogFrame.vue'
import SetupAssistant from '../components/SetupAssistant.vue'

const originalGuide = ref('')
const guiding = computed(() => !!originalGuide.value)
const settings = useLoad((signal) => post('settings', {}, signal), route.value.setting !== 'maintenance')
const data = computed(() => settings.value!)
const draft = ref<Values>({})
const group = ref('models')
const query = ref('')
const panels = ref<HTMLElement>()
const advanced = ref(false)
const maintenance = ref(route.value.setting === 'maintenance')
const reviewing = ref(false)
let previewRequest: AbortController | undefined
let fileRequest = 0
const preview = ref<{ title: string; text: string; estimated_tokens: number; counter: string }>()
const fileInput = ref<HTMLInputElement>()
const icons: Record<string, typeof Cpu> = {
  models: Cpu,
  capture: MessageSquareText,
  privacy: Shield,
  retrieval: Search,
  forgetting: Timer,
  tools: Sparkles,
  prompts: TextQuote,
  limits: Coins,
  retention: FolderClock,
}
function idleLabel(seconds: number) {
  if (seconds % 3600 === 0) return seconds / 3600 + ' 小时'
  if (seconds % 60 === 0) return seconds / 60 + ' 分钟'
  return seconds + ' 秒'
}
const fieldBreaks: Record<string, string> = {
  instant_llm: '整理方式',
  batch_messages: '整理窗口',
  plugin_api_enabled: '插件联动',
  rerank: '候选复核',
  prompt_search: '对话工具',
  model_concurrency: '并发与间隔',
  storage_mb: '存储与队列',
  backup_hours: '自动备份',
}
const keys = computed(() => Object.keys(settings.value?.schema ?? {}))
const grouped = computed(() => {
  const term = query.value.trim().toLowerCase()
  return data.value.groups.map((g) => {
    const entries = g.keys.filter((k) => matchesSetting(data.value, g.title, k, term))
    const basic = entries.filter((k) => {
      if (term) return true
      if (k === 'trusted_plugins')
        return draft.value.plugin_api_enabled || invalid(k, normalizedDraft.value[k], data.value)
      return !g.advanced.includes(k)
    })
    return { ...g, basic, advanced: term ? [] : g.advanced }
  })
})
const matching = computed(() =>
  grouped.value.filter((g) => (query.value ? g.basic.length : g.key === group.value)),
)
const count = computed(() => matching.value.reduce((n, g) => n + g.basic.length, 0))
const currentGroup = computed(() => data.value.groups.find((g) => g.key === group.value)?.title)
const different = computed(() => new Set(changedKeys.value))
const normalizedDraft = computed(() =>
  Object.fromEntries(keys.value.map((k) => [k, normalized(data.value.schema[k], draft.value[k])])),
)
const changedKeys = computed(() =>
  keys.value.filter(
    (k) => JSON.stringify(normalizedDraft.value[k]) !== JSON.stringify(data.value.values[k]),
  ),
)
const backgroundSlots = computed(() => Math.max(1, Number(draft.value.model_concurrency) - 1))
const sharing = computed(() => {
  if (draft.value.default_scope === 'user') return '回忆同一用户跨会话、跨群的经历及本群公共记忆'
  if (draft.value.default_scope === 'session') return '回忆当前来源会话及本群公共记忆'
  return '同一人格可回忆不同用户、群聊和会话的记忆'
})
const emptyWhitelist = computed(
  () =>
    draft.value.capture_whitelist_enabled &&
    !(normalizedDraft.value.capture_sessions as string[] | undefined)?.length,
)
const warnings = computed(() => {
  if (!changedKeys.value.length) return []
  const groups = data.value.groups
    .filter((g) => g.keys.some((k) => k !== 'activity_log' && changedKeys.value.includes(k)))
    .map((g) => g.key)
  const messages = []
  if (groups.includes('prompts')) messages.push('更新后的提示词将在后续模型请求中生效')
  if (groups.includes('capture') && draft.value.auto_capture) {
    if (!draft.value.use_llm) messages.push('模型处理暂停，暂存消息按队列容量与保留期管理')
    else if (draft.value.instant_llm) messages.push('即时 LLM 逐条整理消息，请求次数随消息量增长')
  }
  if (draft.value.auto_capture && draft.value.full_capture && groups.includes('capture'))
    messages.push('全量记忆覆盖未唤醒的群消息')
  if (draft.value.auto_capture && emptyWhitelist.value)
    messages.push('采集白名单已开启且为空，当前采集范围为空')
  if (changedKeys.value.includes('capture_whitelist_enabled') && !draft.value.capture_whitelist_enabled)
    messages.push('采集将采用常规会话范围')
  if (changedKeys.value.includes('default_scope')) messages.push('新旧记忆立即按新检索范围查询')
  if (changedKeys.value.some((k) => ['trusted_plugins', 'plugin_api_enabled'].includes(k))) {
    const peers = normalizedDraft.value.trusted_plugins as string[]
    const access = peers.length ? `仅允许白名单中的 ${peers.length} 个插件` : '允许所有已启用插件'
    messages.push(
      draft.value.plugin_api_enabled
        ? `${access}调用联动接口及同步角色生活事实，更新后重新建立引用与跟进授权`
        : '插件联动及角色事实召回将停用，引用与跟进授权同步结束',
    )
  }
  if (changedKeys.value.includes('commands_enabled'))
    messages.push(
      draft.value.commands_enabled ? 'AstrBot 管理员可使用云笺聊天命令' : '所有云笺聊天命令将静默关闭',
    )
  if (
    groups.includes('tools') ||
    data.value.groups.some(
      (g) =>
        g.key === 'privacy' &&
        g.keys.some(
          (k) => !['default_scope', 'commands_enabled'].includes(k) && changedKeys.value.includes(k),
        ),
    )
  )
    messages.push('访问范围或工具权限将变化')
  if (groups.includes('forgetting')) messages.push('半衰期影响淡化和休眠时间，保留期单独计算')
  if (groups.includes('retention'))
    messages.push('到期记录会退出检索，下一轮维护将按新保留期限删除到期数据')
  if (groups.some((g) => ['models', 'retrieval', 'limits'].includes(g)))
    messages.push('模型和检索参数将影响请求量与索引更新')
  return messages
})
const currentPreset = computed(() =>
  Object.keys(settings.value?.presets ?? {}).find((k) => {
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
watch(normalizedDraft, () => {
  previewRequest?.abort()
  previewRequest = undefined
})
watch([group, query, guiding, maintenance, reviewing, refreshing, route], () => {
  previewRequest?.abort()
  previewRequest = undefined
  fileRequest++
})
onBeforeUnmount(() => {
  previewRequest?.abort()
  fileRequest++
  dirty.value = false
})
watch(refreshing, async () => {
  if (maintenance.value) return
  originalGuide.value = ''
  if (settings.value) draft.value = structuredClone(settings.value.values)
  await settings.run(true)
})
watch(
  () => settings.value,
  (cfg) => {
    if (!cfg) return
    draft.value = structuredClone(cfg.values)
    if (route.value.setting && !maintenance.value) void focusField(route.value.setting)
  },
)
watch(route, async (next) => {
  if (!next.setting) return
  if (next.setting === 'maintenance') return toggle(true)
  if (maintenance.value) await toggle(false)
  if (settings.value) await focusField(next.setting)
})
async function focusField(key: string) {
  if (mutation.value) return
  reviewing.value = false
  if (key === 'guide') {
    route.value = {}
    if (!guiding.value) originalGuide.value = JSON.stringify(draft.value)
    window.scrollTo({ top: 0, behavior: 'instant' })
    return
  }
  originalGuide.value = ''
  const g = settings.value?.groups.find((item) => item.keys.includes(key))
  if (!g) return
  query.value = key === 'trusted_plugins' && !draft.value.plugin_api_enabled ? key : ''
  group.value = g.key
  advanced.value = g.advanced.includes(key)
  await nextTick()
  const row = [...document.querySelectorAll<HTMLElement>('[data-setting]')].find(
    (el) => el.dataset.setting === key,
  )
  if (!row) return
  const fold = row.closest('details')
  // A programmatic jump must reveal ::details-content before scrolling and focusing.
  fold?.classList.add('jump')
  row.scrollIntoView({ block: 'center' })
  if (!window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
    row.animate([{ background: 'var(--tint)' }, { background: 'transparent' }], { duration: 1150 })
  }
  row
    .querySelector<HTMLElement>(
      "input:not([type=range]),[role='combobox'],textarea,.segment button[aria-pressed=true]",
    )
    ?.focus({ preventScroll: true })
  fold?.classList.remove('jump')
}
function changeGroup(key: string) {
  group.value = key
  query.value = ''
  advanced.value = false
}
watch(
  [group, query],
  () => {
    const area = panels.value
    const nav = area?.previousElementSibling?.getBoundingClientRect()
    if (!area || !nav) return
    const visibleTop = window.matchMedia('(max-width: 780px)').matches ? nav.bottom : nav.top
    if (area.getBoundingClientRect().top < visibleTop - 1) area.scrollIntoView({ block: 'start' })
  },
  { flush: 'post' },
)
function applyPreset(key: Preset) {
  const patch = data.value.presets[key]
  for (const [k, v] of Object.entries(patch)) {
    if (
      !Object.hasOwn(data.value.schema, k) ||
      data.value.schema[k]._special ||
      data.value.schema[k].type === 'list' ||
      data.value.groups.some(
        (g) => ['privacy', 'tools', 'models', 'retention'].includes(g.key) && g.keys.includes(k),
      )
    )
      continue
    draft.value[k] = structuredClone(v)
  }
  if (!changedKeys.value.length) notify('当前设置已与所选预设一致，无需保存')
}
function undo() {
  draft.value = structuredClone(data.value.values)
}
function exportConfig() {
  download('yunjian-settings-' + inputDate() + '.json', [JSON.stringify(data.value.values, null, 2)])
  notify('已导出当前生效的设置，不包含未保存的草稿')
}
async function importConfig(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file) return
  input.value = ''
  const id = ++fileRequest
  try {
    const contents = await readJsonFile(file, 1024 * 1024)
    if (id !== fileRequest || document.querySelector('dialog[open]')) return
    const values = validateFile(contents, data.value)
    if (
      dirty.value &&
      !(await confirmAction('替换当前草稿？', '导入的设置将替换所有未保存的修改', '替换草稿', true))
    )
      return
    if (id !== fileRequest) return
    draft.value = values
    if (changedKeys.value.length) review()
    else notify('文件与当前设置一致')
  } catch (e) {
    if (id === fileRequest) notify(explain(e), true)
  }
}
async function reset() {
  if (
    !(await confirmAction(
      '恢复默认设置？',
      '将用默认值替换当前草稿，包括已选择的模型和共享规则。保存后才会生效',
      '载入默认值',
      true,
    ))
  )
    return
  draft.value = Object.fromEntries(
    keys.value.map((k) => [k, structuredClone(data.value.schema[k].default)]),
  )
  if (!changedKeys.value.length) notify('当前设置已是默认值')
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
async function previewPrompt(field: string) {
  if (previewRequest) return
  const request = new AbortController()
  previewRequest = request
  try {
    const inputs = ['prompt_extract', 'prompt_summary'].includes(field)
      ? [
          'prompt_extract',
          'prompt_summary',
          'auto_summary',
          'model_min_confidence',
          'capture_replies',
          'extract_detail',
          'extract_limit',
        ]
      : [field]
    const values = Object.fromEntries(inputs.map((k) => [k, normalizedDraft.value[k]]))
    const result = await post('preview_prompt', { field, values }, request.signal)
    if (request.signal.aborted || document.querySelector('dialog[open]')) return
    preview.value = { title: data.value.schema[field].description, ...result }
  } catch (err) {
    if (!request.signal.aborted) notify(explain(err), true)
  } finally {
    if (previewRequest === request) previewRequest = undefined
  }
}
async function save() {
  await mutate(async () => {
    const response = await post('configure', {
      values: normalizedDraft.value,
      version: data.value.version,
      confirm: true,
    })
    originalGuide.value = ''
    settings.value = response
    reviewing.value = false
    notify('设置已保存并生效')
  })
}
async function startGuide() {
  if (maintenance.value) await toggle(false)
  if (settings.value && !settings.busy) await focusField('guide')
}
async function toggle(value: boolean) {
  if (
    value &&
    dirty.value &&
    !(await confirmAction('先放弃未保存的设置？', '维护操作需要使用已生效的配置', '放弃修改', true))
  )
    return
  if (value && dirty.value) draft.value = structuredClone(data.value.values)
  if (guiding.value) window.scrollTo({ top: 0, behavior: 'instant' })
  originalGuide.value = ''
  maintenance.value = value
  if (!value && !settings.value && !settings.busy) await settings.run()
}
</script>
<template>
  <div class="page studio" :inert="settings.busy && !!settings.value && !maintenance">
    <header class="page-head">
      <h1>设置与维护</h1>
      <div v-rail class="segment">
        <UiButton
          type="button"
          :aria-pressed="!maintenance && !guiding"
          @click="toggle(false)"
          :disabled="mutation"
        >
          <Settings2 />参数设置
        </UiButton>
        <UiButton
          type="button"
          :aria-pressed="guiding"
          :disabled="mutation || settings.busy"
          @click="startGuide"
          ><Compass />配置向导</UiButton
        >
        <UiButton type="button" :aria-pressed="maintenance" @click="toggle(true)" :disabled="mutation">
          <Wrench />维护与备份
        </UiButton>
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
      <SetupAssistant
        v-if="guiding"
        :data="data"
        :draft="draft"
        :values="normalizedDraft"
        :active="currentPreset"
        :count="changedKeys.length"
        :can-undo="originalGuide !== JSON.stringify(draft)"
        @preset="applyPreset"
        @undo="draft = JSON.parse(originalGuide)"
        @review="review"
        @locate="focusField"
        @close="toggle(false)"
      />
      <template v-else>
        <StrategyPresets :presets="data.presets" :active="currentPreset" @choose="applyPreset" />
        <div class="grid settings">
          <aside class="panel sticky">
            <div class="search" :class="{ filled: query }">
              <Search /><UiInput
                type="search"
                v-model.trim="query"
                placeholder="查找设置"
                aria-label="查找设置"
                @keydown.esc="query = ''"
              />
              <UiButton class="clear" v-if="query" aria-label="清除设置搜索" @click="query = ''"
                ><X
              /></UiButton>
            </div>
            <nav class="groups" aria-label="参数分类" v-rail>
              <UiButton
                type="button"
                v-for="g in grouped"
                :key="g.key"
                class="row"
                :aria-label="g.title"
                :aria-pressed="!query && group === g.key"
                @click="changeGroup(g.key)"
              >
                <component :is="icons[g.key] || Settings2" /><span class="grow">{{ g.title }}</span>
                <span
                  class="dot accent"
                  v-if="g.keys.some((k) => different.has(k))"
                  title="有未保存的修改"
                ></span>
                <small v-if="query" :class="{ match: g.basic.length }">{{ g.basic.length }}</small>
                <ChevronRight v-else />
              </UiButton>
            </nav>
            <div class="compact-groups">
              <Choice
                aria-label="设置分组"
                :model-value="query ? '' : group"
                placeholder="搜索结果"
                @change="changeGroup"
                :options="
                  grouped.map((g) => ({
                    value: g.key,
                    label: g.title,
                    hint: g.keys.some((k) => different.has(k))
                      ? '有未保存的修改'
                      : query
                        ? g.basic.length + ' 项匹配'
                        : '',
                  }))
                "
              />
            </div>
          </aside>
          <div class="stack panels" ref="panels">
            <div v-if="query" class="results row between wrap">
              <span role="status">找到 {{ count }} 项设置</span>
              <UiButton class="link" @click="query = ''">返回{{ currentGroup }}</UiButton>
            </div>
            <section v-for="g in matching" :key="g.key" class="panel config">
              <header class="panel-head">
                <h2>
                  <span class="heading-icon"><component :is="icons[g.key] || Settings2" /></span
                  >{{ g.title }}
                </h2>
                <small v-if="g.keys.some((k) => different.has(k))" class="edited"
                  >已改 {{ g.keys.filter((k) => different.has(k)).length }} 项</small
                >
              </header>
              <p class="annotation" v-if="g.key === 'privacy'">{{ sharing }}</p>
              <template v-if="g.key === 'capture'">
                <div
                  v-if="!draft.auto_capture || emptyWhitelist || !draft.use_llm || draft.instant_llm"
                  class="notice warning policy-notice"
                >
                  <TriangleAlert />
                  <div>
                    <p v-if="!draft.auto_capture">自动采集已关闭，手动记住和召回照常运行</p>
                    <p v-if="emptyWhitelist">采集白名单已开启且为空，当前采集范围为空</p>
                    <p v-if="draft.auto_capture && !draft.use_llm">
                      自动模型处理已暂停，消息按队列容量和保留期限暂存
                    </p>
                    <p v-else-if="draft.auto_capture && draft.instant_llm">
                      即时 LLM 逐条整理消息，窗口 LLM 合并请求并保留上下文
                    </p>
                  </div>
                </div>
              </template>
              <div v-if="g.key === 'limits'" class="annotation">
                <p>
                  后台共用 {{ backgroundSlots }} 个请求名额，提取可同时处理
                  {{ Math.min(Number(draft.extract_concurrency), backgroundSlots) }} 批，向量索引可同时处理
                  {{ Math.min(Number(draft.vector_concurrency), backgroundSlots) }} 批。模型总并发大于 1
                  时为聊天保留一个名额。
                </p>
                <p>
                  提取请求至少间隔 {{ draft.extract_interval_ms }} 毫秒，失败后最多自动重试
                  {{ draft.extract_retries }} 次。
                </p>
              </div>
              <template v-if="g.key === 'prompts'">
                <p v-if="!draft.use_llm || !draft.auto_capture" class="notice warning policy-notice">
                  <TriangleAlert />自动提取已暂停，提示词保存后将在恢复提取时使用
                </p>
                <p v-else class="annotation">
                  可以用示例消息预览提取、摘要和引用时的提示词，不会请求模型。
                </p>
              </template>
              <div>
                <template v-for="key of g.basic" :key="key">
                  <div v-if="!query && fieldBreaks[key]" class="subhead">
                    <h3>{{ fieldBreaks[key] }}</h3>
                    <p
                      v-if="
                        key === 'batch_messages' &&
                        draft.auto_capture &&
                        draft.use_llm &&
                        !draft.instant_llm
                      "
                    >
                      每批最多 {{ draft.batch_messages }} 条，达到 {{ draft.batch_chars }} 字或空闲
                      {{ idleLabel(Number(draft.idle_seconds)) }} 也会处理。从首条消息起最长等待
                      {{ idleLabel(Number(draft.max_window_seconds || draft.idle_seconds)) }}，每窗最多归纳
                      {{ draft.extract_limit }} 条记忆。
                    </p>
                    <p v-else-if="key === 'batch_messages'">
                      恢复窗口整理后，以下消息数量和等待时间限制才会生效。
                    </p>
                  </div>
                  <SettingField
                    :name="key"
                    :settings="data"
                    :draft="draft"
                    :advanced="!!query && data.groups.some((group) => group.advanced.includes(key))"
                    v-model="draft[key]"
                    @preview="previewPrompt"
                  />
                </template>
              </div>
              <details
                class="fold"
                v-if="g.advanced.length"
                :open="advanced"
                @toggle="advanced = ($event.target as HTMLDetailsElement).open"
              >
                <summary>
                  <ChevronRight /> 高级参数 <small>{{ g.advanced.length }} 项</small
                  ><i
                    v-if="g.advanced.some((k) => different.has(k))"
                    class="dot accent"
                    title="高级参数有未保存的修改"
                  ></i>
                </summary>
                <SettingField
                  v-for="key of g.advanced"
                  :draft="draft"
                  :name="key"
                  :settings="data"
                  v-model="draft[key]"
                  @preview="previewPrompt"
                  :key="key"
                />
              </details>
              <CapturePolicy
                v-if="!query && ['models', 'capture', 'retrieval'].includes(g.key)"
                :settings="data"
                :draft="normalizedDraft"
                @locate="focusField"
              />
            </section>
            <State v-if="!matching.length" class="panel" title="没有匹配的设置"
              ><UiButton class="link" @click="query = ''">清除搜索</UiButton></State
            >
          </div>
        </div>
        <footer class="file-actions row between wrap">
          <div class="row wrap tight">
            <UiButton type="button" class="btn small ghost" @click="fileInput?.click()"
              ><ArrowUpFromLine />导入配置</UiButton
            >
            <UiInput type="file" hidden accept=".json" ref="fileInput" @change="importConfig" />
            <UiButton type="button" class="btn small ghost" @click="exportConfig"
              ><ArrowDownToLine />导出配置</UiButton
            >
            <UiButton type="button" class="btn small ghost" @click="reset"><RotateCcw />恢复默认</UiButton>
          </div>
          <div v-if="!dirty" class="row status">
            <span><CircleCheck />当前设置已生效</span>
            <UiButton class="btn" disabled><Eye />检查并保存</UiButton>
          </div>
        </footer>
        <div class="panel tools pending" v-if="dirty">
          <span class="changes" aria-live="polite"><Pencil />已改动 {{ changedKeys.length }} 项</span>
          <UiButton class="link" @click="undo" :disabled="mutation"><Undo2 />撤销</UiButton>
          <UiButton class="btn primary" :disabled="mutation" @click="review"><Eye />检查并保存</UiButton>
        </div>
      </template>
      <DialogFrame
        v-if="preview"
        :title="preview.title + ' · 提示词预览'"
        wide
        @close="preview = undefined"
      >
        <p class="hint">
          虚构示例 · 未调用模型 · 约 {{ preview.estimated_tokens }} Token · {{ preview.counter }} 估算
        </p>
        <pre class="preview-text inset">{{ preview.text }}</pre>
        <template #footer>
          <UiButton type="button" class="btn primary" @click="preview = undefined">返回编辑</UiButton>
        </template>
      </DialogFrame>
      <DialogFrame
        v-if="reviewing"
        wide
        :title="'检查 ' + changedKeys.length + ' 项修改'"
        :busy="mutation"
        @close="reviewing = false"
      >
        <div class="notice warning" v-if="warnings.length">
          <TriangleAlert />
          <div>
            <p v-for="warning in warnings" :key="warning">{{ warning }}</p>
          </div>
        </div>
        <div class="diff" v-for="k in changedKeys" :key="k">
          <UiButton
            class="diff-link"
            :disabled="mutation"
            :aria-label="'返回调整' + data.schema[k].description"
            @click="focusField(k)"
          >
            <strong>{{ data.schema[k].description }}</strong><Pencil />
          </UiButton>
          <div class="values">
            <div>
              <b>修改前</b><small>{{ displayValue(data.values[k], data.schema[k]) }}</small>
            </div>
            <ArrowRight />
            <div>
              <b>保存后</b><span>{{ displayValue(normalizedDraft[k], data.schema[k]) }}</span>
            </div>
          </div>
        </div>
        <CapturePolicy
          v-if="
            changedKeys.some(
              (k) =>
                [
                  'full_capture',
                  'auto_capture',
                  'capture_whitelist_enabled',
                  'use_llm',
                  'instant_llm',
                  'capture_replies',
                  'extract_detail',
                  'mode',
                  'max_tokens',
                  'image_captions',
                  'capture_sessions',
                  'rerank',
                  'deep_llm',
                ].includes(k) || k.endsWith('_provider'),
            )
          "
          :settings="data"
          :draft="normalizedDraft"
          @locate="focusField"
        />
        <template #footer>
          <UiButton class="btn" type="button" :disabled="mutation" @click="reviewing = false">
            返回编辑
          </UiButton>
          <UiButton class="btn primary" type="button" :disabled="mutation" @click="save">
            <Save />确认保存
          </UiButton>
        </template>
      </DialogFrame>
    </template>
  </div>
</template>
<style scoped>
.studio {
  --columns: clamp(200px, 16vw, 228px);
  --studio-gap: clamp(14px, 1.5vw, 22px);
}
.settings {
  grid-template-columns: var(--columns) minmax(0, 1fr);
  align-items: start;
  gap: var(--studio-gap);
}
.sticky {
  display: grid;
  gap: 14px;
  position: sticky;
  top: calc(var(--top) + 20px);
  padding: 15px;
  min-width: 0;
}
.search input[type='search'] {
  border-radius: 16px;
  background: var(--subtle);
  border-color: var(--line);
  height: 40px;
  font-size: 13px;
}
.search input:focus {
  background: var(--surface);
  border-color: var(--berry);
}
.search.filled input {
  padding-right: 36px;
}
.clear {
  display: grid;
  place-items: center;
  position: absolute;
  right: 5px;
  top: 50%;
  transform: translateY(-50%);
  width: 30px;
  height: 30px;
  border-radius: 50%;
  color: var(--muted);
}
.clear:hover {
  background: var(--hover);
}
.clear svg {
  width: 16px;
  height: 16px;
}
.groups {
  overflow: auto;
  scrollbar-width: thin;
  max-height: calc(100dvh - var(--top) - 122px);
  --paint: var(--tint);
  --rail-shadow: none;
  display: flex;
  flex-direction: column;
  gap: 5px;
}
.groups button {
  width: 100%;
  flex: none;
  text-align: left;
  color: var(--muted);
  font-weight: 530;
  padding: 9px 12px;
  min-height: 42px;
  border-radius: 999px;
  gap: 9px;
  line-height: 1.4;
}
.groups button:hover {
  background: var(--hover);
  color: var(--brand);
}
.groups button[aria-pressed='true'] {
  background: var(--tint);
  color: var(--primary);
  font-weight: 640;
}
.groups[data-marked] button[aria-pressed='true'] {
  background: transparent;
}
.groups button:focus-visible {
  outline-offset: -2px;
}
.groups .lucide:last-child {
  width: 14px;
  height: 14px;
}
.groups small {
  font-size: 12px;
  text-align: center;
  min-width: 14px;
}
.groups .match {
  font-weight: 650;
  color: var(--brand);
}
.compact-groups {
  display: none;
}
.panels {
  gap: var(--studio-gap);
}
.results {
  font-size: 14px;
  color: var(--muted);
  padding: 0 5px;
}
.config {
  --pad: clamp(18px, 1.7vw, 24px);
  scroll-margin-top: 4px;
  animation: ui-arrive 0.28s var(--ease-smooth);
  padding-top: 20px;
}
.config .panel-head {
  border-bottom: 1px solid var(--line);
  padding-bottom: 14px;
}
.heading-icon {
  display: inline-grid;
  place-items: center;
  flex: none;
  width: 34px;
  height: 34px;
  border-radius: 12px;
  color: var(--primary);
  background: var(--tint);
}
.panel-head h2 {
  font-size: 18px;
  gap: 10px;
}
.panel-head .edited {
  color: var(--primary);
  background: var(--tint);
  padding: 4px 10px;
  border-radius: 999px;
}
.config .panel-head + * {
  margin-top: 0;
}
.config .annotation,
.config .policy-notice {
  margin-top: 15px;
}
.annotation,
.subhead p {
  font-size: 13px;
  line-height: 1.7;
  color: var(--muted);
}
.annotation p + p {
  margin-top: 4px;
}
.subhead {
  border-top: 1px solid var(--line);
  padding-top: 16px;
  display: grid;
  gap: 8px;
}
.subhead h3 {
  display: flex;
  align-items: center;
  gap: 7px;
  color: var(--brand);
  font-size: 15px;
}
.subhead h3::before {
  content: '';
  width: 4px;
  height: 14px;
  background: var(--berry);
  border-radius: 999px;
}
details.fold {
  padding-top: 6px;
}
details.fold summary {
  display: flex;
  gap: 6px;
  width: fit-content;
  align-items: center;
  color: var(--brand);
  min-height: 38px;
  list-style: none;
  font-size: 13px;
  font-weight: 600;
}
.fold summary small {
  margin-left: 0;
}
.fold summary::-webkit-details-marker {
  display: none;
}
.fold summary svg {
  width: 15px;
  height: 15px;
  transition: rotate 0.28s var(--ease-smooth);
}
.fold[open] summary svg {
  rotate: 90deg;
}
.fold[open] summary {
  margin-bottom: 0;
}
@supports (interpolate-size: allow-keywords) {
  .fold {
    interpolate-size: allow-keywords;
  }
  .fold::details-content {
    height: 0;
    overflow: clip;
    transition:
      height 0.34s var(--ease-smooth),
      content-visibility 0.34s allow-discrete;
  }
  .fold[open]::details-content {
    height: auto;
  }
}
.config > .policy {
  margin-top: 10px;
}
.file-actions {
  margin-left: calc(var(--columns) + var(--studio-gap));
  gap: 10px;
  padding: 0 2px;
}
.file-actions .btn.small {
  color: var(--muted);
  padding-inline: 10px;
}
.file-actions .btn.small:hover {
  color: var(--brand);
}
.status span {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  color: var(--teal);
}
.status span svg {
  width: 16px;
  height: 16px;
}
.tools.pending {
  position: sticky;
  bottom: max(14px, env(safe-area-inset-bottom));
  z-index: 9;
  align-self: center;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 18px;
  width: fit-content;
  max-width: 100%;
  padding: 9px 10px 9px 20px;
  border-radius: 999px;
  border: 1px solid color-mix(in srgb, var(--berry) 45%, var(--line));
  box-shadow: var(--raised);
  animation: ui-arrive 0.42s var(--ease-spring);
}
.tools .link {
  min-height: 38px;
}
.tools .btn.primary {
  border-radius: 999px;
  min-height: 42px;
  padding-inline: 19px;
}
.changes {
  display: flex;
  align-items: center;
  gap: 7px;
  font-weight: 620;
  color: var(--brand);
  white-space: nowrap;
}
.changes svg {
  width: 15px;
  height: 15px;
}
.diff {
  display: grid;
  gap: 8px;
}
.diff-link {
  display: flex;
  gap: 6px;
  align-items: center;
  justify-content: flex-start;
  width: fit-content;
  min-height: 30px;
  max-width: 100%;
  text-align: left;
}
.diff-link:hover,
.diff-link svg {
  color: var(--primary);
}
.diff-link svg {
  width: 14px;
  height: 14px;
}
.values {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto minmax(0, 1fr);
  gap: 10px;
  align-items: stretch;
}
.values > div {
  background: var(--subtle);
  border-radius: 14px;
  min-width: 0;
  padding: 12px 14px;
  display: grid;
  align-content: start;
  gap: 4px;
}
.values > div:last-child {
  background: var(--tint);
}
.values small,
.values span {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  font-size: 13px;
}
.values b {
  font-size: 12px;
  color: var(--muted);
  font-weight: 540;
}
.values svg {
  color: var(--primary);
  align-self: center;
}
.values > div:last-child b {
  color: var(--primary);
}
.preview-text {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  font-size: 13px;
  font-family: inherit;
  line-height: 1.75;
  margin: 15px 0 0;
}
@media (max-width: 1050px) {
  .studio {
    --columns: 193px;
  }
  .sticky {
    padding: 12px;
  }
  .groups button {
    gap: 6px;
    padding: 9px 10px;
    font-size: 13px;
  }
  .groups button .lucide:first-child {
    width: 16px;
    height: 16px;
  }
  .file-actions .btn.small {
    padding-inline: 6px;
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
    min-width: 0;
  }
  .sticky {
    grid-template-columns: minmax(0, 1fr) minmax(124px, 41%);
    align-items: center;
    top: calc(var(--top) + 5px);
    gap: 8px;
    padding: 8px;
    z-index: 5;
    border-radius: 20px;
    box-shadow: var(--ui-pop);
  }
  .sticky .search input[type='search'] {
    min-height: 41px;
  }
  .compact-groups :deep(.choice) {
    background: var(--tint);
    border-color: transparent;
    color: var(--primary);
    border-radius: 16px;
    font-weight: 620;
    font-size: 13px;
  }
  .panels {
    scroll-margin-top: 56px;
  }
  .file-actions {
    margin-left: 0;
  }
}
@media (max-width: 560px) {
  .config {
    padding: 16px;
  }
  .tools.pending {
    gap: 13px;
    padding: 7px 8px 7px 14px;
    font-size: 13px;
  }
  .tools .link {
    gap: 4px;
  }
  .tools .btn.primary {
    padding-inline: 13px;
    min-height: 39px;
  }
  .file-actions,
  .file-actions .row {
    justify-content: center;
  }
  .file-actions .row {
    gap: 4px;
  }
  .file-actions .btn.small {
    padding-inline: 8px;
  }
  .panel-head .heading-icon {
    width: 31px;
    height: 31px;
  }
  .panel-head h2 {
    font-size: 17px;
  }
  .values {
    grid-template-columns: minmax(0, 1fr);
    gap: 5px;
  }
  .values svg {
    display: none;
  }
}
@media (max-width: 680px) {
  .studio .page-head > .segment {
    width: 100%;
    justify-content: space-between;
  }
  .studio .page-head > .segment button {
    flex: 1 1 auto;
    padding-inline: 8px;
    font-size: 13px;
    justify-content: center;
  }
}
@media (max-width: 460px) {
  .studio .page-head {
    gap: 7px;
    align-items: center;
  }
  .studio .page-head h1 {
    font-size: 21px;
    letter-spacing: 0;
  }
  .studio .page-head > .segment button {
    padding-inline: 10px;
    min-height: 34px;
    font-size: 13px;
  }
  .studio .page-head > .segment button svg {
    display: none;
  }
}
@media (max-width: 370px) {
  .studio .page-head h1 {
    font-size: 19px;
  }
  .studio .page-head > .segment button {
    padding-inline: 6px;
    font-size: 12px;
  }
  .changes svg,
  .file-actions .btn.small svg,
  .tools .link svg {
    display: none;
  }
  .tools.pending {
    gap: 10px;
  }
  .tools .btn.primary {
    padding-inline: 11px;
    gap: 5px;
  }
}
.fold.jump::details-content {
  transition: none;
}
@media (prefers-reduced-motion: reduce) {
  .fold::details-content {
    transition: none !important;
  }
}
</style>
