<script setup lang="ts">
import QQBadge from './QQBadge.vue'
import { isQQ, qqName } from '../qq'
import { computed, ref, watch } from 'vue'
import {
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
  TrendingDown,
  Trash2,
  UserRound,
  UsersRound,
} from '@lucide/vue'
import { batchSelection, post, useLoad } from '../api'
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
const nextStage = computed(() => {
  const m = memory.value
  if (!m?.half_life || historical.value || m.pinned || m.state === 'dormant') return
  const fade = m.state === 'active'
  const time = m.reinforced_at + m.half_life * (fade ? 1 : 3) * 86400
  if ((m.deadline && time >= m.deadline) || (m.valid_to && time >= m.valid_to)) return
  return { label: fade ? '预计淡化' : '预计休眠', time }
})
const scores = computed(() => {
  const m = memory.value
  return m
    ? [
        { name: '重要性', value: m.importance, color: 'var(--plot-blue)' },
        { name: '置信度', value: m.confidence, color: 'var(--plot-purple)' },
        { name: '当前活跃度', value: m.activity, color: 'var(--plot-teal)' },
      ]
    : []
})
const horizon = ref(0)
const chart = computed(() => {
  const m = memory.value
  if (!m || historical.value || (!m.pinned && !m.half_life)) return null
  const half = m.pinned ? null : m.half_life
  // Match the live exponential decay using the server's effective half-life,
  // which already includes the stability multiplier and its configured cap.
  const left = m.deadline ? Math.max(0, (m.deadline - Date.now() / 1000) / 86400) : Infinity
  const span = half ? Math.min(left, horizon.value || half * 5) : 30
  const days = Array.from({ length: 41 }, (_, i) => (span * i) / 40)
  return {
    limited: span === left,
    labels: days.map((d) => (d ? dayText(d) : '现在')),
    values: days.map((d) => 100 * m.activity * (half ? 2 ** (-d / half) : 1)),
  }
})
const origins: Record<string, string> = {
  auto: '自动提取',
  assistant: '自动提取',
  summary: '情景摘要',
  window: '窗口记忆',
  admin_window: '窗口记忆 · 已修订',
  admin_summary: '情景摘要 · 已修订',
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
    horizon.value = 0
    dirty.value = false
    editing.value = !src.id
    if (src.id) void detail.run()
    else detail.value = null
  },
)
async function openGraph(id: number) {
  const persona_id = memory.value?.persona_id
  await close()
  if (!drawer.value) await go('graph', { graphFocus: 'm:memory:' + id, filters: { persona_id } })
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
    await post('batch', { ...batchSelection([m]), action, confirm: action === 'delete' })
    notify(message[action])
    if (action === 'delete') drawer.value = null
    else await detail.run(true)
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
      <div class="stack memory-front">
        <div class="row who">
          <QQBadge
            v-if="isQQ(memory)"
            photo-only
            :identity="memory"
            :group="!!detail.value.participants?.length && !!memory.group_id"
            :size="43"
          />
          <span class="avatar" v-else aria-hidden="true"
            ><UsersRound v-if="memory.group_id" /><UserRound v-else
          /></span>
          <div class="grow">
            <h3 class="row wrap tight">
              <span class="ellipsis" v-if="detail.value.participants?.length && memory.group_id"
                >群 {{ qqName(memory, true) }}</span
              >
              <template v-else>
                <span class="ellipsis">{{ qqName(memory) || '未指定用户' }}</span>
                <span v-if="memory.group_id" class="badge ellipsis">群 {{ qqName(memory, true) }}</span>
              </template>
              <Pin v-if="memory.pinned" class="accent" aria-label="已固定" />
            </h3>
            <div class="byline muted">
              <span class="ellipsis" :title="memory.persona_id">{{ personaName(memory.persona_id) }}</span>
              <span v-if="detail.value.participants?.length"
                >· {{ detail.value.participants.length }} 位关联成员</span
              >
              <time :title="'更新于 ' + stamp(memory.updated_at)"
                >· {{ stamp(memory.updated_at, 'short') }}</time
              >
            </div>
          </div>
          <span class="badge" :class="memory.state"><i class="dot" />{{ states[memory.state] }}</span>
        </div>
        <article class="memory-note" :class="memory.kind">
          <h3 class="row tight">
            <KindIcon :kind="memory.kind" />{{ types[memory.kind] || memory.kind }}
            <span class="hint push">修订 {{ memory.revision }}</span>
          </h3>
          <p class="body-text pre">{{ memory.text }}</p>
        </article>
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
        </div>
        <p v-if="detail.value.reason" class="recall-reason">
          <Sparkles />最近召回 · {{ detail.value.reason }}
        </p>
        <p v-else class="hint">暂无最近召回原因</p>
        <p v-if="historical" class="notice warning"><Info />历史版本只读。请通过历史版本列表查看后续修订</p>
      </div>
      <section class="stack">
        <dl class="metric-grid">
          <div v-for="score in scores" :key="score.name" :style="{ '--meter': score.color }">
            <dt>{{ score.name }}</dt>
            <dd>{{ percent(score.value) }}</dd>
            <dd class="meter" aria-hidden="true"><span :style="{ width: percent(score.value) }"></span></dd>
          </div>
        </dl>
        <p v-if="['auto', 'window', 'summary', 'assistant'].includes(memory.source)" class="hint">
          置信度反映模型写入时的判断，记忆有误时可以编辑修订
        </p>
        <div v-if="chart" class="decay stack">
          <div class="row between wrap">
            <h3 class="row"><TrendingDown class="accent" />遗忘衰减曲线</h3>
            <span class="badge" :class="memory.pinned ? 'teal' : 'indigo'">{{
              memory.pinned ? '已固定 · 不衰减' : '半衰期 ' + dayText(memory.half_life)
            }}</span>
          </div>
          <div v-if="!memory.pinned" class="row horizon between wrap">
            <div v-rail class="segment" role="group" aria-label="查看活跃度趋势">
              <UiButton
                v-for="n in [0, 30, 90, 180]"
                :key="n"
                :aria-pressed="horizon === n"
                :class="{ active: horizon === n }"
                @click="horizon = n"
              >
                {{ n ? n + ' 天' : '全程' }}
              </UiButton>
            </div>
            <span v-if="chart.limited">曲线截至预计删除日</span>
            <span v-else-if="horizon"
              >期末约 <strong>{{ percent((chart.values.at(-1) ?? 0) / 100) }}</strong></span
            >
          </div>
          <TrendChart
            :labels="chart.labels"
            :series="[
              {
                name: '活跃度',
                color: memory.pinned ? 'var(--plot-teal)' : 'var(--plot-blue)',
                values: chart.values,
              },
            ]"
            title="未来活跃度"
            :legend="false"
            :height="155"
            :maximum="100"
            unit="%"
          />
          <p class="hint">
            <template v-if="memory.pinned">固定记忆持续保留，召回按相关性和预算选择</template>
            <template v-else-if="chart.limited">曲线按当前活跃度和半衰期推算，固定后可长期保留</template>
            <template v-else
              >按当前半衰期估算，{{ dayText(memory.half_life) }}后活跃度约为
              {{ percent(memory.activity / 2) }}</template
            >
            <template v-if="memory.valid_to"> · 有效期至 {{ stamp(memory.valid_to) }}</template>
          </p>
        </div>
        <dl class="kv">
          <template v-if="!chart">
            <dt>动态半衰期</dt>
            <dd>{{ dayText(memory.half_life) }}</dd>
          </template>
          <dt>强化次数</dt>
          <dd>{{ memory.reinforcements }} 次 · 稳定性 {{ numberText(memory.stability, 2) }} ×</dd>
          <template v-if="nextStage">
            <dt>{{ nextStage.label }}</dt>
            <dd>{{ stamp(nextStage.time) }}</dd>
          </template>
          <dt>预计删除</dt>
          <dd>{{ memory.deadline ? stamp(memory.deadline) : '持续保留' }}</dd>
          <dt>上次有效强化</dt>
          <dd>{{ stamp(memory.reinforced_at) }}</dd>
        </dl>
      </section>
      <details class="fold">
        <summary>
          <CalendarDays />时间信息 <small>{{ stamp(memory.event_at, 'short') }}</small>
        </summary>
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
      </details>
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
            <span class="muted">{{
              ['window', 'admin_window'].includes(memory.source) ? '窗口关联成员' : '事件关联成员'
            }}</span>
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
          <UiButton
            v-if="current !== 'graph' && !historical"
            type="button"
            class="link"
            :disabled="mutation"
            @click="openGraph(memory.id)"
          >
            <Network />查看关系图谱
          </UiButton>
        </div>
        <MemoryLinks v-if="detail.value.related.length" :items="detail.value.related" owner />
        <p v-else class="hint">暂无直接关联的记忆</p>
      </section>
    </template>
    <template #footer>
      <template v-if="editing">
        <UiButton type="button" class="btn" :disabled="mutation" @click="close(true)">取消</UiButton>
        <UiButton type="submit" form="memory-form" class="btn primary" :disabled="mutation">
          <Save />保存记忆
        </UiButton>
      </template>
      <template v-else-if="memory">
        <UiButton
          type="button"
          class="icon-btn ghost danger"
          title="彻底删除"
          aria-label="彻底删除"
          :disabled="mutation"
          @click="apply('delete')"
        >
          <Trash2 />
        </UiButton>
        <span class="push" />
        <template v-if="!historical">
          <UiButton
            type="button"
            class="btn"
            :disabled="mutation"
            @click="apply(memory.pinned ? 'unpin' : 'pin')"
          >
            <PinOff v-if="memory.pinned" /><Pin v-else />{{ memory.pinned ? '解除固定' : '固定' }}
          </UiButton>
          <UiButton type="button" class="btn primary" :disabled="mutation" @click="editing = true">
            <Pencil />编辑
          </UiButton>
        </template>
      </template>
    </template>
  </DialogFrame>
</template>
<style scoped>
.memory-front {
  gap: 13px;
}
.avatar {
  display: grid;
  place-items: center;
  width: 43px;
  height: 43px;
  border-radius: 50%;
  background: var(--blue-bg);
  color: var(--blue);
  flex: none;
}
.avatar .lucide {
  width: 22px;
  height: 22px;
}
.byline {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 3px 6px;
  margin-top: 4px;
  font-size: 12px;
}
.byline time {
  white-space: nowrap;
}
.memory-note {
  --paper: var(--tint);
  --pencil: var(--brand);
  padding: 15px 18px 17px;
  border-radius: 18px;
  background: color-mix(in srgb, var(--paper) 73%, var(--surface));
}
.memory-note h3 {
  color: var(--pencil);
  font-size: 14px;
  margin-bottom: 7px;
}
.memory-note .hint {
  color: var(--pencil);
  font-size: 12px;
  font-weight: 520;
}
.memory-note .icon-tile {
  width: auto;
  height: auto;
  background: transparent;
}
.memory-note :deep(.icon-tile .lucide) {
  width: 17px;
  height: 17px;
}
.body-text {
  font-size: 16px;
  font-weight: 510;
  line-height: 1.75;
}
.memory-note:is(.episode, .summary) {
  --paper: var(--purple-bg);
  --pencil: var(--purple);
}
.memory-note:is(.profile, .status) {
  --paper: var(--blue-bg);
  --pencil: var(--blue);
}
.memory-note:is(.relation, .plan) {
  --paper: var(--teal-bg);
  --pencil: var(--teal);
}
.memory-note:is(.fact, .important) {
  --paper: var(--amber-bg);
  --pencil: var(--amber);
}
.memory-note.emotion {
  --paper: var(--red-bg);
  --pencil: var(--red);
}
.recall-reason {
  font-size: 13px;
  display: flex;
  align-items: baseline;
  gap: 7px;
  color: var(--brand);
}
.recall-reason .lucide {
  align-self: flex-start;
  flex: none;
  margin-top: 2px;
  width: 16px;
  height: 16px;
}
.horizon {
  font-size: 13px;
  gap: 10px;
}
.horizon strong {
  color: var(--brand);
  font-size: 14px;
}
.horizon .segment button {
  font-size: 12px;
  min-height: 30px;
  padding: 4px 10px;
}
@media (max-width: 410px) {
  .memory-front {
    gap: 11px;
  }
  .memory-note {
    padding: 13px 15px;
  }
  .horizon .segment button {
    padding: 5px 9px;
  }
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
  gap: clamp(10px, 3.2vw, 22px);
  padding: clamp(13px, 3vw, 19px);
  border: 1px solid var(--line);
  border-radius: 18px;
}
.metric-grid dt {
  font-size: 13px;
}
.metric-grid dd {
  font-size: 22px;
}
.metric-grid > div {
  min-width: 0;
}
.metric-grid .meter {
  margin-top: 7px;
  height: 6px;
  border-radius: 10px;
  background: color-mix(in srgb, var(--meter) 17%, var(--surface));
}
.meter span {
  display: block;
  height: 100%;
  border-radius: inherit;
  background: var(--meter);
  transition: width 0.4s var(--ease-smooth);
}
.decay {
  border-top: 1px solid var(--line);
  padding-top: 17px;
  gap: 13px;
}
.decay h3 svg {
  width: 18px;
  height: 18px;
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
