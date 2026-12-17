<script setup lang="ts">
import { computed, ref, useId, watch } from 'vue'
import { ContactRound } from '@lucide/vue'
import { identityOf } from '../format'
import { identityFields, type Identity } from '../types'
import { overview } from '../workspace'
const props = defineProps<{ requireSession?: boolean; requireGroup?: boolean }>()
const value = defineModel<Identity>({ required: true })
const identities = computed(() => overview.value?.identities ?? [])
const privateChat = ref(!value.value.group_id && !props.requireGroup)
const picked = computed(() =>
  identities.value.findIndex((i) =>
    Object.keys(identityFields).every((k) => i[k as keyof Identity] === value.value[k as keyof Identity]),
  ),
)
const list = useId()
const required = ['platform_id', 'adapter_id', 'bot_id', 'persona_id', 'user_id']
function choose(event: Event) {
  const index = Number((event.target as HTMLSelectElement).value)
  if (index < 0) return
  value.value = identityOf(identities.value[index])
  privateChat.value = !props.requireGroup && !value.value.group_id
}
function toggleChat(isPrivate: boolean) {
  if (privateChat.value === isPrivate) return
  privateChat.value = isPrivate
  value.value = { ...value.value, group_id: '', source_session_id: '', conversation_id: '' }
}
watch(
  () => props.requireGroup,
  (v) => {
    if (v) toggleChat(false)
  },
)
</script>
<template>
  <div class="stack">
    <label v-if="identities.length" class="field">
      <span class="row tight"><ContactRound />从近期会话选择</span>
      <select :value="picked" @change="choose">
        <option value="-1" disabled>手动填写身份</option>
        <option v-for="(i, n) of identities" :value="n" :key="n">
          {{ i.user_id }} · {{ i.persona_id }} · {{ i.group_id ? '群 ' + i.group_id : '私聊' }} ·
          {{ i.platform_id }} / {{ i.adapter_id }} / {{ i.bot_id }} ·
          {{ i.conversation_id || i.source_session_id }}
        </option>
      </select>
    </label>
    <div class="row between">
      <span class="hint">使用平台提供的稳定 ID</span>
      <div class="segment">
        <button
          type="button"
          :aria-pressed="privateChat"
          :disabled="props.requireGroup"
          @click="toggleChat(true)"
        >
          私聊
        </button>
        <button type="button" :aria-pressed="!privateChat" @click="toggleChat(false)">群聊</button>
      </div>
    </div>
    <div class="field-grid">
      <template v-for="(name, k) in identityFields" :key="k">
        <label v-if="k !== 'group_id' || !privateChat" class="field">
          {{ name }}{{ required.includes(k) || k === 'group_id' || props.requireSession ? '' : '（可选）' }}
          <input
            v-model.trim="value[k]"
            :name="k"
            :list="k === 'persona_id' ? list : undefined"
            type="text"
            maxlength="256"
            autocomplete="off"
            :required="required.includes(k) || k === 'group_id' || props.requireSession"
          />
        </label>
      </template>
      <datalist :id="list"><option v-for="p in overview?.personas" :key="p" :value="p" /></datalist>
    </div>
  </div>
</template>
