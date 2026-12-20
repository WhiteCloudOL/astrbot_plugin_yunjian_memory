<script setup lang="ts">
import { onMounted, ref, shallowRef } from 'vue'
import { Archive, Download, RefreshCw, Shield, Trash2 } from '@lucide/vue'
import { download, explain, post } from '../api'
import { confirmAction, notify, personaOptions } from '../workspace'
import type { RoleFact } from '../types'
import Choice from './Choice.vue'
import DialogFrame from './DialogFrame.vue'

const emit = defineEmits<{ close: [] }>()
const persona = ref('')
const caller = ref('')
const sources = ref<string[]>([])
const kind = ref('')
const query = ref('')
const items = shallowRef<RoleFact[]>([])
const next = ref<string | null>(null)
const busy = ref(false)
const error = ref('')
const names = { event: '活动', work: '作品', diary: '日记' }
const applied = shallowRef({ persona_id: '', caller: '', kind: '', q: '' })
async function load(append = false) {
  if (busy.value) return
  busy.value = true
  error.value = ''
  if (!append)
    applied.value = { persona_id: persona.value, caller: caller.value, kind: kind.value, q: query.value }
  try {
    const data = await post('role_facts', {
      ...applied.value,
      after: append ? (next.value ?? '') : '',
      limit: 20,
    })
    items.value = append ? [...items.value, ...data.items] : data.items
    next.value = data.next_cursor
    sources.value = data.sources ?? []
  } catch (err) {
    error.value = explain(err)
  } finally {
    busy.value = false
  }
}
async function change(row: RoleFact, action: 'archive' | 'restore' | 'delete' | 'restrict') {
  const labels = { archive: '归档', restore: '恢复', delete: '彻底删除', restrict: '限制为私聊' }
  if (!(await confirmAction(labels[action], row.title, labels[action], action === 'delete'))) return
  busy.value = true
  try {
    const result = await post('role_fact_action', {
      receipt: row.receipt,
      revision: row.revision,
      updated_at: row.updated_at,
      action,
      confirm: true,
    })
    notify(result.message)
  } catch (err) {
    notify(explain(err), true)
  } finally {
    busy.value = false
    await load()
  }
}
async function exportFacts() {
  if (busy.value) return
  busy.value = true
  try {
    const rows: RoleFact[] = []
    let after = ''
    do {
      const page = await post('role_facts', { ...applied.value, after, limit: 100 })
      rows.push(...page.items)
      after = page.next_cursor ?? ''
      if (rows.length >= 10000 && after) throw new Error('筛选结果过多，请缩小导出范围')
    } while (after)
    download('yunjian-role-life.json', [JSON.stringify(rows, null, 2)])
  } catch (err) {
    notify(explain(err), true)
  } finally {
    busy.value = false
  }
}
onMounted(() => load())
</script>
<template>
  <DialogFrame title="角色生活事实" wide :busy="busy" @close="emit('close')">
    <p class="muted">来自已授权插件的角色活动、作品和日记，独立归属到人格</p>
    <form class="stack" @submit.prevent="load()">
      <div class="row wrap role-filters">
        <label class="field"
          ><span>人格</span
          ><Choice v-model="persona" aria-label="角色事实人格" :options="personaOptions()" searchable
        /></label>
        <label class="field"
          ><span>类型</span
          ><Choice v-model="kind" aria-label="角色事实类型" :options="{ '': '全部类型', ...names }"
        /></label>
        <label class="field"
          ><span>来源插件</span
          ><Choice
            v-model="caller"
            aria-label="角色事实来源"
            :options="[
              { value: '', label: '全部插件' },
              ...sources.map((source) => ({ value: source, label: source })),
            ]"
            searchable
        /></label>
      </div>
      <div class="row wrap">
        <label class="search grow"
          ><input
            v-model.trim="query"
            type="search"
            placeholder="搜索角色事实"
            aria-label="搜索角色事实"
            maxlength="256" /></label
        ><button class="btn primary" :disabled="busy">搜索</button
        ><button class="btn" type="button" :disabled="busy" @click="exportFacts"><Download />导出</button>
      </div>
    </form>
    <p v-if="error" role="alert" class="muted">{{ error }}</p>
    <p v-else-if="!items.length" class="muted">{{ busy ? '正在读取…' : '暂无角色生活事实' }}</p>
    <article v-for="row in items" :key="row.receipt" class="panel role-fact stack">
      <div class="row wrap between">
        <strong>{{ row.title }}</strong>
        <div class="row wrap">
          <span class="badge indigo">{{ names[row.kind] }}</span><span class="badge">{{
            row.visibility === 'public' ? '私聊与群聊' : '私聊'
          }}</span
          ><span v-if="row.state === 'archived'" class="badge">已归档</span>
        </div>
      </div>
      <p class="fact-copy">{{ row.summary }}</p>
      <div class="muted fact-meta">
        {{ row.persona_name }} · {{ row.caller }} · {{ row.source_world }} · 修订 {{ row.revision }}
      </div>
      <div class="muted fact-meta">
        {{ new Date(row.occurred_at * 1000).toLocaleString('zh-CN', { timeZone: row.timezone }) }} ·
        {{ row.timezone }}<template v-if="row.location"> · {{ row.location }}</template
        ><template v-if="row.scope === 'bot'">
          · {{ row.platform_id }} / {{ row.adapter_id }} / {{ row.bot_id }}</template
        >
      </div>
      <div v-if="row.start_at != null || row.end_at != null" class="muted fact-meta">
        <span v-if="row.start_at != null"
          >开始
          {{ new Date(row.start_at * 1000).toLocaleString('zh-CN', { timeZone: row.timezone }) }}</span
        >
        <span v-if="row.end_at != null">
          · 完成 {{ new Date(row.end_at * 1000).toLocaleString('zh-CN', { timeZone: row.timezone }) }}</span
        >
      </div>
      <details class="muted fact-meta">
        <summary>来源标识</summary>
        {{ row.source_id }}
      </details>
      <div class="row wrap">
        <button
          v-if="row.visibility === 'public'"
          type="button"
          class="btn"
          :disabled="busy"
          @click="change(row, 'restrict')"
        >
          <Shield />限制为私聊
        </button>
        <button
          type="button"
          class="btn"
          :disabled="busy"
          @click="change(row, row.state === 'active' ? 'archive' : 'restore')"
        >
          <component :is="row.state === 'active' ? Archive : RefreshCw" />{{
            row.state === 'active' ? '归档' : '恢复'
          }}
        </button>
        <button type="button" class="btn danger" :disabled="busy" @click="change(row, 'delete')">
          <Trash2 />删除
        </button>
      </div>
    </article>
    <button v-if="next" class="btn" type="button" :disabled="busy" @click="load(true)">加载更多</button>
  </DialogFrame>
</template>
<style scoped>
.role-filters .field {
  flex: 1;
  min-width: 135px;
}
.role-fact {
  padding: 16px;
}
.fact-copy {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  margin: 0;
}
.fact-meta {
  overflow-wrap: anywhere;
  font-size: 12px;
}
</style>
