<script setup lang="ts">
import { computed, watch } from 'vue'
import {
  ArchiveRestore,
  Boxes,
  DatabaseBackup,
  FileClock,
  HeartPulse,
  History,
  ListChecks,
  RefreshCw,
  ShieldAlert,
  TextSearch,
  Trash2,
  Wrench,
} from '@lucide/vue'
import { post, useLoad } from '../api'
import { bytes, numberText, stamp } from '../format'
import { changed, confirmAction, mutate, mutation, notify, overview } from '../workspace'
import type { Maintenance } from '../types'
import IndexProgress from './IndexProgress.vue'
import JobList from './JobList.vue'
import PurgeForm from './PurgeForm.vue'
import State from './State.vue'

const diagnostics = useLoad(() => post('diagnostics', {}))
const data = computed(() => diagnostics.value!)
watch(changed, () => void diagnostics.run(true))
watch(
  () => overview.value?.queue,
  (next, previous) => {
    if (previous && next !== previous && !diagnostics.busy) void diagnostics.run(true)
  },
)
const index = computed(() =>
  overview.value?.index.state === 'building' ? overview.value.index : data.value.index,
)
const actions = {
  backup: '立即备份',
  restore: '恢复备份',
  remove_backup: '删除备份',
  reindex: '重建索引',
  maintain: '执行维护',
  summarize: '整理待处理会话',
  check: '检查完整性',
  retry: '重试任务',
}
async function run(action: Maintenance, name?: string, id?: number) {
  const notices: Partial<Record<Maintenance, string>> = {
    restore: '将用「' + name + '」恢复数据。当前状态会先备份，并执行删除保护。请确认没有正在编辑的记录。',
    remove_backup: '将彻底删除备份「' + name + '」。此文件无法恢复。',
    reindex: '后台将分批重建检索索引。配置了向量模型时可能产生模型调用费用。',
    summarize: '会处理等待整理的会话。启用提取模型时可能产生额外费用。',
    retry: '重新执行失败的后台任务，可能再次调用已配置的模型。',
  }
  const text = notices[action]
  if (
    text &&
    !(await confirmAction(
      actions[action] + '？',
      text,
      actions[action],
      ['restore', 'remove_backup'].includes(action),
      action === 'restore' ? '恢复' : '',
    ))
  )
    return
  await mutate(async () => {
    const result = await post('maintenance', { action, name, id, confirm: !!text })
    notify(result.message)
  })
}
</script>
<template>
  <State
    v-if="!diagnostics.value"
    :busy="diagnostics.busy"
    :error="diagnostics.error"
    @retry="diagnostics.run()"
  />
  <div v-else class="stack">
    <aside class="notice warning" v-if="data.warnings.length">
      <ShieldAlert />
      <div>
        <p v-for="w of data.warnings" :key="w">{{ w }}</p>
      </div>
    </aside>
    <div class="grid two">
      <section class="panel stack">
        <header class="panel-head">
          <h2><HeartPulse />运行诊断</h2>
          <button
            class="icon-btn ghost"
            aria-label="刷新诊断"
            type="button"
            :disabled="diagnostics.busy || mutation"
            @click="diagnostics.run(true)"
          >
            <RefreshCw :class="{ spin: diagnostics.busy }" />
          </button>
        </header>
        <dl class="kv">
          <dt>数据库版本</dt>
          <dd>{{ data.schema_version }}</dd>
          <dt>数据库体积</dt>
          <dd>{{ bytes(data.db_bytes) }}</dd>
          <dt>完整性检查</dt>
          <dd>{{ data.integrity || '尚未执行' }}</dd>
          <dt>全文检索</dt>
          <dd>{{ data.fts ? 'FTS5 已启用' : '使用本地降级检索' }}</dd>
          <dt>后台队列</dt>
          <dd>{{ numberText(data.queue) }} 项</dd>
        </dl>
        <p class="hint">详细运行记录请在 AstrBot 日志中按插件名筛选。分享日志前请先检查隐私信息。</p>
        <div class="row wrap actions">
          <button type="button" class="btn" :disabled="mutation" @click="run('check')">
            <TextSearch />检查完整性
          </button>
          <button type="button" class="btn" :disabled="mutation" @click="run('maintain')">
            <Wrench />执行维护
          </button>
        </div>
      </section>
      <section class="panel stack">
        <header class="panel-head">
          <h2><Boxes />索引与整理</h2>
        </header>
        <IndexProgress :index="index" detail />
        <p class="hint">更换向量模型或修订号后会在后台重建。重建期间可继续使用本地检索。</p>
        <div class="row wrap actions">
          <button
            type="button"
            class="btn"
            :disabled="mutation || index.state === 'building'"
            @click="run('reindex')"
          >
            <RefreshCw />重建索引
          </button>
          <button type="button" class="btn" :disabled="mutation" @click="run('summarize')">
            <FileClock />整理待处理会话
          </button>
        </div>
      </section>
    </div>
    <section class="panel">
      <header class="panel-head">
        <h2><DatabaseBackup />备份与恢复</h2>
        <button type="button" class="btn primary" :disabled="mutation" @click="run('backup')">
          <DatabaseBackup />立即备份
        </button>
      </header>
      <p class="hint">备份保留创建时的数据，可能包含随后删除的内容。请妥善保护本地备份目录并定期清理。</p>
      <State v-if="!data.backups.length" compact title="暂时没有备份" />
      <div v-for="b in data.backups" :key="b.name" class="row wrap backup">
        <div class="grow">
          <strong>{{ b.name }}</strong>
          <p class="hint">{{ stamp(b.created_at) }} · {{ bytes(b.bytes) }}</p>
        </div>
        <div class="row tight">
          <button type="button" class="btn" :disabled="mutation" @click="run('restore', b.name)">
            <ArchiveRestore />恢复
          </button>
          <button
            type="button"
            class="icon-btn"
            :aria-label="'删除备份 ' + b.name"
            :disabled="mutation"
            @click="run('remove_backup', b.name)"
          >
            <Trash2 class="danger" />
          </button>
        </div>
      </div>
    </section>
    <section class="panel">
      <header class="panel-head">
        <h2><ListChecks />后台任务</h2>
        <span class="hint">最近的任务及故障</span>
      </header>
      <JobList :items="data.jobs" retryable @retry="run('retry', undefined, $event)" />
    </section>
    <details class="panel">
      <summary class="danger"><History /> 按用户、人格或会话清理</summary>
      <PurgeForm />
    </details>
  </div>
</template>
<style scoped>
.panel.stack {
  gap: 18px;
}
.panel.stack .panel-head + * {
  margin-top: 0;
}
.actions {
  margin-top: auto;
}
.backup {
  padding: 14px 0;
  border-bottom: 1px solid var(--line);
}
.backup .grow {
  min-width: min(100%, 210px);
}
.backup:last-child {
  border-bottom: none;
  padding-bottom: 0;
}
.backup strong {
  font-size: 13px;
}
</style>
