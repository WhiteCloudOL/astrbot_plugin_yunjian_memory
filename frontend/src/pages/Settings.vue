<script setup lang="ts">
import Choice from '../components/Choice.vue'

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
  TextQuote,
  Timer,
  TriangleAlert,
  Wrench,
} from '@lucide/vue'
import { download, explain, post, readJsonFile, useLoad } from '../api'
import { displayValue, invalid, normalized, validateFile } from '../configuration'
import { inputDate } from '../format'
import { modes, type Preset, type Values } from '../types'
import { confirmAction, dirty, refreshing, mutate, mutation, notify, route } from '../workspace'
import CapturePolicy from '../components/CapturePolicy.vue'
import MaintenanceTools from '../components/MaintenanceTools.vue'
import SettingField from '../components/SettingField.vue'
import State from '../components/State.vue'
import DialogFrame from '../components/DialogFrame.vue'

const settings = useLoad((signal) => post('settings', {}, signal), route.value.setting !== 'maintenance')
const data = computed(() => settings.value!)
const draft = ref<Values>({})
const group = ref('models')
const query = ref('')
const advanced = ref(false)
const maintenance = ref(route.value.setting === 'maintenance')
const reviewing = ref(false)
const previewing = ref(false)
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
const presets = {
  light: { name: '轻量', icon: Leaf },
  balanced: { name: '均衡', icon: Cloud },
  deep: { name: '增强', icon: Brain },
}
const presetLookup: Record<string, string> = { ...modes, hybrid: '本地 + 语义', deep: '混合 + 复核' }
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
      const basic = entries.filter((k) => {
        if (term) return true
        if (k === 'shared_recall_mode') return draft.value.shared_recall_restricted
        if (k === 'shared_recall_whitelist' || k === 'shared_recall_blacklist')
          return (
            (draft.value.shared_recall_restricted &&
              k === 'shared_recall_' + draft.value.shared_recall_mode) ||
            invalid(k, normalizedDraft.value[k], data.value)
          )
        return !g.advanced.includes(k)
      })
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
const backgroundSlots = computed(() => Math.max(1, Number(draft.value.model_concurrency) - 1))
const needsEncoder = computed(
  () =>
    draft.value.mode !== 'keyword' &&
    !data.value.models.some(
      (item) => item.type === 'embedding' && item.id === draft.value.embedding_provider,
    ),
)
const sharing = computed(() => {
  const open = '所有人都可在现有检索范围内跨用户、跨群查询'
  if (!draft.value.shared_recall_restricted) return '查询限制已关闭，' + open
  const allow = draft.value.shared_recall_mode === 'whitelist'
  const users = normalizedDraft.value[allow ? 'shared_recall_whitelist' : 'shared_recall_blacklist']
  const count = Array.isArray(users) ? users.length : 0
  if (allow)
    return count
      ? `仅白名单中的 ${count} 位用户可在现有检索范围内共享查询`
      : '共享查询白名单为空，所有人仅能回忆本人在本群或本人私聊中的记忆和参与的事件'
  return count ? `黑名单中的 ${count} 位用户受到共享查询限制` : '共享查询黑名单为空，' + open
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
  if (groups.includes('prompts'))
    messages.push('提示词只对后续请求生效，不会重写已有记忆。在线模型会收到相应提示词，请勿填入密钥')
  if (groups.includes('capture') && draft.value.auto_capture) {
    if (!draft.value.use_llm) messages.push('模型处理暂停，暂存消息仍占用队列，到期后清理')
    else if (draft.value.instant_llm)
      messages.push('即时 LLM 会逐条排队发送新消息，活跃群聊可能显著增加模型费用')
  }
  if (draft.value.auto_capture && draft.value.full_capture && groups.includes('capture'))
    messages.push('未唤醒的群消息也可能被采集')
  if (draft.value.auto_capture && emptyWhitelist.value)
    messages.push('采集白名单已开启且为空，所有自动采集将停止')
  if (changedKeys.value.includes('capture_whitelist_enabled') && !draft.value.capture_whitelist_enabled)
    messages.push('采集白名单将停用，原有准入和拒绝规则继续生效')
  if (changedKeys.value.includes('default_scope'))
    messages.push('新旧普通记忆立即按新范围检索，不改写记忆或重建向量。固定范围和强制隔离仍然生效')
  if (changedKeys.value.some((k) => k.startsWith('shared_recall_'))) messages.push(sharing.value)
  if (changedKeys.value.some((k) => ['trusted_plugins', 'plugin_api_enabled'].includes(k))) {
    const peers = normalizedDraft.value.trusted_plugins as string[]
    const access = peers.length ? `仅允许白名单中的 ${peers.length} 个插件` : '允许所有已启用插件'
    messages.push(
      draft.value.plugin_api_enabled
        ? `${access}调用联动接口。按精确共享来源查询可跳过共享查询名单，仍受私聊披露限制。变更后需重新取得引用和跟进同意`
        : '所有插件联动调用将停用，已有引用与跟进授权将失效',
    )
  }
  if (changedKeys.value.includes('same_user_sessions'))
    messages.push(
      draft.value.same_user_sessions
        ? '同一已验证用户可跨普通私聊会话检索本人记忆'
        : '普通本人记忆回到当前来源会话',
    )
  if (changedKeys.value.some((k) => ['role_life_enabled', 'role_life_plugins'].includes(k)))
    messages.push(
      draft.value.role_life_enabled
        ? '允许配置名单中的已启用插件同步角色生活事实'
        : '暂停角色生活事实同步和召回',
    )
  if (changedKeys.value.includes('commands_enabled'))
    messages.push(
      draft.value.commands_enabled
        ? '仅 AstrBot 管理员可以使用云笺聊天命令'
        : '所有云笺聊天命令将静默关闭，仍可在管理页重新开启',
    )
  if (
    groups.includes('tools') ||
    data.value.groups.some(
      (g) =>
        g.key === 'privacy' &&
        g.keys.some(
          (k) =>
            !k.startsWith('shared_recall_') &&
            !['default_scope', 'commands_enabled'].includes(k) &&
            changedKeys.value.includes(k),
        ),
    )
  )
    messages.push('访问范围或工具权限将变化，请核对允许的身份与授权对象')
  if (groups.includes('retention') || groups.includes('forgetting'))
    messages.push('缩短保留期可能在下一轮维护时清理暂存消息、来源标识、摘要或备份')
  if (groups.some((g) => ['models', 'retrieval', 'limits'].includes(g)))
    messages.push('调整模型和检索参数可能增加模型调用费用或触发索引重建')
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
watch(refreshing, async () => {
  if (maintenance.value) return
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
  row?.querySelector<HTMLElement>("input,[role='combobox'],textarea")?.focus({ preventScroll: true })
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
      data.value.schema[k].type === 'list' ||
      data.value.groups.some(
        (g) => ['privacy', 'tools', 'models', 'retention'].includes(g.key) && g.keys.includes(k),
      )
    )
      continue
    draft.value[k] = structuredClone(v)
  }
  notify(
    changedKeys.value.length
      ? presets[key].name + '预设已写入草稿。请检查修改后保存'
      : '当前配置已符合所选预设',
  )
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
  try {
    const values = validateFile(await readJsonFile(file, 1024 * 1024), data.value)
    if (
      dirty.value &&
      !(await confirmAction('替换当前草稿？', '导入的设置将替换所有未保存的修改', '替换草稿', true))
    )
      return
    draft.value = values
    if (changedKeys.value.length) review()
    else notify('文件与当前设置一致')
  } catch (e) {
    notify(explain(e), true)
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
  if (previewing.value) return
  previewing.value = true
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
    const result = await post('preview_prompt', { field, values })
    preview.value = { title: data.value.schema[field].description, ...result }
  } catch (err) {
    notify(explain(err), true)
  } finally {
    previewing.value = false
  }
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
    notify('设置已保存并生效')
  })
}
async function toggle(value: boolean) {
  if (
    value &&
    dirty.value &&
    !(await confirmAction('先放弃未保存的设置？', '维护操作需要使用已生效的配置', '放弃修改', true))
  )
    return
  if (value && dirty.value) draft.value = structuredClone(data.value.values)
  maintenance.value = value
  if (!value && !settings.value && !settings.busy) await settings.run()
}
</script>
<template>
  <div class="page" :inert="settings.busy && !!settings.value && !maintenance">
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
          <p class="hint">轻量和均衡都结合本地与语义检索。轻量减少整理次数和注入量，增强按需复核</p>
          <button v-if="needsEncoder" class="link" type="button" @click="focusField('embedding_provider')">
            当前仅本地检索 · 选择向量模型
          </button>
          <details class="preset-info">
            <summary>预设会修改哪些设置？</summary>
            <p class="hint">
              三档都会调整整理窗口和检索预算，开启全量记忆，关闭采集白名单开关和即时
              LLM，保留名单内容、模型、提示词、访问规则和保留期
            </p>
            <p class="hint">
              向量模型会接收记忆摘要和检索问题，建库与查询可能产生费用。保存前可预览每项修改
            </p>
          </details>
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
              ><small>每窗 {{ data.presets[key].batch_messages }} 条</small>
              <small>{{ presetLookup[String(data.presets[key].mode)] }}</small></span
            >
            <Check v-if="currentPreset === key" />
          </button>
        </div>
      </section>
      <aside
        v-if="draft.full_capture || emptyWhitelist || !draft.auto_capture"
        class="notice warning policy-notice"
      >
        <TriangleAlert />
        <div>
          <p v-if="!draft.auto_capture">自动采集已关闭，手动记住与召回仍可用</p>
          <p v-if="emptyWhitelist">采集白名单已开启且为空，不会自动采集任何会话</p>
          <p v-if="draft.full_capture">全量记忆开启时，未唤醒的群消息也可能被采集</p>
        </div>
        <button v-if="dirty" type="button" class="link" @click="review">
          预览 {{ changedKeys.length }} 项修改
        </button>
      </aside>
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
          <div class="compact-groups">
            <Choice
              aria-label="设置分组"
              :model-value="query ? '' : group"
              placeholder="搜索结果"
              @change="changeGroup"
              :options="data.groups.map((g) => ({ value: g.key, label: g.title }))"
            />
          </div>
        </aside>
        <div class="stack">
          <section v-for="g in matching" :key="g.key" class="panel config">
            <header class="panel-head">
              <h2><component :is="icons[g.key] || Settings2" />{{ g.title }}</h2>
              <small v-if="g.key === 'models'" class="muted"
                >自动入库需要可用的对话模型，可复用 AstrBot 已配置的服务。无需安装本地推理引擎</small
              >
            </header>
            <p class="hint" v-if="g.key === 'privacy'">{{ sharing }}</p>
            <p class="hint" v-if="g.key === 'capture'">
              全量记忆决定采集范围，白名单按会话筛选。自动入库由 LLM 判断，手动记住直接保存
            </p>
            <p class="notice warning" v-if="g.key === 'capture' && draft.auto_capture && !draft.use_llm">
              <TriangleAlert />自动模型处理已暂停，队列满后将拒收新消息，过期消息会被清理
            </p>
            <p
              class="notice warning"
              v-else-if="g.key === 'capture' && draft.auto_capture && draft.instant_llm"
            >
              <TriangleAlert />即时 LLM 会逐条排队。活跃群聊建议关闭此项，以合并请求并保留上下文
            </p>
            <p class="hint" v-else-if="g.key === 'capture' && draft.auto_capture">
              窗口 LLM · 每批最多 {{ draft.batch_messages }} 条，达到 {{ draft.batch_chars }} 字或空闲
              {{ idleLabel(Number(draft.idle_seconds)) }} 也会处理。从首条消息起最长等待
              {{ idleLabel(Number(draft.max_window_seconds || draft.idle_seconds)) }}，每窗最多归纳
              {{ draft.extract_limit }} 条记忆
            </p>
            <p class="hint" v-if="g.key === 'limits'">
              后台共用 {{ backgroundSlots }} 个模型请求名额，提取最多同时处理
              {{ Math.min(Number(draft.extract_concurrency), backgroundSlots) }} 批，向量索引最多同时处理
              {{ Math.min(Number(draft.vector_concurrency), backgroundSlots) }} 批。提取请求至少间隔
              {{ draft.extract_interval_ms }} 毫秒。提取失败后最多自动重试 {{ draft.extract_retries }} 次。
              模型总并发大于 1 时为聊天保留一个名额
            </p>
            <p class="hint" v-if="g.key === 'prompts'">
              可调整取舍和表达方式。同一话题可以合并为一条或几条记忆。会话、用户和群聊由插件根据消息来源确定。预览使用虚构示例，不发起模型请求
            </p>
            <p class="notice warning" v-if="g.key === 'prompts' && (!draft.use_llm || !draft.auto_capture)">
              <TriangleAlert />当前不会调用提取模型，提取和摘要提示词可先保存备用
            </p>
            <div>
              <SettingField
                v-for="key of g.basic"
                :name="key"
                :settings="data"
                v-model="draft[key]"
                @preview="previewPrompt"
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
                @preview="previewPrompt"
                :key="key"
              />
            </details>
            <CapturePolicy
              v-if="!query && (g.key === 'models' || g.key === 'capture')"
              :settings="data"
              :draft="draft"
            />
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
          <button type="button" class="btn primary" @click="preview = undefined">返回编辑</button>
        </template>
      </DialogFrame>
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
          <small class="muted">{{ displayValue(data.values[k], data.schema[k]) }}</small>
          <span>{{ displayValue(normalizedDraft[k], data.schema[k]) }}</span>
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
                  'rerank',
                  'deep_llm',
                ].includes(k) || k.endsWith('_provider'),
            )
          "
          :settings="data"
          :draft="draft"
        />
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
.policy-notice {
  align-items: center;
  flex-wrap: wrap;
}
.policy-notice div {
  flex: 1;
  min-width: 160px;
}
.policy-notice button {
  margin-left: auto;
}
.presets {
  display: grid;
  grid-template-columns: minmax(255px, 1fr) minmax(500px, 1.6fr);
  align-items: center;
  gap: 22px;
}
.intro h2 {
  margin-bottom: 8px;
}
.preset-info {
  margin-top: 6px;
  font-size: 12px;
  color: var(--primary);
}
.preset-info summary {
  cursor: pointer;
  width: fit-content;
}
.preset-info p {
  margin-top: 6px;
}
.choices {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 10px;
}
.choices button {
  position: relative;
  background: var(--subtle);
  border: 1px solid transparent;
  border-radius: 14px;
  padding: 16px 13px;
  text-align: left;
  gap: 10px;
}
.choices .lucide:last-child {
  position: absolute;
  top: 9px;
  right: 9px;
  width: 16px;
  height: 16px;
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
  overflow-wrap: anywhere;
  white-space: pre-wrap;
}
.preview-text {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  font-size: 13px;
  font-family: inherit;
  line-height: 1.75;
  margin: 15px 0 0;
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
    gap: 6px;
    text-align: center;
    padding: 10px 2px;
  }
  .choices small {
    font-size: 11px;
  }
  .choices .lucide:last-child {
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
