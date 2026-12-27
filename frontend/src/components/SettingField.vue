<script lang="ts">
const descriptions: Record<string, string> = {
  extract_provider: '从对话中整理经历、偏好和约定。默认跟随会话模型。',
  embedding_provider: '按意思查找记忆，换一种说法也能找到。',
  rerank_provider: '按与当前问题的相关度，重新排列候选记忆。',
  deep_provider: '按需复核复杂回忆，默认复用提取模型。',
  capture_sessions: '可直接从最近的会话选择，或添加完整的会话标识。',
  trusted_plugins: '按插件注册名添加。名单为空时，所有已启用插件都能联动。',
  full_capture: '关闭后只采集进入模型请求的消息。',
  extract_detail: '精简侧重经过和结论，日常保留相处细节，细致会多关注人物和反馈。',
  default_scope:
    '人格可跨用户和会话，用户可跨群查找本人的经历，会话限定当前来源。三者都可访问本群公共记忆。',
  mode: '本地关键词用全文与属性查找，语义优先使用向量，自动选择会按需使用向量。混合检索融合两者，深度回忆还可复核候选。',
  activity_log:
    '标准模式记录写入和召回，详细模式增加候选数与预算，调试模式还记录排队、模型调用和检索阶段。',
}
</script>
<script setup lang="ts">
import NumberTuner from './NumberTuner.vue'
import ListEditor from './ListEditor.vue'
import Choice from '../components/Choice.vue'
import { isQQ, qqName } from '../qq'
import { computed, ref, useId } from 'vue'
import { Eye, Plus, RotateCcw, Undo2 } from '@lucide/vue'
import { displayValue, invalid, normalized } from '../configuration'
import { compact, memoryOwner } from '../format'
import {
  modes,
  scopes,
  providerSlots,
  type Identity,
  type Settings,
  type Value,
  type Values,
} from '../types'
import { overview } from '../workspace'

const props = defineProps<{ name: string; settings: Settings; draft: Values; advanced?: boolean }>()
const emit = defineEmits<{ preview: [key: string] }>()
const v = defineModel<Value>({ required: true })

const input = useId()
const field = computed(() => props.settings.schema[props.name])
const title = computed(() => field.value.description)
const help = computed(() =>
  props.name === 'full_capture' && v.value
    ? '全量记忆开启时，未唤醒的群消息也参与采集。'
    : (descriptions[props.name] ?? field.value.hint),
)
const modelField = computed(() => field.value._special?.startsWith('select_provider'))
const note = computed(() => {
  const d = props.draft
  switch (props.name) {
    case 'capture_sessions':
      return !d.capture_whitelist_enabled ? '白名单未启用，已添加的会话仍会保留。' : ''
    case 'trusted_plugins':
      return !d.plugin_api_enabled ? '联动已关闭，名单仍会保留。' : ''
    case 'embedding_provider':
      return !v.value && d.mode !== 'keyword' ? '未选择向量模型，当前使用本地检索。' : ''
    case 'rerank_provider':
      return v.value && !d.rerank
        ? '要使用此模型，请在「召回与上下文」开启候选重排序。'
        : !v.value && d.rerank
          ? '候选重排序已开启，需先选择模型。'
          : ''
    case 'deep_provider':
      return v.value && !d.deep_llm ? '要使用此模型，请在「召回与上下文」开启深度校验。' : ''
    case 'rerank':
      return v.value && !d.rerank_provider ? '请先在「模型选择」指定重排序模型。' : ''
    default:
      return ''
  }
})
const nonDefault = computed(
  () => JSON.stringify(normalized(field.value, v.value)) !== JSON.stringify(field.value.default),
)
function restore(defaults: boolean) {
  const value = defaults ? field.value.default : props.settings.values[props.name]
  v.value = Array.isArray(value) ? [...value] : value
}
const limits = computed(() => props.settings.bounds[props.name])
const changed = computed(
  () =>
    JSON.stringify(normalized(field.value, v.value)) !== JSON.stringify(props.settings.values[props.name]),
)
const issue = computed(() => invalid(props.name, normalized(field.value, v.value), props.settings))
const models = computed(() => {
  const type =
    field.value._special === 'select_provider_embedding'
      ? 'embedding'
      : field.value._special === 'select_provider_rerank'
        ? 'rerank'
        : 'llm'
  return props.settings.models.filter((m) => m.type === type)
})
const options: Record<string, string> = { ...modes, ...scopes }
const textValue = computed({ get: () => String(v.value), set: (value: string) => (v.value = value) })
const lists = computed({
  get: () => (Array.isArray(v.value) ? v.value.join('\n') : ''),
  set: (value: string) => (v.value = value.split(/\r?\n/)),
})
const entry = ref('')
const pluginList = computed(() => props.name === 'trusted_plugins')
const userList = computed(() => ['allow_users', 'deny_users'].includes(props.name))
const groupList = computed(() => ['allow_groups', 'deny_groups'].includes(props.name))
const userOptions = computed(() => {
  const users = new Map<string, Identity>()
  for (const identity of overview.value?.identities ?? []) {
    const id = groupList.value ? identity.group_id : identity.user_id
    if (id && !users.has(id)) users.set(id, identity)
  }
  return [...users].map(([value, identity]) => ({
    value,
    label: qqName(identity, groupList.value),
    group: groupList.value,
    hint: [identity.platform_id, value].join(' · '),
    identity,
  }))
})
const sessionChoices = computed(() =>
  [
    ...new Set([
      ...props.settings.sessions,
      ...(overview.value?.identities.map((item) => item.source_session_id) ?? []),
    ]),
  ].filter((s) => /^[^:\s]+:(?:GroupMessage|FriendMessage):.+$/.test(s)),
)
const sessionOptions = computed(() => {
  const known = new Map<string, Identity>()
  for (const item of overview.value?.identities ?? [])
    if (isQQ(item) && !known.has(item.source_session_id)) known.set(item.source_session_id, item)
  return sessionChoices.value.map((value) => {
    const identity = known.get(value)
    const group = value.includes(':GroupMessage:')
    const label = identity ? qqName(identity, group) : ''
    return {
      value,
      label: (group ? '群聊 · ' : '私聊 · ') + (label || value),
      hint: label ? value : '',
      identity,
      group,
    }
  })
})
function addEntry() {
  if (!entry.value) return
  lists.value = [
    ...new Set([
      ...lists.value
        .split('\n')
        .map((s) => s.trim())
        .filter(Boolean),
      entry.value,
    ]),
  ].join('\n')
  entry.value = ''
}
const tag = ref(-1)
const recipient = ref(-1)
function pickRule() {
  const all = overview.value?.identities
  if (!all || !all[tag.value] || (props.name === 'custom_rules' && !all[recipient.value])) return
  const principal = (i: Identity) => [
    i.platform_id,
    i.adapter_id,
    i.bot_id,
    i.persona_id,
    i.user_id,
    i.group_id,
  ]
  const source = principal(all[tag.value])
  const rule = { from: source, to: principal(all[recipient.value]) }
  lists.value = [...new Set([...lists.value.split('\n').filter(Boolean), JSON.stringify(rule)])].join('\n')
  tag.value = -1
  recipient.value = -1
}
function optionLabel(i: Identity) {
  return [i.platform_id, i.adapter_id, i.bot_id, memoryOwner(i)].join(' · ')
}
</script>
<template>
  <div
    class="setting-row"
    :class="{
      flag: field.type === 'bool',
      typed: field.type === 'text',
      tuning: !!limits,
      wide: field.type === 'list' || field.type === 'text',
    }"
    :data-setting="name"
  >
    <div class="label">
      <div class="row tight wrap setting-title">
        <label :for="input" :title="field.hint"
          >{{ title }} <span class="dot accent" v-if="changed" title="未保存"></span
        ></label>
        <small v-if="advanced" class="advanced-mark">高级</small>
        <UiButton
          type="button"
          class="icon-btn ghost reset-field"
          v-if="nonDefault"
          :aria-label="'将' + title + '重置为默认值'"
          title="重置为默认值"
          @click="restore(true)"
        >
          <RotateCcw />
        </UiButton>
        <UiButton
          v-if="changed"
          type="button"
          class="icon-btn ghost reset-field"
          :aria-label="'撤销' + title + '的修改'"
          title="撤销这项修改，回到已保存的值"
          @click="restore(false)"
        >
          <Undo2 />
        </UiButton>
        <UiButton
          class="btn small ghost preview"
          v-if="field.type === 'text'"
          type="button"
          :disabled="!!issue"
          :aria-label="'预览' + title + '提示词'"
          @click="emit('preview', name)"
        >
          <Eye />预览
        </UiButton>
      </div>
      <p v-if="help" class="hint" :class="{ reminder: name === 'full_capture' && v }" :id="input + '-hint'">
        {{ help }}
      </p>
      <p v-if="note" class="note">{{ note }}</p>
      <small class="soft" v-if="!modelField && !['bool', 'text', 'list'].includes(field.type)"
        >默认
        {{
          compact(
            field.labels?.[field.options?.indexOf(String(field.default)) ?? -1] ??
              options[String(field.default)] ??
              displayValue(field.default),
            80,
          )
        }}{{ limits ? ' · 范围 ' + limits[0] + ' 至 ' + limits[1] : '' }}</small
      >
    </div>
    <div class="control stack tight">
      <div class="row tight">
        <UiInput
          v-if="field.type === 'bool'"
          :id="input"
          type="checkbox"
          role="switch"
          v-model="v"
          :aria-describedby="help ? input + '-hint' : undefined"
        />
        <NumberTuner
          v-else-if="field.type === 'int' || field.type === 'float'"
          :input="input"
          v-model="v"
          :name="name"
          :field="field"
          :limits="limits"
          :issue="issue"
          :paused="
            name === 'batch_messages' && (!draft.auto_capture || !draft.use_llm || !!draft.instant_llm)
          "
        />
        <Choice
          v-else-if="field._special?.startsWith('select_provider')"
          :id="input"
          v-model="v"
          :options="[
            { value: '', label: providerSlots[name as keyof typeof providerSlots].fallback },
            ...(typeof v === 'string' && v && !models.some((m) => m.id === v)
              ? [{ value: v, label: v + '（不可用）' }]
              : []),
            ...models.map((m) => ({
              value: m.id,
              label: m.id + (m.model && m.model !== m.id ? ' · ' + m.model : ''),
            })),
          ]"
        />
        <div
          v-else-if="name === 'extract_detail' && field.options"
          class="segment"
          v-rail
          role="group"
          :aria-label="title"
        >
          <UiButton
            v-for="(item, i) of field.options"
            :id="i === 0 ? input : undefined"
            :key="item"
            :aria-pressed="v === item"
            @click="v = item"
            >{{ field.labels?.[i] ?? item }}</UiButton
          >
        </div>
        <Choice
          v-else-if="field.options && field.type !== 'list'"
          :id="input"
          v-model="v"
          :options="
            field.options.map((o, i) => ({ value: o, label: field.labels?.[i] ?? options[o] ?? o }))
          "
        />
        <ListEditor
          v-else-if="field.type === 'list'"
          v-model="lists"
          :input="input"
          :name="name"
          :title="title"
          :invalid="!!issue"
          :empty="pluginList ? '留空允许全部已启用插件' : '还没有添加内容'"
        />
        <UiTextarea
          v-else-if="field.type === 'text'"
          :id="input"
          v-model="textValue"
          :rows="name === 'prompt_extract' ? 6 : 3"
          spellcheck="false"
          class="prompt-input"
          :placeholder="String(field.default)"
          :aria-describedby="input + '-hint'"
          :aria-invalid="!!issue"
        />
        <UiInput
          v-else
          :id="input"
          type="text"
          v-model="v"
          maxlength="256"
          autocomplete="off"
          :aria-invalid="!!issue"
        />
      </div>
      <div v-if="field.type === 'text'" class="row between wrap counter">
        <small>{{ nonDefault ? '已自定义' : '使用默认提示词' }} · 留空恢复默认</small>
        <small :class="{ danger: !!issue }">{{ [...textValue].length }} / {{ field._max_chars }} 字</small>
      </div>
      <div
        class="rule-builder input-line"
        v-if="
          pluginList || userList || groupList || name === 'capture_sessions' || name === 'isolated_sessions'
        "
      >
        <Choice
          v-model="entry"
          :aria-label="
            pluginList
              ? '选择受信任插件'
              : '选择' + field.description + (userList || groupList ? '' : '会话')
          "
          :placeholder="
            pluginList
              ? '搜索已启用的插件'
              : userList
                ? '从最近的用户中选择'
                : groupList
                  ? '从最近的群聊中选择'
                  : '从最近的会话中选择'
          "
          searchable
          :options="pluginList ? settings.plugins : userList || groupList ? userOptions : sessionOptions"
        />
        <UiButton type="button" class="btn" :disabled="!entry" @click="addEntry"><Plus />加入</UiButton>
      </div>
      <div v-if="name === 'custom_rules' && overview?.identities.length" class="rule-builder input-line">
        <Choice
          v-model="tag"
          aria-label="选择共享来源"
          :options="[
            { value: -1, label: '选择已有来源', disabled: true },
            ...overview.identities.map((i, n) => ({
              value: n,
              label: optionLabel(i),
              identity: i,
              hint: i.user_id,
            })),
          ]"
        />
        <Choice
          v-model="recipient"
          aria-label="选择授权对象"
          :options="[
            { value: -1, label: '选择授权对象', disabled: true },
            ...overview.identities.map((i, n) => ({
              value: n,
              label: optionLabel(i),
              identity: i,
              hint: i.user_id,
            })),
          ]"
        />
        <UiButton type="button" class="btn" :disabled="tag < 0 || recipient < 0" @click="pickRule">
          <Plus />加入
        </UiButton>
      </div>
      <small class="danger" role="alert" v-if="issue">{{ issue }}</small>
      <small
        class="warning"
        v-if="field._special?.startsWith('select_provider') && v && !models.some((m) => m.id === v)"
        >此实例当前不可用，请核对 AstrBot 的模型配置</small
      >
    </div>
  </div>
</template>
<style scoped>
.setting-row {
  display: grid;
  grid-template-columns: minmax(0, 1.19fr) minmax(190px, 1fr);
  align-items: center;
  gap: clamp(16px, 2vw, 30px);
  padding: 14px 0;
  scroll-margin-block: 24px 100px;
}
.setting-row + .setting-row {
  border-top: 1px solid var(--line);
}
.setting-row.flag {
  grid-template-columns: minmax(0, 1fr) auto;
}
.setting-row.tuning {
  grid-template-columns: minmax(0, 1fr) minmax(205px, 1.1fr);
  gap: 24px;
  padding-block: 17px;
}
.setting-title {
  min-height: 26px;
  gap: 5px;
}
.setting-title .reset-field {
  width: 27px;
  height: 27px;
  flex: none;
  color: var(--muted);
}
.setting-title .reset-field:hover,
.setting-title .reset-field:focus-visible {
  color: var(--primary);
}
.setting-title .reset-field svg {
  width: 15px;
  height: 15px;
}
.setting-title .advanced-mark {
  font-size: 11px;
  color: var(--lilac);
  background: var(--lilac-bg);
  padding: 2px 7px;
  border-radius: 999px;
}
.label {
  min-width: 0;
}
.label label {
  font-weight: 630;
  font-size: 14px;
  color: var(--text);
  cursor: pointer;
}
.label .dot {
  margin-left: 5px;
  vertical-align: middle;
}
.label .hint,
.label .note {
  margin-top: 3px;
  line-height: 1.55;
  font-size: 13px;
}
.label .note {
  color: var(--brand);
}
.label .hint.reminder {
  color: var(--amber);
}
.label small.soft {
  display: block;
  margin-top: 4px;
}
.control > .row {
  justify-content: flex-end;
}
.control > .row > .segment {
  width: 100%;
  gap: 4px;
  padding: 4px;
  flex-wrap: nowrap;
}
.segment .ui-button {
  flex: 1;
  min-height: 32px;
  min-width: 0;
}
.preview {
  margin-left: auto;
}
.control textarea.prompt-input {
  line-height: 1.7;
  resize: vertical;
  min-height: 112px;
  background: var(--subtle);
  border-color: var(--line);
  padding: 13px 15px;
  font-size: 14px;
  border-radius: 16px;
}
.control textarea.prompt-input:focus {
  background: var(--surface);
  border-color: var(--berry);
}
.counter {
  color: var(--muted);
  gap: 5px;
}
.wide {
  grid-template-columns: minmax(0, 1fr);
  gap: 10px;
  padding-block: 17px;
}
.wide .control > .row {
  align-items: flex-start;
}
.rule-builder {
  align-items: center;
}
.rule-builder .choice {
  flex: 1;
  min-width: 0;
}
.rule-builder .btn {
  color: var(--brand);
  border-color: var(--line);
  background: var(--tint);
}
.rule-builder .btn:not(:disabled):hover {
  border-color: var(--berry);
}
@media (max-width: 980px) {
  .setting-row.tuning {
    grid-template-columns: minmax(0, 1fr);
    gap: 10px;
  }
  .setting-row:not(.tuning) .hint {
    font-size: 12px;
  }
  .control > .row > .segment {
    gap: 0;
  }
  .segment .ui-button {
    padding-inline: 5px;
  }
}
@media (max-width: 780px) {
  .setting-row {
    scroll-margin-top: 70px;
  }
  .setting-row:not(.flag) {
    grid-template-columns: minmax(0, 1fr);
    gap: 10px;
  }
  .label label {
    font-size: 14px;
  }
  .setting-title .reset-field {
    width: 31px;
    height: 31px;
  }
  .rule-builder .choice {
    width: 100%;
    min-width: 136px;
  }
}
@media (max-width: 460px) {
  .setting-row,
  .wide {
    padding-block: 13px;
  }
  .setting-row.tuning {
    padding-block: 16px;
  }
  .counter small {
    font-size: 11px;
  }
}
</style>
