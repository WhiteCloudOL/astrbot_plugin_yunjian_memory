<script setup lang="ts">
import Choice from '../components/Choice.vue'

import { computed, onBeforeUnmount, ref, shallowRef } from 'vue'
import { Download, FileUp, Info, LoaderCircle } from '@lucide/vue'
import { download, explain, post, readJsonFile } from '../api'
import { compact, identityOf, inputDate, memoryOwner, numberText } from '../format'
import {
  identityFields,
  planStates,
  scopes,
  types,
  speakerLabels,
  type Imported,
  type MemoryFilter,
} from '../types'
import { confirmAction, mutate, mutation, notify } from '../workspace'
import DialogFrame from './DialogFrame.vue'

const props = defineProps<{
  filters: MemoryFilter
  total: number
  selected: number[]
  importing: boolean
}>()
const emit = defineEmits<{ close: [] }>()
const format = ref<'json' | 'jsonl'>('json')
const picked = shallowRef<Imported[]>([])
const omitted = ref(0)
const error = ref('')
const busy = ref(false)
const progress = ref(0)
const target = ref(props.selected.length ? 'selected' : 'all')
const total = computed(() => (target.value === 'selected' ? props.selected.length : props.total))
let cancelled = false
onBeforeUnmount(() => (cancelled = true))

async function load(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file) return
  picked.value = []
  omitted.value = 0
  error.value = ''
  busy.value = true
  try {
    const data = await readJsonFile(file, 1024 * 1024, /\.jsonl$/i.test(file.name))
    if (!Array.isArray(data) || !data.length || data.length > 100)
      throw new Error('每次请导入 1 至 100 条记忆')
    for (const row of data) {
      if (
        !row ||
        typeof row !== 'object' ||
        typeof row.text !== 'string' ||
        !row.text.trim() ||
        [...row.text].length > 2000 ||
        typeof row.kind !== 'string' ||
        !Object.hasOwn(types, row.kind) ||
        typeof row.scope !== 'string' ||
        !Object.hasOwn(scopes, row.scope) ||
        !Object.keys(identityFields).every(
          (k) => typeof row[k] === 'string' && [...row[k]].length <= 256,
        ) ||
        !['user_id', 'persona_id', 'platform_id', 'adapter_id', 'bot_id'].every((k) => row[k].trim()) ||
        !Number.isFinite(row.importance) ||
        row.importance < 0 ||
        row.importance > 1 ||
        !Number.isFinite(row.event_at) ||
        row.event_at < 0 ||
        row.event_at > 32503680000 ||
        typeof row.pinned !== 'boolean' ||
        typeof row.plan_status !== 'string' ||
        (row.plan_status && !Object.hasOwn(planStates, row.plan_status))
      ) {
        throw new Error('文件存在无效的身份或记忆字段，请使用当前版本导出的文件')
      }
    }
    const eligible = data.filter((row) => ['active', 'fading', 'dormant'].includes(row.state))
    omitted.value = data.length - eligible.length
    if (!eligible.length)
      throw new Error('没有可导入的当前记录，请排除已替代、已失效、归档和缺少状态的记录')
    picked.value = eligible.map((row: Imported) => ({
      ...identityOf(row),
      subject: row.subject || 'self',
      subject_name: row.subject_name || '',
      text: row.text,
      kind: row.kind,
      scope: row.scope,
      importance: row.importance,
      pinned: row.pinned,
      event_at: row.event_at,
      plan_status: row.plan_status,
      state: row.state,
    }))
  } catch (e) {
    error.value = explain(e)
    input.value = ''
  } finally {
    busy.value = false
  }
}

async function importRows() {
  if (
    !picked.value.length ||
    !(await confirmAction(
      '导入 ' + picked.value.length + ' 条记忆？',
      '仅导入已核实来源的事实。请确认预览中的用户归属和记忆范围',
      '导入',
    ))
  )
    return
  await mutate(async () => {
    const { count } = await post('import', { items: picked.value, confirm: true })
    notify('已导入 ' + count + ' 条记忆')
    emit('close')
  })
}

async function exportRows() {
  busy.value = true
  cancelled = false
  error.value = ''
  progress.value = 0
  const json = format.value === 'json'
  const parts: BlobPart[] = json ? ['['] : []
  const ids = new Set<number>()
  let size = 0
  try {
    const filters = target.value === 'selected' ? { ids: props.selected } : props.filters
    let page = 1
    while (ids.size < total.value) {
      const result = await post('export', { ...filters, page, size: 100 })
      if (cancelled) return
      if (result.total !== total.value || !result.items.length || result.page !== page)
        throw new Error('记忆数量已变化。请刷新列表后重试')
      const previous = ids.size
      for (const m of result.items) ids.add(m.id)
      if (ids.size !== previous + result.items.length || ids.size > total.value)
        throw new Error('导出期间记录顺序发生变化，请刷新后重试')
      const rows = result.items.map((item) => JSON.stringify(item)).join(json ? ',' : '\n')
      const part = new Blob([previous ? (json ? ',' : '\n') : '', rows])
      size += part.size
      if (size > 64 * 1024 * 1024) throw new Error('本次导出超过 64 MiB，请使用筛选条件分批导出')
      parts.push(part)
      progress.value = ids.size
      page++
    }
    if (json) parts.push(']')
    if (!cancelled) {
      download(
        'yunjian-' + inputDate() + '.' + format.value,
        parts,
        json ? 'application/json' : 'application/x-ndjson',
      )
      notify('已生成 ' + numberText(ids.size) + ' 条记忆的导出文件')
      emit('close')
    }
  } catch (e) {
    error.value = explain(e)
  } finally {
    busy.value = false
  }
}
</script>
<template>
  <DialogFrame
    :class="{ catalog: importing }"
    style="--catalog-height: 520px"
    :title="importing ? '导入记忆' : '导出记忆'"
    :busy="mutation"
    @close="emit('close')"
  >
    <template v-if="importing">
      <p class="hint">
        请选择云笺导出的 UTF-8 JSON 或 JSONL 文件。一次最多 100 条、1 MiB，只导入当前事实和身份
      </p>
      <label class="field"
        >记忆文件<UiFile type="file" accept=".json,.jsonl" :disabled="busy || mutation" @change="load"
      /></label>
      <section class="stack tight" v-if="picked.length">
        <p v-if="omitted" class="notice warning">
          已排除 {{ omitted }} 条非当前或缺少状态的记录，以免覆盖现有偏好
        </p>
        <p v-if="picked.some((m) => m.scope !== 'session' || m.group_id)" class="notice warning">
          含共享范围的记忆，可能被其他人格或用户读取，请仔细核对
        </p>
        <h3>导入预览 · {{ picked.length }} 条</h3>
        <article v-for="(m, i) in picked" :key="i" class="inset stack tight">
          <strong>{{ memoryOwner(m) }}</strong>
          <small class="muted"
            >{{ m.platform_id }} · {{ m.adapter_id }} · {{ m.bot_id }} · {{ scopes[m.scope] }}</small
          >
          <p>
            <span v-if="speakerLabels[m.subject]" class="badge">{{ speakerLabels[m.subject] }}</span>
            {{ compact(m.text, 90) }}
          </p>
        </article>
      </section>
    </template>
    <template v-else>
      <p class="notice warning">
        <Info />导出文件含记忆正文与身份，请妥善保管。大文件需按每批 100 条、1 MiB 以内拆分后再导入
      </p>
      <label class="field"
        >导出范围<Choice
          v-model="target"
          :disabled="busy"
          :options="[
            ...(selected.length ? [{ value: 'selected', label: '已选 ' + selected.length + ' 条' }] : []),
            {
              value: 'all',
              label: '当前筛选的全部 ' + numberText(props.total) + ' 条',
              disabled: !!filters.semantic,
            },
          ]"
      /></label>
      <p class="hint" v-if="filters.semantic">语义排序可能随模型变化，请先勾选要导出的记录</p>
      <div v-rail class="segment">
        <UiButton type="button" :aria-pressed="format === 'json'" :disabled="busy" @click="format = 'json'">
          JSON
        </UiButton>
        <UiButton
          type="button"
          :aria-pressed="format === 'jsonl'"
          :disabled="busy"
          @click="format = 'jsonl'"
        >
          JSONL
        </UiButton>
      </div>
      <p class="row hint" role="status">
        <template v-if="busy"
          ><LoaderCircle class="spin" />正在读取 {{ numberText(progress) }} /
          {{ numberText(total) }}</template
        >
        <template v-else>{{
          format === 'json' ? '所有记录保存为一个 JSON 数组' : '每行保存一条 JSON 记录'
        }}</template>
      </p>
    </template>
    <p v-if="error" class="notice danger" role="alert">{{ error }}</p>
    <template #footer>
      <UiButton type="button" class="btn" :disabled="mutation" @click="emit('close')">取消</UiButton>
      <UiButton
        type="button"
        v-if="importing"
        class="btn primary"
        :disabled="!picked.length || mutation || busy"
        @click="importRows"
      >
        <FileUp />确认导入
      </UiButton>
      <UiButton
        type="button"
        v-else
        class="btn primary"
        :disabled="busy || !total || (target === 'all' && filters.semantic)"
        @click="exportRows"
      >
        <Download />下载文件
      </UiButton>
    </template>
  </DialogFrame>
</template>
