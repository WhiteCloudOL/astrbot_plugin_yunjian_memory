<script setup lang="ts">
import PurgeChoice from './PurgeChoice.vue'
import { computed, reactive } from 'vue'
import { ShieldAlert, Trash2 } from '@lucide/vue'
import { post, explain } from '../api'
import { numberText } from '../format'
import { identityFields, type Identity, type PurgePreview } from '../types'
import { confirmAction, mutate, mutation, notify, personaName } from '../workspace'
const props = defineProps<{ identity?: Identity }>()
const emit = defineEmits<{ done: [] }>()
const keys = ['platform_id', 'adapter_id', 'bot_id', 'persona_id', 'user_id', 'source_session_id'] as const
const filters = reactive(
  Object.fromEntries(keys.map((k) => [k, k === 'source_session_id' ? '' : (props.identity?.[k] ?? '')])),
)
const valid = computed(() => !!(filters.user_id || filters.persona_id || filters.source_session_id))
async function run() {
  if (!valid.value || mutation.value) return
  const params = Object.fromEntries(Object.entries(filters).filter(([, v]) => !!v))
  const scope = keys
    .filter((k) => params[k])
    .map(
      (k) =>
        identityFields[k] +
        '「' +
        (k === 'persona_id' && personaName(params[k]) !== params[k] ? personaName(params[k]) + ' · ' : '') +
        params[k] +
        '」',
    )
    .join('，')
  let preview: PurgePreview
  try {
    mutation.value = true
    preview = await post('purge', params)
  } catch (e) {
    notify(explain(e), true)
    return
  } finally {
    mutation.value = false
  }
  const { count, evidence_count, profile_count, snapshot } = preview
  if (!snapshot || ![count, evidence_count, profile_count].every((n) => Number.isSafeInteger(n) && n >= 0))
    return notify('清理预览不完整，请刷新后重试', true)
  if (!count && !evidence_count && !profile_count) return notify('该范围内没有可清理的数据')
  const summary =
    '记忆 ' +
    numberText(count) +
    ' 条、来源标识 ' +
    numberText(evidence_count) +
    ' 条、人物档案 ' +
    numberText(profile_count) +
    ' 份'
  if (
    !(await confirmAction(
      '彻底清理所选范围？',
      scope + '\n' + summary + '\n未指定的条件包括全部来源。清理包含对应的历史版本与派生摘要，无法撤销',
      '彻底清理',
      true,
      '清理',
    ))
  )
    return
  await mutate(async () => {
    await post('purge', { ...params, count, evidence_count, profile_count, snapshot, confirm: true })
    notify('已清理' + summary)
    emit('done')
  })
}
</script>
<template>
  <form class="stack" @submit.prevent="run">
    <p class="notice danger">
      <ShieldAlert />清理会彻底删除范围内的记忆。{{
        identity
          ? '包括此身份在该人格下的私聊和群聊记录'
          : '至少指定用户、人格或来源会话。留空的字段不限制范围'
      }}
    </p>
    <dl v-if="identity" class="kv">
      <template v-for="k in keys" :key="k"
        ><template v-if="filters[k]"
          ><dt>{{ identityFields[k] }}</dt>
          <dd>
            <span v-if="k === 'persona_id' && personaName(filters[k]) !== filters[k]"
              >{{ personaName(filters[k]) }} · </span
            >{{ filters[k] }}
          </dd></template
        ></template
      >
    </dl>
    <template v-else
      ><p class="hint">
        选择任一条件后，其他菜单只列出与之匹配的记录。按名称或 ID 搜索，确认时以原始 ID 为准
      </p>
      <div class="field-grid">
        <PurgeChoice
          v-for="k in keys"
          :key="k"
          :filters="filters"
          :field="k"
          :disabled="mutation"
          v-model="filters[k]"
        /></div
    ></template>
    <div class="row end">
      <UiButton
        v-if="!identity"
        type="button"
        class="btn ghost"
        :disabled="mutation || !Object.values(filters).some(Boolean)"
        @click="keys.forEach((k) => (filters[k] = ''))"
      >
        清空条件
      </UiButton>
      <UiButton type="submit" class="btn danger" :disabled="mutation || !valid">
        <Trash2 />预览清理范围
      </UiButton>
    </div>
  </form>
</template>
