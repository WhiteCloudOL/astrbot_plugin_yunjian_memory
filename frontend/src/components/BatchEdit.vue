<script setup lang="ts">
import Choice from '../components/Choice.vue'

import { computed, ref } from 'vue'
import { CircleAlert } from '@lucide/vue'
import { batchSelection, post } from '../api'
import { choices } from '../choices'
import ImportanceField from './ImportanceField.vue'
import { compact, memoryOwner } from '../format'
import { speakerLabels, scopes, type BatchAction, type MemoryRow } from '../types'
import { confirmAction, guardDraft, mutate, mutation, notify } from '../workspace'
import DialogFrame from './DialogFrame.vue'

const props = defineProps<{ items: MemoryRow[]; action: BatchAction }>()
const emit = defineEmits<{ close: [] }>()
const names = {
  delete: '彻底删除',
  merge: '合并记忆',
  scope: '调整范围',
  importance: '调整重要性',
  pin: '固定',
  unpin: '解除固定',
  archive: '归档',
  restore: '恢复',
}
const initialText = props.items.map((m) => m.text).join('\n')
const text = ref(initialText)
const dirty = computed(() => props.action === 'merge' && text.value !== initialText)
guardDraft(dirty)
async function close() {
  if (mutation.value) return
  if (dirty.value && !(await confirmAction('舍弃合并内容？', '已修改的合并正文尚未保存。', '舍弃', true)))
    return
  emit('close')
}
const importance = ref(props.items[0].importance)
const scope = ref(props.items[0].scope)
const missingGroup = props.items.some((item) => !item.group_id)
const missingSession = props.items.some((item) => !item.source_session_id)
const scopeOptions = choices(scopes).map((option) => ({
  ...option,
  disabled: (option.value === 'group' && missingGroup) || (option.value === 'session' && missingSession),
}))
const issue = computed(() => {
  if (props.action === 'delete') return ''
  if (props.items.some((m) => m.state === 'superseded' || m.state === 'expired'))
    return '历史版本不能修改，请取消勾选已替代或失效的记忆'
  if (props.action === 'restore' && props.items.some((m) => m.state !== 'archived'))
    return '只能恢复已归档的记忆，请检查所选状态'
  if (props.action === 'scope' && scopeOptions.some((o) => o.value === scope.value && o.disabled))
    return '当前范围不适用于所有已选记忆，请重新选择'
  if (props.action !== 'merge') return ''
  const first = props.items[0]
  if (props.items.some((m) => m.subject !== first.subject)) return '所选记录的说话方不同，请分开整理'
  if (first.subject === 'reported' && props.items.some((m) => m.subject_name !== first.subject_name))
    return '转述涉及的当事人不同，请分开整理'
  const keys: (keyof MemoryRow)[] = [
    'platform_id',
    'adapter_id',
    'bot_id',
    'user_id',
    'group_id',
    'persona_id',
    'scope',
    'source_session_id',
  ]
  return props.items.some((m) => keys.some((k) => m[k] !== first[k]))
    ? '所选记录的身份或范围不同，请重新选择'
    : ''
})
async function save() {
  if (issue.value) return
  const action = props.action
  const confirm = ['delete', 'merge', 'scope'].includes(action)
  const count = props.items.length
  if (
    confirm &&
    !(await confirmAction(
      '确认' + names[action] + '？',
      action === 'scope'
        ? '将 ' + count + ' 条记忆设为「' + scopes[scope.value] + '」。请确认新的可见范围'
        : action === 'delete'
          ? '将清理选中的 ' + count + ' 条记忆，包含所选记录的全部历史版本、来源标识和派生摘要，无法撤销'
          : '合并后首条记录作为目标，其余记录将不再单独生效',
      names[action],
      action !== 'scope',
      action === 'delete' && count >= 10 ? '删除' : '',
    ))
  )
    return
  await mutate(async () => {
    const result = await post('batch', {
      ...batchSelection(props.items),
      action,
      confirm,
      ...(action === 'merge' ? { text: text.value.trim() } : {}),
      ...(action === 'importance' ? { importance: importance.value } : {}),
      ...(action === 'scope' ? { scope: scope.value } : {}),
    })
    notify('已处理 ' + result.count + ' 条记忆')
    emit('close')
  })
}
</script>
<template>
  <DialogFrame :title="names[action] + ' · ' + items.length + ' 条'" :busy="mutation" @close="close">
    <form id="batch-form" class="stack" @submit.prevent="save">
      <fieldset v-if="['merge', 'scope', 'importance'].includes(action)" class="stack" :disabled="mutation">
        <template v-if="action === 'merge'">
          <p class="hint">
            首条记录为合并目标。仅支持合并平台、机器人、人格、用户、群聊、来源会话和权限范围一致的记忆，请检查时间和否定关系
          </p>
          <label class="field"
            >合并后的正文<UiTextarea rows="5" v-model="text" maxlength="2000" required /><small
              >{{ text.length }} / 2000</small
            ></label
          >
        </template>
        <template v-else-if="action === 'scope'">
          <p class="notice warning"><CircleAlert />调整范围可能使其他用户、人格或群成员读取这些记忆</p>
          <label class="field">新范围<Choice v-model="scope" :options="scopeOptions" /></label>
          <p class="hint" v-if="missingGroup || missingSession">
            <template v-if="missingGroup">包含私聊记忆，不能设为当前群聊。</template>
            <template v-if="missingSession">部分记忆没有来源会话，不能限制在该会话内。</template>
          </p>
        </template>
        <ImportanceField v-else-if="action === 'importance'" v-model="importance" />
      </fieldset>
      <p class="notice danger" role="alert" v-if="issue">{{ issue }}</p>
      <div class="stack tight">
        <article class="inset" v-for="m in items" :key="m.id">
          <small class="muted">{{ memoryOwner(m) }} · {{ scopes[m.scope] }}</small>
          <p>
            <span v-if="speakerLabels[m.subject]" class="badge">{{ speakerLabels[m.subject] }}</span>
            {{ compact(m.text, 80) }}
          </p>
        </article>
      </div>
    </form>
    <template #footer>
      <UiButton type="button" class="btn" :disabled="mutation" @click="close">取消</UiButton>
      <UiButton
        type="submit"
        form="batch-form"
        :disabled="mutation || !!issue || (action === 'merge' && (!text.trim() || text.length > 2000))"
        class="btn"
        :class="action === 'delete' ? 'danger-fill' : 'primary'"
      >
        {{ names[action] }}
      </UiButton>
    </template>
  </DialogFrame>
</template>
