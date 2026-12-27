<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ArrowRight, Link2, RefreshCw, ShieldAlert, BadgeCheck } from '@lucide/vue'
import { post, useLoad, explain } from '../api'
import { numberText } from '../format'
import { confirmAction, mutate, mutation, notify } from '../workspace'
import type { PersonaEntry } from '../types'
import DialogFrame from './DialogFrame.vue'
import Choice from './Choice.vue'
import State from './State.vue'

const emit = defineEmits<{ close: [] }>()
const directory = useLoad((signal) => post('personas', {}, signal))
const from = ref('')
const to = ref('')
const separate = ref(false)
const error = ref('')
function occupied(entry: PersonaEntry) {
  return !!(entry.memories || entry.evidence || entry.profiles)
}
function option(entry: PersonaEntry) {
  return {
    value: entry.slot,
    label: entry.name + (entry.active ? '' : '（未绑定）'),
    hint:
      (entry.name !== entry.slot || !entry.active ? '记忆标识 ' + entry.slot + ' · ' : '') +
      numberText(entry.memories) +
      ' 条记忆 · 待整理 ' +
      numberText(entry.pending) +
      ' 条',
  }
}
function counts(entry: PersonaEntry) {
  return (
    numberText(entry.memories) +
    ' 条记忆、' +
    numberText(entry.evidence) +
    ' 条来源标识、' +
    numberText(entry.profiles) +
    ' 份档案'
  )
}
const sources = computed(() => directory.value?.items.filter(occupied) ?? [])
const targets = computed(
  () => directory.value?.items.filter((e) => e.active && e.slot !== from.value) ?? [],
)
const source = computed(() => sources.value.find((e) => e.slot === from.value))
const target = computed(() => targets.value.find((e) => e.slot === to.value))
const needsConsent = computed(() => target.value && occupied(target.value))
const ready = computed(() => source.value && target.value && (!needsConsent.value || separate.value))
watch(from, () => {
  to.value = ''
})
watch([from, to], () => {
  separate.value = false
  error.value = ''
})
async function reload() {
  from.value = ''
  to.value = ''
  error.value = ''
  await directory.run()
}
async function apply() {
  const a = source.value,
    b = target.value
  if (!a || !b || !ready.value || mutation.value) return
  const notice = [
    '将「' + option(a).label + '」的 ' + counts(a) + ' 绑定到「' + b.name + '」，涉及所有用户和会话',
    '记忆标识「' + a.slot + '」保持不变',
    '原访问范围、来源、用户授权和保留期限继续有效',
    a.active ? '原人格将从空白开始记录新对话' : '',
    occupied(b) ? '目标原有的 ' + counts(b) + ' 将单独保留为未绑定，可重新绑定' : '',
  ]
    .filter(Boolean)
    .join('\n')
  if (!(await confirmAction('确认重新绑定人格？', notice, '确认绑定', false, '绑定'))) return
  await mutate(async () => {
    try {
      const result = await post('rebind_persona', {
        source: a.slot,
        target: b.slot,
        source_version: a.version,
        target_version: b.version,
        keep_separate: !!needsConsent.value && separate.value,
        confirm: true,
      })
      notify(result.message)
      emit('close')
    } catch (e) {
      error.value = explain(e)
      throw e
    }
  })
}
</script>
<template>
  <DialogFrame class="catalog" title="人格绑定" wide :busy="mutation" @close="emit('close')">
    <p class="notice info">
      <BadgeCheck />同一人格改名后，记忆自动跟随。删除重建或换用其他人格时，可手动绑定
    </p>
    <State
      v-if="directory.busy || directory.error"
      :error="directory.error"
      :busy="directory.busy"
      @retry="reload"
      compact
    />
    <State
      v-else-if="!sources.length"
      compact
      title="暂无可绑定的数据"
      hint="采集消息、建立档案或写入记忆后即可选择来源"
    />
    <div v-else class="stack">
      <div class="pair">
        <label class="field"
          >记忆来源<Choice
            v-model="from"
            :options="sources.map(option)"
            placeholder="选择原人格"
            :disabled="mutation"
        /></label>
        <ArrowRight aria-hidden="true" class="accent" />
        <label class="field"
          >目标人格<Choice
            v-model="to"
            :options="targets.map(option)"
            placeholder="选择当前人格"
            :disabled="!source || mutation || !targets.length"
        /></label>
      </div>
      <p v-if="source && !targets.length" class="hint">
        没有其他可选人格，请先在 AstrBot 创建或启用目标人格，再刷新列表
      </p>
      <section aria-label="绑定预览" class="preview stack">
        <div class="row between wrap">
          <strong>绑定预览</strong><span class="badge indigo">全部用户和会话</span>
        </div>
        <dl class="totals">
          <div>
            <dt>记忆与版本</dt>
            <dd>{{ source ? numberText(source.memories) : '—' }}</dd>
          </div>
          <div>
            <dt>来源标识</dt>
            <dd>{{ source ? numberText(source.evidence) : '—' }}</dd>
          </div>
          <div>
            <dt>待整理</dt>
            <dd>{{ source ? numberText(source.pending) : '—' }}</dd>
          </div>
          <div>
            <dt>人物档案</dt>
            <dd>{{ source ? numberText(source.profiles) : '—' }}</dd>
          </div>
        </dl>
        <p v-if="source" class="hint">
          记忆标识「{{ source.slot }}」保持不变，来源、访问范围和有效期不变<span v-if="source.active"
            >。原人格之后会从空白开始记录</span
          >
        </p>
        <p v-else class="hint">
          先选记忆来源，查看会跟随人格迁移的内容。再选目标人格，核对两边已有的记录。
        </p>
        <p class="hint">原本允许跨人格读取的记忆，仍按原来的授权生效</p>
        <p v-if="source?.linked" class="hint">
          包含 {{ source ? numberText(source.linked) : '—' }} 份已关联账号的档案，已有授权会随记忆一起保留
        </p>
      </section>
      <template v-if="target && needsConsent">
        <p class="notice warning">
          <ShieldAlert />「{{ target.name }}」已有
          {{ counts(target) }}。绑定后，目标原有数据将单独保留，可从「记忆来源」再次绑定。不会自动合并或删除
        </p>
        <label class="check"
          ><UiInput
            type="checkbox"
            v-model="separate"
            :disabled="mutation"
          />确认单独保留目标原有数据</label
        >
      </template>
      <p v-if="error" role="alert" class="notice danger">{{ error }}</p>
    </div>
    <template #footer>
      <UiButton type="button" class="btn ghost" :disabled="directory.busy || mutation" @click="reload">
        <RefreshCw />刷新列表
      </UiButton>
      <UiButton
        type="button"
        class="btn primary"
        :disabled="!ready || directory.busy || mutation || !!error"
        @click="apply"
      >
        <Link2 />重新绑定
      </UiButton>
    </template>
  </DialogFrame>
</template>
<style scoped>
.pair {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto minmax(0, 1fr);
  align-items: end;
  gap: 12px;
}
.pair > svg {
  align-self: end;
  margin-bottom: 12px;
}
.preview {
  background: var(--subtle);
  border-radius: 14px;
  padding: 16px;
  gap: 12px;
  overflow-wrap: anywhere;
}
.totals {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px;
}
.totals dt {
  font-size: 13px;
  color: var(--muted);
}
.totals dd {
  font-size: 19px;
  font-weight: 650;
  font-variant-numeric: tabular-nums;
  margin-top: 4px;
}
@media (max-width: 500px) {
  .pair {
    grid-template-columns: minmax(0, 1fr);
  }
  .pair > svg {
    display: none;
  }
  .totals {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
</style>
