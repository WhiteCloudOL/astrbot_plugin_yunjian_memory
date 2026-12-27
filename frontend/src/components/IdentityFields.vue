<script setup lang="ts">
import Choice from '../components/Choice.vue'
import { computed, nextTick, ref, watch, useId } from 'vue'
import { ContactRound, ChevronDown } from '@lucide/vue'
import { identityOf, memoryOwner } from '../format'
import { identityFields, type Identity } from '../types'
import { overview, personaOptions } from '../workspace'
const props = defineProps<{ requireSession?: boolean; requireGroup?: boolean; compact?: boolean }>()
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
const required: (keyof Identity)[] = ['platform_id', 'adapter_id', 'bot_id', 'persona_id', 'user_id']
const fieldsId = useId()
const checkedPersona = ref(false)
const validPersona = computed(
  () => !!value.value.persona_id?.trim() && !['[%None]', 'None'].includes(value.value.persona_id),
)
const personaError = computed(() => checkedPersona.value && !validPersona.value)
const complete = computed(
  () =>
    validPersona.value &&
    required.every((key) => !!value.value[key]?.trim()) &&
    (privateChat.value || !!value.value.group_id?.trim()) &&
    (!props.requireSession || !!value.value.source_session_id?.trim()),
)
const manual = ref(picked.value < 0 || !complete.value)
const expanded = computed(() => !props.compact || manual.value || !complete.value)
watch(complete, (ready) => {
  if (!ready) manual.value = true
})
function validatePersona() {
  checkedPersona.value = true
  if (validPersona.value) return true
  manual.value = true
  void nextTick(() => {
    const field = document.getElementById(fieldsId + '-persona')
    field?.scrollIntoView({ block: 'center' })
    field?.focus({ preventScroll: true })
  })
  return false
}
defineExpose({ validatePersona })
function choose(index: number) {
  const selected = identities.value[index]
  if (!selected) return
  privateChat.value = !selected.group_id
  value.value = identityOf(selected)
  manual.value = !complete.value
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
  <div class="stack identity-fields" :class="{ compact }">
    <label v-if="identities.length" class="field">
      <span class="row tight"><ContactRound />从近期会话选择</span>
      <Choice
        :model-value="picked < 0 ? undefined : picked"
        searchable
        @change="choose"
        :placeholder="complete ? memoryOwner(value) + (value.group_id ? '' : ' · 私聊') : '手动填写身份'"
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
      <template v-if="compact">
        <UiButton
          type="button"
          class="link toggle-ids"
          :aria-controls="fieldsId"
          :aria-expanded="expanded"
          :disabled="!complete"
          @click="manual = !manual"
        >
          <ChevronDown />{{ !complete ? '请补全会话身份' : expanded ? '收起身份信息' : '手动调整身份' }}
        </UiButton>
      </template>
      <span v-else class="hint">使用平台提供的稳定 ID</span>
      <div v-rail class="segment">
        <UiButton
          type="button"
          :aria-pressed="privateChat"
          :disabled="props.requireGroup"
          @click="toggleChat(true)"
        >
          私聊
        </UiButton>
        <UiButton type="button" :aria-pressed="!privateChat" @click="toggleChat(false)">群聊</UiButton>
      </div>
    </div>
    <div
      class="identity-expand"
      :class="{ expanded }"
      :id="fieldsId"
      :inert="!expanded"
      @invalid.capture="manual = true"
    >
      <div>
        <p class="hint" v-if="compact">请使用平台提供的稳定 ID</p>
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
                :id="fieldsId + '-persona'"
                aria-required="true"
                :aria-invalid="personaError"
                :aria-describedby="personaError ? fieldsId + '-error' : undefined"
                free
                v-model="value[k]"
                :options="personaOptions('选择或输入人格 ID')"
              />
              <UiInput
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
          <p class="full danger" v-if="personaError" :id="fieldsId + '-error'" role="alert">
            请选择或填写有效的人格 ID
          </p>
        </div>
      </div>
    </div>
  </div>
</template>
<style scoped>
.identity-fields.compact {
  gap: 10px;
}
.toggle-ids {
  font-size: 13px;
  gap: 5px;
}
.toggle-ids svg {
  width: 15px;
  height: 15px;
  transition: rotate 220ms var(--ease-smooth);
}
.toggle-ids[aria-expanded='true'] svg {
  rotate: 180deg;
}
.compact .identity-expand {
  display: grid;
  grid-template-rows: 0fr;
  transition: grid-template-rows 0.3s var(--ease-smooth);
  margin-top: -10px;
}
.compact .identity-expand.expanded {
  grid-template-rows: 1fr;
}
.compact .identity-expand > div {
  overflow: hidden;
  min-height: 0;
  padding-inline: 3px;
  margin-inline: -3px;
}
.compact .identity-expand .hint {
  margin: 10px 0;
}
.compact .field-grid {
  padding-bottom: 4px;
}
</style>
