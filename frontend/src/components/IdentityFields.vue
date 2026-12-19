<script setup lang="ts">
import Choice from '../components/Choice.vue'
import { computed, ref, watch } from 'vue'
import { ContactRound } from '@lucide/vue'
import { identityOf, memoryOwner } from '../format'
import { identityFields, type Identity } from '../types'
import { overview, personaOptions } from '../workspace'
const props = defineProps<{ requireSession?: boolean; requireGroup?: boolean }>()
const value = defineModel<Identity>({ required: true })
const identities = computed(() =>
  (overview.value?.identities ?? []).filter((i) => !props.requireGroup || i.group_id),
)
const privateChat = ref(!value.value.group_id && !props.requireGroup)
const picked = computed(() =>
  identities.value.findIndex(
    (i) =>
      !i.group_id === privateChat.value &&
      Object.keys(identityFields).every((k) => i[k as keyof Identity] === value.value[k as keyof Identity]),
  ),
)
const required = ['platform_id', 'adapter_id', 'bot_id', 'persona_id', 'user_id']
function choose(index: number) {
  const selected = identities.value[index]
  if (!selected) return
  privateChat.value = !selected.group_id
  value.value = identityOf(selected)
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
      <Choice
        :model-value="picked"
        searchable
        @change="choose"
        placeholder="手动填写身份"
        :options="
          identities.map((i, n) => ({
            value: n,
            label: memoryOwner(i) + (i.group_id ? '' : ' · 私聊'),
            hint: [
              i.platform_id,
              i.adapter_id,
              i.bot_id,
              i.user_id,
              i.conversation_id || i.source_session_id,
            ].join(' · '),
            identity: i,
          }))
        "
      />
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
        <label
          v-if="k !== 'group_id' || !privateChat"
          class="field"
          :class="{ full: privateChat && k === 'source_session_id' }"
        >
          {{ name
          }}{{
            required.includes(k) ||
            k === 'group_id' ||
            (k === 'source_session_id' && !!props.requireSession)
              ? ''
              : '（可选）'
          }}
          <Choice
            v-if="k === 'persona_id'"
            free
            v-model="value[k]"
            :options="personaOptions('选择或输入人格 ID')"
          />
          <input
            v-else
            v-model.trim="value[k]"
            :name="k"
            type="text"
            maxlength="256"
            autocomplete="off"
            :required="
              required.includes(k) ||
              k === 'group_id' ||
              (k === 'source_session_id' && !!props.requireSession)
            "
          />
        </label>
      </template>
    </div>
  </div>
</template>
