<script setup lang="ts">
import { computed, ref, useId } from 'vue'
import { Plus, RotateCcw } from '@lucide/vue'
import { displayValue, invalid, normalized } from '../configuration'
import { compact, memoryOwner } from '../format'
import { modes, scopes, providerSlots, type Identity, type Settings, type Value } from '../types'
import { overview } from '../workspace'

const props = defineProps<{ name: string; settings: Settings }>()
const v = defineModel<Value>({ required: true })
const input = useId()
const field = computed(() => props.settings.schema[props.name])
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
    :class="{ flag: field.type === 'bool', wide: field.type === 'list' }"
    :data-setting="name"
  >
    <div class="label">
      <label :for="input"
        >{{ field.description }} <span class="dot accent" v-if="changed" title="未保存"></span
      ></label>
      <p v-if="field.hint" class="hint" :id="input + '-hint'">{{ field.hint }}</p>
      <small class="soft" v-if="field.type !== 'bool' && field.type !== 'list'"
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
        <select v-else-if="field._special?.startsWith('select_provider')" :id="input" v-model="v">
          <option value="">{{ providerSlots[name as keyof typeof providerSlots].fallback }}</option>
          <option v-if="v && !models.some((m) => m.id === v)" :value="v">{{ v }}（不可用）</option>
          <option v-for="m of models" :key="m.id" :value="m.id">
            {{ m.id }}{{ m.model && m.model !== m.id ? ' · ' + m.model : '' }}
          </option>
        </select>
        <select v-else-if="field.options && field.type !== 'list'" :id="input" v-model="v">
          <option v-for="(option, i) in field.options" :key="option" :value="option">
            {{ field.labels?.[i] ?? options[option] ?? option }}
          </option>
        </select>
        <textarea
          v-else-if="field.type === 'list'"
          :id="input"
          v-model="lists"
          rows="2"
          spellcheck="false"
          placeholder="每行一项，留空表示空列表"
          :aria-invalid="!!issue"
        />
        <textarea v-else-if="field.type === 'text'" :id="input" v-model="textValue" maxlength="256" />
        <input
          v-else
          :id="input"
          type="text"
          v-model="v"
          maxlength="256"
          autocomplete="off"
          :aria-invalid="!!issue"
        />
        <button
          v-if="changed"
          class="icon-btn ghost"
          type="button"
          :aria-label="'撤销' + field.description + '的修改'"
          title="撤销这项修改"
          @click="v = settings.values[name]"
        >
          <RotateCcw />
        </button>
      </div>
      <div
        v-if="['shared_bots', 'custom_rules'].includes(name) && overview?.identities.length"
        class="rule-builder input-line"
      >
        <select v-model="tag" aria-label="选择共享来源">
          <option :value="-1" disabled>选择已有来源</option>
          <option v-for="(i, n) in overview.identities" :key="n" :value="n">{{ optionLabel(i) }}</option>
        </select>
        <select v-if="name === 'custom_rules'" v-model="recipient" aria-label="选择授权对象">
          <option :value="-1" disabled>选择授权对象</option>
          <option v-for="(i, n) in overview.identities" :key="n" :value="n">{{ optionLabel(i) }}</option>
        </select>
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
        >此实例当前不可用，请核对 AstrBot 的模型配置。</small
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
