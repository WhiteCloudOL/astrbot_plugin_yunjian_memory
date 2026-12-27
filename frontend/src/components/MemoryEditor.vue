<script setup lang="ts">
import Choice from '../components/Choice.vue'
import { choices } from '../choices'
import { computed, ref, watch, onMounted } from 'vue'
import { CircleAlert, Pin, Plus, ScanFace, X } from '@lucide/vue'
import ImportanceField from './ImportanceField.vue'
import { calendar, identityOf, inputDate, memoryOwner } from '../format'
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
import {
  confirmAction,
  drawer,
  guardDraft,
  mutate,
  mutation,
  notify,
  overview,
  personaName,
} from '../workspace'
import { post } from '../api'
import IdentityFields from './IdentityFields.vue'

const props = defineProps<{ detail?: Detail; identity?: Identity }>()
const emit = defineEmits<{ dirty: [value: boolean] }>()
const old = props.detail?.memory
const form = ref<HTMLFormElement>()
const origin = ref<InstanceType<typeof IdentityFields>>()
const contextual =
  !!old &&
  (['assistant', 'reported', 'dialogue'].includes(old.subject) || !!props.detail?.participants?.length)
const kindOptions = choices(types).map((option) => ({
  ...option,
  disabled: contextual && ['profile', 'preference', 'relation', 'plan'].includes(String(option.value)),
}))
onMounted(() => {
  if (old) {
    form.value?.closest('.dialog-content')?.scrollTo(0, 0)
    form.value?.querySelector('textarea')?.focus({ preventScroll: true })
  }
})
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
const originalEntities = props.detail?.entities ?? []
const expandedEntities = ref(originalEntities.length <= 24)
const entityNotice = ref<HTMLElement>()
const changedEntities = computed(() => {
  const values = draft.value.entities
  return (
    values.length !== originalEntities.length ||
    values.some((value, index) => {
      const previous = originalEntities[index]
      return (
        value.name !== previous.name || value.kind !== previous.kind || value.relation !== previous.relation
      )
    })
  )
})
const tooMany = computed(() => changedEntities.value && draft.value.entities.length > 24)
function restoreEntities() {
  draft.value.entities = originalEntities.map((entity) => ({ ...entity }))
  expandedEntities.value = false
}
const contents = computed(() => JSON.stringify([{ ...draft.value, entities: undefined }, eventDate.value]))
const initial = contents.value
const invalidDate = ref(false)
const dirty = computed(() => invalidDate.value || changedEntities.value || initial !== contents.value)
guardDraft(dirty)
watch(dirty, (changed) => emit('dirty', changed))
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
  if (!old && !origin.value?.validatePersona()) return
  if (kindOptions.some((option) => option.disabled && item.kind === option.value))
    return notify('请将这条记忆改为经历或事实等非个人资料类型', true)
  if (tooMany.value) {
    entityNotice.value?.scrollIntoView({ block: 'center' })
    entityNotice.value?.focus({ preventScroll: true })
    return
  }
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
      entities: changedEntities.value ? item.entities : undefined,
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
  <form ref="form" id="memory-form" class="stack" @submit.prevent="save">
    <fieldset class="stack" :disabled="mutation">
      <label class="field draft-body"
        >记忆正文
        <UiTextarea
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
          <Choice v-model="draft.kind" :options="kindOptions" />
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
          <UiDate
            type="datetime-local"
            v-model="eventDate"
            :min="calendar.firstMinute"
            :max="calendar.lastMinute"
            @invalid="invalidDate = $event"
          />
        </label>
      </div>
      <p v-if="contextual" class="hint row">
        <CircleAlert />自身回复、转述和共同对话不能改为个人档案、偏好、关系或约定。
      </p>
      <p v-if="alert" :class="shared ? 'notice warning' : 'hint row'"><CircleAlert />{{ alert }}</p>
      <ImportanceField v-model="draft.importance">
        <label class="pin-choice row">
          <Pin class="accent" />
          <span class="grow"
            ><b>固定记忆</b><small class="hint">固定后不会自然衰减，仍会按相关性参与召回</small></span
          >
          <UiInput type="checkbox" aria-label="固定记忆" role="switch" v-model="draft.pinned" />
        </label>
      </ImportanceField>
      <hr class="divider" />
      <h3 class="row"><ScanFace class="accent" />来源身份</h3>
      <div v-if="old" class="inset stack tight">
        <strong>{{ memoryOwner(old) }}</strong>
        <p class="hint">{{ old.platform_id }} · {{ old.adapter_id }} · {{ old.bot_id }}，修订保留原归属</p>
      </div>
      <IdentityFields
        v-else
        ref="origin"
        v-model="draft.identity"
        :require-session="draft.scope === 'session'"
        :require-group="draft.scope === 'group'"
      />
      <p
        v-if="
          !old &&
          identity?.persona_id &&
          draft.identity.persona_id &&
          draft.identity.persona_id !== identity.persona_id
        "
        class="hint row"
      >
        <CircleAlert />将保存到「{{ personaName(draft.identity.persona_id) }}」，原角色「{{
          personaName(identity.persona_id)
        }}」的列表中不会显示这条记忆。
      </p>
      <hr class="divider" />
      <div class="row between">
        <h3>实体与关系</h3>
        <UiButton v-if="!expandedEntities" type="button" class="link" @click="expandedEntities = true"
          >查看与调整</UiButton
        >
        <UiButton
          v-else
          type="button"
          class="link"
          :disabled="draft.entities.length >= 24"
          @click="draft.entities.push({ kind: 'topic', name: '', relation: '' })"
        >
          <Plus />添加实体
        </UiButton>
      </div>
      <div v-if="originalEntities.length > 24" class="stack tight">
        <p ref="entityNotice" tabindex="-1" :class="tooMany ? 'notice warning' : 'hint'" role="status">
          <template v-if="tooMany"
            >修改实体后最多保留 24 个，还需移除
            {{ draft.entities.length - 24 }} 个。也可以恢复原关联后只改正文。</template
          >
          <template v-else-if="!changedEntities"
            >合并后共有 {{ originalEntities.length }} 个实体。直接保存会完整保留，调整实体后最多可保存 24
            个。</template
          >
          <template v-else
            >调整后保留 {{ draft.entities.length }} 个实体。保存时会替换原来的
            {{ originalEntities.length }} 个。</template
          >
        </p>
        <UiButton v-if="changedEntities" type="button" class="link" @click="restoreEntities"
          >恢复原关联</UiButton
        >
      </div>
      <div v-for="(e, i) of expandedEntities ? draft.entities : []" :key="i" class="entity">
        <label class="field"><span>类别</span><Choice v-model="e.kind" :options="entityKinds" /></label>
        <label class="field"
          >名称<UiInput type="text" v-model.trim="e.name" maxlength="120" required
        /></label>
        <label class="field"
          >关系<UiInput type="text" v-model.trim="e.relation" placeholder="例如：参与" maxlength="120"
        /></label>
        <UiButton
          type="button"
          class="icon-btn ghost"
          aria-label="移除实体"
          @click="draft.entities.splice(i, 1)"
        >
          <X />
        </UiButton>
      </div>
    </fieldset>
  </form>
</template>
<style scoped>
.draft-body {
  gap: 9px;
  font-weight: 650;
}
.draft-body textarea {
  background: color-mix(in srgb, var(--tint) 36%, var(--surface));
  font-size: 15px;
  padding: 15px 17px;
  line-height: 1.65;
  border-radius: 16px;
}
.draft-body small {
  color: var(--muted);
  font-weight: 450;
}
.pin-choice {
  gap: 10px;
  margin-top: 5px;
  border-top: 1px solid var(--line);
  padding-top: 14px;
}
.pin-choice .hint {
  display: block;
  margin-top: 3px;
  line-height: 1.5;
}
.pin-choice b {
  font-weight: 600;
}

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
