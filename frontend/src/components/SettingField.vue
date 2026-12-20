<script setup lang="ts">
import Choice from '../components/Choice.vue'
import { isQQ, qqName } from '../qq'
import { computed, ref, useId } from 'vue'
import { Eye, Plus, RotateCcw, Undo2 } from '@lucide/vue'
import { displayValue, invalid, normalized } from '../configuration'
import { compact, memoryOwner } from '../format'
import { modes, scopes, providerSlots, type Identity, type Settings, type Value } from '../types'
import { overview } from '../workspace'

const props = defineProps<{ name: string; settings: Settings }>()
const emit = defineEmits<{ preview: [key: string] }>()
const v = defineModel<Value>({ required: true })

const input = useId()
const field = computed(() => props.settings.schema[props.name])
const title = computed(() => field.value.description)
const help = computed(() => field.value.hint)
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
const pluginList = computed(() => ['trusted_plugins', 'role_life_plugins'].includes(props.name))
const userList = computed(() =>
  ['shared_recall_whitelist', 'shared_recall_blacklist', 'allow_users', 'deny_users'].includes(props.name),
)
const userOptions = computed(() => {
  const users = new Map<string, Identity>()
  for (const identity of overview.value?.identities ?? []) {
    if (identity.user_id && !users.has(identity.user_id)) users.set(identity.user_id, identity)
  }
  return [...users].map(([value, identity]) => ({
    value,
    label: qqName(identity),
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
const sessionOptions = computed(() =>
  sessionChoices.value.map((value) => {
    const identity = overview.value?.identities.find((i) => i.source_session_id === value && isQQ(i))
    const group = value.includes(':GroupMessage:')
    const label = identity ? qqName(identity, group) : ''
    return {
      value,
      label: (group ? '群聊 · ' : '私聊 · ') + (label || value),
      hint: label ? value : '',
      identity,
      group,
    }
  }),
)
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
  const rule =
    props.name === 'shared_bots'
      ? source.slice(0, 3)
      : { from: source, to: principal(all[recipient.value]) }
  lists.value = [...new Set([...lists.value.split('\n').filter(Boolean), JSON.stringify(rule)])].join('\n')
  tag.value = -1
  recipient.value = -1
}
function optionLabel(i: Identity) {
  return [
    i.platform_id,
    i.adapter_id,
    i.bot_id,
    ...(props.name === 'custom_rules' ? [memoryOwner(i)] : []),
  ].join(' · ')
}
</script>
<template>
  <div
    class="setting-row"
    :class="{
      flag: field.type === 'bool',
      wide: field.type === 'list' || field.type === 'text',
    }"
    :data-setting="name"
  >
    <div class="label">
      <div class="row tight wrap setting-title">
        <label :for="input"
          >{{ title }} <span class="dot accent" v-if="changed" title="未保存"></span
        ></label>
        <button
          type="button"
          class="icon-btn ghost reset-field"
          v-if="nonDefault"
          :aria-label="'将' + title + '重置为默认值'"
          title="重置为默认值"
          @click="restore(true)"
        >
          <RotateCcw />
        </button>
        <button
          v-if="changed"
          type="button"
          class="icon-btn ghost reset-field"
          :aria-label="'撤销' + title + '的修改'"
          title="撤销这项修改，回到已保存的值"
          @click="restore(false)"
        >
          <Undo2 />
        </button>
        <button
          class="btn small ghost preview"
          v-if="field.type === 'text'"
          type="button"
          :disabled="!!issue"
          :aria-label="'预览' + title + '提示词'"
          @click="emit('preview', name)"
        >
          <Eye />预览
        </button>
      </div>
      <p v-if="help" class="hint" :id="input + '-hint'">{{ help }}</p>
      <small class="soft" v-if="!['bool', 'text', 'list'].includes(field.type)"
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
        <input
          v-if="field.type === 'bool'"
          :id="input"
          type="checkbox"
          role="switch"
          v-model="v"
          :aria-describedby="field.hint ? input + '-hint' : undefined"
        />
        <template v-else-if="field.type === 'int' || field.type === 'float'">
          <input
            :id="input"
            v-model.number="v"
            type="number"
            :min="limits?.[0]"
            :max="limits?.[1]"
            :step="field.type === 'int' ? 1 : 'any'"
            :aria-invalid="!!issue"
          />
        </template>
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
        <Choice
          v-else-if="field.options && field.type !== 'list'"
          :id="input"
          v-model="v"
          :options="
            field.options.map((o, i) => ({ value: o, label: field.labels?.[i] ?? options[o] ?? o }))
          "
        />
        <textarea
          v-else-if="field.type === 'list'"
          :id="input"
          v-model="lists"
          rows="2"
          spellcheck="false"
          :placeholder="
            name === 'role_life_plugins'
              ? '留空禁止所有角色事实写入'
              : pluginList
                ? '留空允许全部已启用插件'
                : '每行一项，留空表示空列表'
          "
          :aria-invalid="!!issue"
        />
        <textarea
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
        <input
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
        v-if="pluginList || userList || name === 'capture_sessions' || name === 'isolated_sessions'"
      >
        <Choice
          v-model="entry"
          :aria-label="
            name === 'role_life_plugins'
              ? '选择角色事实写入插件'
              : pluginList
                ? '选择受信任插件'
                : '选择' + field.description + (userList ? '用户' : '会话')
          "
          :placeholder="
            pluginList ? '搜索已启用的插件' : userList ? '从最近的用户中选择' : '从最近的会话中选择'
          "
          searchable
          :options="pluginList ? settings.plugins : userList ? userOptions : sessionOptions"
        />
        <button type="button" class="btn" :disabled="!entry" @click="addEntry"><Plus />加入</button>
      </div>
      <div
        v-if="['shared_bots', 'custom_rules'].includes(name) && overview?.identities.length"
        class="rule-builder input-line"
      >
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
          v-if="name === 'custom_rules'"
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
        <button
          type="button"
          class="btn"
          :disabled="tag < 0 || (name === 'custom_rules' && recipient < 0)"
          @click="pickRule"
        >
          <Plus />加入
        </button>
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
  grid-template-columns: minmax(0, 1.2fr) minmax(180px, 1fr);
  gap: 18px;
  align-items: center;
  padding: 19px 0;
  scroll-margin-top: 18px;
}
.setting-row + .setting-row {
  border-top: 1px solid var(--line);
}
.setting-title {
  min-height: 30px;
}
.setting-title .reset-field {
  width: 30px;
  height: 30px;
  flex: none;
  color: var(--muted);
}
.setting-title .reset-field:hover,
.setting-title .reset-field:focus-visible {
  color: var(--primary);
}
.setting-title .reset-field svg {
  width: 16px;
  height: 16px;
}
.preview {
  margin-left: auto;
}
.prompt-input {
  line-height: 1.65;
  resize: vertical;
}
.counter {
  color: var(--muted);
}
.setting-row.flag {
  grid-template-columns: minmax(0, 1fr) auto;
}
.label label {
  font-weight: 570;
  cursor: pointer;
}
.label .dot {
  margin-left: 5px;
  vertical-align: middle;
}
.label .hint {
  margin-top: 6px;
}
.label small {
  display: block;
  margin-top: 4px;
}
.control > .row {
  justify-content: flex-end;
}
.control input[type='number'] {
  max-width: 170px;
}
.control textarea {
  min-height: 76px;
}
.rule-builder {
  align-items: center;
}
.rule-builder .choice {
  flex: 1;
  min-width: 0;
}
.wide {
  grid-template-columns: minmax(0, 1fr);
  gap: 10px;
}
.wide .control > .row {
  align-items: flex-start;
}
@media (max-width: 740px) {
  .setting-row:not(.flag) {
    grid-template-columns: minmax(0, 1fr);
    gap: 10px;
  }
  .control input[type='number'] {
    max-width: 100%;
  }
}
</style>
