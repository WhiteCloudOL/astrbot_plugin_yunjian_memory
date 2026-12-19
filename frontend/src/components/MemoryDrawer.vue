<script setup lang="ts">
import QQBadge from './QQBadge.vue'
import { isQQ } from '../qq'
import { computed, ref, watch } from 'vue'
import {
  Archive,
  ArchiveRestore,
  CalendarDays,
  History,
  Info,
  MessageSquareText,
  Network,
  Pencil,
  Pin,
  PinOff,
  Save,
  Shield,
  Sparkles,
  Trash2,
} from '@lucide/vue'
import { post, useLoad } from '../api'
import { compact, dayText, memoryOwner, numberText, percent, stamp } from '../format'
import {
  speakerLabels,
  entityKinds,
  identityFields,
  planStates,
  scopes,
  states,
  types,
  visibilityLabels,
  type BatchAction,
  type Identity,
} from '../types'
import { confirmAction, current, drawer, go, mutate, mutation, notify, personaName } from '../workspace'
import DialogFrame from './DialogFrame.vue'
import KindIcon from './KindIcon.vue'
import MemoryEditor from './MemoryEditor.vue'
import MemoryLinks from './MemoryLinks.vue'
import State from './State.vue'
import TrendChart from './TrendChart.vue'

const props = defineProps<{ source: { id?: number; identity?: Identity } }>()
const detail = useLoad((signal) => post('detail', { id: props.source.id! }, signal), !!props.source.id)
const memory = computed(() => detail.value?.memory)
const members = computed(() => {
  const byId = new Map(detail.value?.speakers?.map((s) => [s.user_id, s]))
  return detail.value?.participants?.map((user_id) => ({ user_id, speaker: byId.get(user_id) }))
})
const editing = ref(!props.source.id)
const dirty = ref(false)
const title = computed(() => (editing.value ? (props.source.id ? '编辑记忆' : '新建记忆') : '记忆详情'))
const historical = computed(() => memory.value && ['superseded', 'expired'].includes(memory.value.state))
const chart = computed(() => {
  const m = memory.value
  if (!m?.half_life) return null
  const span = Math.ceil(m.half_life * 5)
  const days = Array.from({ length: 41 }, (_, i) => (span * i) / 40)
  return {
    labels: days.map((d) => numberText(d, 1) + ' 天'),
    values: days.map((d) => 100 * m.activity * 2 ** (-d / m.half_life!)),
  }
})
const origins: Record<string, string> = {
  auto: '自动提取',
  assistant: '自动提取',
  summary: '情景摘要',
  window: '窗口记忆',
  manual: '手动记录',
  admin: '管理员录入',
  image: '图片描述',
  command: '用户指令',
  web: '控制台',
  import: '数据导入',
  tool: '记忆工具',
}
watch(
  () => props.source,
  (src) => {
    if (src.id) {
      editing.value = false
      dirty.value = false
      void detail.run()
    }
  },
)
async function openGraph(id: number) {
  await close()
  if (!drawer.value) await go('graph', { graphFocus: 'm:memory:' + id })
}
async function close(cancel = false) {
  if (mutation.value) return
  if (dirty.value && !(await confirmAction('舍弃编辑内容？', '已填写但尚未保存的内容会丢失', '舍弃', true)))
    return
  dirty.value = false
  if (cancel && props.source.id) editing.value = false
  else drawer.value = null
}
async function apply(action: BatchAction) {
  const m = memory.value
  if (!m) return
  const message = {
    pin: '已固定',
    unpin: '已解除固定',
    archive: '已归档',
    restore: '已恢复',
    delete: '已彻底删除',
    merge: '已合并',
    scope: '已调整范围',
    importance: '已调整重要性',
  }
  if (
    action === 'delete' &&
    !(await confirmAction(
      '彻底删除这条记忆？',
      memoryOwner(m) +
        '\n「' +
        compact(m.text, 95) +
        '」\n选择任一版本都会删除整条历史版本链，以及关联的来源标识和派生摘要，无法撤销',
      '彻底删除',
      true,
    ))
  )
    return
  await mutate(async () => {
    await post('batch', { ids: [m.id], action, confirm: action === 'delete' })
    notify(message[action])
    if (action === 'delete') drawer.value = null
    else await detail.run()
  })
}
</script>
<template>
  <DialogFrame side :title="title" :busy="mutation" @close="close()">
    <MemoryEditor
      v-if="editing"
      :identity="source.identity"
      :detail="detail.value ?? undefined"
      @dirty="dirty = $event"
    />
    <State
      v-else-if="!memory || !detail.value"
      :busy="detail.busy"
      :error="detail.error"
      @retry="detail.run()"
    />
    <template v-else>
      <div class="stack">
        <div class="row wrap">
          <KindIcon :kind="memory.kind" />
          <div class="grow stack tight">
            <h3>
              {{ types[memory.kind] }} <Pin v-if="memory.pinned" class="accent" aria-label="已固定" />
            </h3>
            <span v-if="detail.value.participants?.length" class="row tight wrap hint">
              <QQBadge :identity="memory" group />
              <span
                >· {{ personaName(memory.persona_id) }} ·
                {{ detail.value.participants.length }} 位关联成员</span
              >
            </span>
            <span v-else-if="isQQ(memory)" class="row tight wrap hint"
              ><QQBadge :identity="memory" /><span>· {{ personaName(memory.persona_id) }}</span
              ><QQBadge v-if="memory.group_id" :identity="memory" group
            /></span>
            <span v-else class="hint">{{ memoryOwner(memory) }}</span>
          </div>
          <span class="badge" :class="memory.state"><i class="dot" />{{ states[memory.state] }}</span>
        </div>
        <p class="body-text pre">{{ memory.text }}</p>
        <dl
          v-if="
            memory.attribute || memory.plan_status || memory.subject_name || memory.subject === 'reported'
          "
          class="kv"
        >
          <template v-if="memory.subject === 'reported'">
            <dt>发言者</dt>
            <dd>
              <QQBadge v-if="isQQ(memory)" :identity="memory" show-id />
              <template v-else>{{ memory.user_id }}</template>
            </dd>
            <dt>当事人</dt>
            <dd>{{ memory.subject_name || '未指明' }}<span class="hint"> · 转述，未经本人确认</span></dd>
          </template>
          <template v-else-if="memory.subject_name">
            <dt>当事人</dt>
            <dd>{{ memory.subject_name }}</dd>
          </template>
          <template v-if="memory.attribute"
            ><dt>关联事实</dt>
            <dd>
              {{
                [
                  speakerLabels[memory.subject] || (memory.subject === 'image' ? '图片描述' : '发言者'),
                  memory.attribute,
                  memory.value,
                ]
                  .filter(Boolean)
                  .join(' · ')
              }}
            </dd></template
          >
          <template v-if="memory.plan_status"
            ><dt>计划进度</dt>
            <dd>
              {{
                memory.plan_status === 'pending' ? '计划中，尚未确认完成' : planStates[memory.plan_status]
              }}
            </dd></template
          >
        </dl>
        <div class="row wrap tight">
          <span class="badge indigo"><Shield />{{ scopes[memory.scope] }}</span>
          <span class="badge">{{ visibilityLabels[memory.visibility] }}</span>
          <span v-if="speakerLabels[memory.subject]" class="badge indigo">{{
            speakerLabels[memory.subject]
          }}</span>
          <span class="badge">{{ origins[memory.source] || memory.source }}</span>
          <span class="hint push">修订 {{ memory.revision }}</span>
        </div>
        <p v-if="detail.value.reason" class="notice"><Sparkles />最近召回 · {{ detail.value.reason }}</p>
        <p v-else class="hint">暂无最近召回原因</p>
        <p v-if="historical" class="notice warning"><Info />历史版本只读。请通过历史版本列表查看后续修订</p>
      </div>
      <section class="inset stack">
        <dl class="metric-grid">
          <div>
            <dt>重要性</dt>
            <dd>{{ percent(memory.importance) }}</dd>
          </div>
          <div>
            <dt>置信度</dt>
            <dd>{{ percent(memory.confidence) }}</dd>
          </div>
          <div>
            <dt>当前活跃度</dt>
            <dd>{{ percent(memory.activity) }}</dd>
          </div>
        </dl>
        <p v-if="['auto', 'window', 'summary', 'assistant'].includes(memory.source)" class="hint">
          置信度反映模型写入时的判断，记忆有误时可以编辑修订
        </p>
        <dl class="kv">
          <dt>动态半衰期</dt>
          <dd>{{ dayText(memory.half_life) }}</dd>
          <dt>强化次数</dt>
          <dd>{{ memory.reinforcements }} 次 · 稳定性 {{ numberText(memory.stability, 2) }} ×</dd>
          <dt>上次有效强化</dt>
          <dd>{{ stamp(memory.reinforced_at) }}</dd>
        </dl>
        <template v-if="chart && !historical">
          <TrendChart
            :labels="chart.labels"
            :series="[{ name: '活跃度', color: 'var(--plot-blue)', values: chart.values }]"
            title="未来活跃度"
            :legend="false"
            :height="136"
            :maximum="100"
            unit="%"
          />
          <p class="hint">按当前半衰期推算，假设之后不再强化</p>
        </template>
        <p v-if="memory.pinned" class="hint">固定后不自然衰减，召回仍取决于相关性和预算</p>
      </section>
      <section class="stack">
        <h3 class="row"><CalendarDays class="accent" />时间信息</h3>
        <dl class="kv">
          <dt>发生时间</dt>
          <dd>{{ stamp(memory.event_at) }}</dd>
          <dt>生效时间</dt>
          <dd>{{ stamp(memory.valid_from) }}</dd>
          <dt>失效时间</dt>
          <dd>{{ memory.valid_to ? stamp(memory.valid_to) : '未设定' }}</dd>
          <dt>创建时间</dt>
          <dd>{{ stamp(memory.created_at) }}</dd>
          <dt>更新时间</dt>
          <dd>{{ stamp(memory.updated_at) }}</dd>
        </dl>
      </section>
      <section v-if="detail.value.entities.length" class="stack">
        <h3>人物与实体</h3>
        <div class="row wrap tight">
          <span v-for="(entity, i) of detail.value.entities" :key="i" class="entity">
            {{ entityKinds[entity.kind] || entity.kind }} · {{ entity.name }}
            {{ entity.relation ? ' / ' + entity.relation : '' }}
          </span>
        </div>
      </section>
      <details class="fold" open>
        <summary><MessageSquareText /> 来源与会话</summary>
        <div class="stack">
          <div v-if="members?.length" class="row wrap">
            <span class="muted">{{ memory.source === 'window' ? '窗口关联成员' : '事件关联成员' }}</span>
            <div v-for="{ user_id, speaker } in members" :key="user_id" class="stack tight">
              <QQBadge v-if="isQQ(memory)" :identity="{ ...memory, user_id }" show-id />
              <span v-else class="badge">{{ user_id }}</span>
              <small v-if="speaker" class="hint"
                >文中为「{{ speaker.label }}」 · {{ stamp(speaker.said_at) }} 发言</small
              >
            </div>
          </div>
          <dl class="kv">
            <template v-for="(name, k) in identityFields" :key="k"
              ><dt>{{ k === 'user_id' && detail.value.participants?.length ? '首位来源用户' : name }}</dt>
              <dd v-if="isQQ(memory) && (k === 'user_id' || (k === 'group_id' && memory.group_id))">
                <QQBadge :identity="memory" :group="k === 'group_id'" show-id />
              </dd>
              <dd v-else-if="k === 'persona_id' && personaName(memory[k]) !== memory[k]">
                {{ personaName(memory[k]) }}<small class="hint"> · 记忆标识 {{ memory[k] }}</small>
              </dd>
              <dd v-else>{{ memory[k] || '—' }}</dd></template
            >
          </dl>
        </div>
      </details>
      <details class="fold" :open="!!detail.value.versions.length">
        <summary>
          <History /> 历史版本 <small>{{ detail.value.versions.length }} 条</small>
        </summary>
        <MemoryLinks v-if="detail.value.versions.length" :items="detail.value.versions" status />
        <p v-else class="hint">暂无其他版本</p>
      </details>
      <section class="stack tight">
        <div class="row between wrap">
          <h3>关联记忆</h3>
          <button
            v-if="current !== 'graph' && !historical && memory.state !== 'archived'"
            type="button"
            class="link"
            :disabled="mutation"
            @click="openGraph(memory.id)"
          >
            <Network />查看关系图谱
          </button>
        </div>
        <MemoryLinks v-if="detail.value.related.length" :items="detail.value.related" owner />
        <p v-else class="hint">暂无直接关联的记忆</p>
      </section>
    </template>
    <template #footer>
      <template v-if="editing">
        <button type="button" class="btn" :disabled="mutation" @click="close(true)">取消</button>
        <button type="submit" form="memory-form" class="btn primary" :disabled="mutation">
          <Save />保存记忆
        </button>
      </template>
      <template v-else-if="memory">
        <button
          type="button"
          class="icon-btn ghost danger"
          title="彻底删除"
          aria-label="彻底删除"
          :disabled="mutation"
          @click="apply('delete')"
        >
          <Trash2 />
        </button>
        <span class="push" />
        <template v-if="!historical">
          <button
            type="button"
            class="btn"
            :disabled="mutation"
            @click="apply(memory.pinned ? 'unpin' : 'pin')"
          >
            <PinOff v-if="memory.pinned" /><Pin v-else />{{ memory.pinned ? '解除固定' : '固定' }}
          </button>
          <button
            v-if="memory.state === 'archived'"
            type="button"
            class="btn"
            :disabled="mutation"
            @click="apply('restore')"
          >
            <ArchiveRestore />恢复
          </button>
          <button v-else type="button" class="btn" :disabled="mutation" @click="apply('archive')">
            <Archive />归档
          </button>
          <button type="button" class="btn primary" :disabled="mutation" @click="editing = true">
            <Pencil />编辑
          </button>
        </template>
      </template>
    </template>
  </DialogFrame>
</template>
<style scoped>
.body-text {
  font-size: 16px;
  line-height: 1.75;
}
h3 .lucide {
  width: 15px;
  height: 15px;
}
.entity {
  font-size: 13px;
  padding: 4px 9px;
  background: var(--teal-bg);
  color: var(--teal);
  border-radius: 8px;
}
.metric-grid {
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 8px;
}
.metric-grid dd {
  font-size: 20px;
}
.icon-btn.danger {
  color: var(--red);
}
@media (max-width: 410px) {
  .btn {
    padding-inline: 9px;
  }
  .btn .lucide {
    display: none;
  }
}
</style>
