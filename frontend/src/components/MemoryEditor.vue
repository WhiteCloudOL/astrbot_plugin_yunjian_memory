<script setup lang="ts">
import Choice from '../components/Choice.vue'
import { choices } from '../choices'
import { computed, ref, watch } from 'vue'
import { CircleAlert, Plus, ScanFace, X } from '@lucide/vue'
import { identityOf, inputDate, memoryOwner, percent } from '../format'
import {
  emptyIdentity,
  entityKinds,
  planStates,
  scopes,
  types,
  type Detail,
  type Identity,
  type SaveInput,
} from '../types'
import { confirmAction, drawer, mutate, mutation, notify, overview } from '../workspace'
import { post } from '../api'
import IdentityFields from './IdentityFields.vue'

const props = defineProps<{ detail?: Detail; identity?: Identity }>()
const emit = defineEmits<{ dirty: [value: boolean] }>()
const old = props.detail?.memory
const draft = ref<SaveInput>({
  identity: identityOf(old ?? props.identity ?? emptyIdentity),
  text: old?.text ?? '',
  kind: old?.kind ?? 'fact',
  scope: old?.scope ?? 'default',
  importance: old?.importance ?? 0.65,
  pinned: old?.pinned ?? false,
  plan_status: old?.plan_status ?? '',
  entities: props.detail?.entities.map((e) => ({ ...e })) ?? [],
})
const eventDate = ref(old ? inputDate(old.event_at, true) : '')
const initial = JSON.stringify([draft.value, eventDate.value])
watch(
  () => JSON.stringify([draft.value, eventDate.value]),
  (v) => emit('dirty', initial !== v),
)
const shared = computed(() => !['default', 'session'].includes(draft.value.scope))
const alert = computed(() => {
  switch (draft.value.scope) {
    case 'default':
      return '按当前设置检索 · ' + scopes[overview.value?.default_scope ?? 'persona_user']
    case 'persona_user':
      return '同一人格可跨群聊、私聊和不同用户使用这条记忆'
    case 'session':
      return '只限同一个 AstrBot 来源会话，新开对话仍可使用'
    case 'user':
      return '其他人格也可能在同一用户的对话中使用这条记忆'
    case 'bot':
      return '同一机器人下的多位用户和人格可能读取这条记忆，请勿包含私人信息'
    case 'persona':
      return '使用此人格的其他用户也可能读取这条记忆'
    case 'custom':
      return '已配置的共享对象可能读取这条记忆，请核对定向规则'
    case 'group':
      return '该群聊中的其他成员也可能看到这条记忆'
    default:
      return ''
  }
})
async function save() {
  if (mutation.value) return
  const item = draft.value
  if (!item.text.trim()) return notify('请填写有效的记忆正文', true)
  const confirm = shared.value || (!!old && item.scope !== old.scope)
  if (
    confirm &&
    !(await confirmAction(
      '确认记忆范围',
      memoryOwner(item.identity) + '\n范围将设为「' + scopes[item.scope] + '」' + alert.value,
      '确认保存',
    ))
  )
    return
  await mutate(async () => {
    const when = eventDate.value ? Date.parse(eventDate.value) / 1000 : undefined
    const event_at = old && eventDate.value === inputDate(old.event_at, true) ? old.event_at : when
    const { memory } = await post('save', {
      ...item,
      text: item.text.trim(),
      event_at,
      entities: old || item.entities.length ? item.entities : undefined,
      plan_status:
        item.kind === 'plan'
          ? item.plan_status || 'unknown'
          : old?.kind === item.kind
            ? old.plan_status
            : '',
      ...(old ? { id: old.id, revision: old.revision } : {}),
      confirm,
    })
    emit('dirty', false)
    drawer.value = { id: memory.id }
    notify(old ? '已保存新版本' : '记忆已保存')
  })
}
</script>
<template>
  <form id="memory-form" class="stack" @submit.prevent="save">
    <fieldset class="stack" :disabled="mutation">
      <label class="field"
        >记忆正文
        <textarea
          v-model="draft.text"
          rows="4"
          maxlength="2000"
          placeholder="写下一条可以独立理解的事实或经历"
          required
        />
        <small class="row between"
          ><span>不要填写密码、密钥或其他凭据</span><span>{{ draft.text.length }} / 2000</span></small
        >
      </label>
      <div class="field-grid">
        <label class="field"
          >记忆类型
          <Choice v-model="draft.kind" :options="types" />
        </label>
        <label class="field"
          >记忆范围
          <Choice
            v-model="draft.scope"
            :options="
              choices(scopes).map((item) => ({
                ...item,
                disabled:
                  !!old &&
                  ((item.value === 'group' && !old.group_id) ||
                    (item.value === 'session' && !old.source_session_id)),
              }))
            "
          />
        </label>
        <label v-if="draft.kind === 'plan'" class="field"
          >计划进度
          <Choice v-model="draft.plan_status" :options="choices(planStates, '未指定', '')" />
        </label>
        <label class="field" :class="{ full: draft.kind !== 'plan' }"
          >事件发生时间（留空取当前时间）
          <input type="datetime-local" v-model="eventDate" />
        </label>
      </div>
      <p v-if="alert" :class="shared ? 'notice warning' : 'hint row'"><CircleAlert />{{ alert }}</p>
      <div class="row wrap">
        <label class="row grow"
          >重要性<input
            type="range"
            v-model.number="draft.importance"
            min="0"
            max="1"
            step="0.01"
          /><strong>{{ percent(draft.importance, 0) }}</strong></label
        >
        <label class="check"><input type="checkbox" role="switch" v-model="draft.pinned" />固定记忆</label>
      </div>
      <hr class="divider" />
      <h3 class="row"><ScanFace class="accent" />来源身份</h3>
      <div v-if="old" class="inset stack tight">
        <strong>{{ memoryOwner(old) }}</strong>
        <p class="hint">{{ old.platform_id }} · {{ old.adapter_id }} · {{ old.bot_id }}，修订保留原归属</p>
      </div>
      <IdentityFields
        v-else
        v-model="draft.identity"
        :require-session="draft.scope === 'session'"
        :require-group="draft.scope === 'group'"
      />
      <hr class="divider" />
      <div class="row between">
        <h3>实体与关系</h3>
        <button
          type="button"
          class="link"
          :disabled="draft.entities.length >= 24"
          @click="draft.entities.push({ kind: 'topic', name: '', relation: '' })"
        >
          <Plus />添加实体
        </button>
      </div>
      <div v-for="(e, i) of draft.entities" :key="i" class="entity">
        <label class="field"><span>类别</span><Choice v-model="e.kind" :options="entityKinds" /></label>
        <label class="field"
          >名称<input type="text" v-model.trim="e.name" maxlength="120" required
        /></label>
        <label class="field"
          >关系<input type="text" v-model.trim="e.relation" placeholder="例如：参与" maxlength="120"
        /></label>
        <button
          type="button"
          class="icon-btn ghost"
          aria-label="移除实体"
          @click="draft.entities.splice(i, 1)"
        >
          <X />
        </button>
      </div>
    </fieldset>
  </form>
</template>
<style scoped>
.entity {
  display: grid;
  align-items: end;
  gap: 8px;
  grid-template-columns: 90px minmax(0, 1fr) minmax(0, 1fr) 37px;
}
.entity .choice {
  padding-inline: 8px;
}
form > .stack {
  gap: 17px;
}
@media (max-width: 430px) {
  .entity {
    grid-template-columns: 90px minmax(0, 1fr) 37px;
    padding-bottom: 8px;
    border-block-end: 1px solid var(--line);
  }
  .entity .field:nth-child(3) {
    grid-row: 2;
    grid-column: 1/3;
  }
  .entity button {
    grid-area: 1/3;
  }
}
</style>
