<script setup lang="ts">
import { jobErrors } from '../types'
import { computed, onMounted, onBeforeUnmount, watch } from 'vue'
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
import WindowList from './WindowList.vue'
import { bytes, numberText, stamp } from '../format'
import {
  changed,
  refreshing,
  confirmAction,
  mutate,
  mutation,
  notify,
  overview,
  overviewPoll,
  monitoringJobs,
} from '../workspace'
import type { Maintenance } from '../types'
import IndexProgress from './IndexProgress.vue'
import JobList from './JobList.vue'
import State from './State.vue'

const diagnostics = useLoad((signal) => post('diagnostics', {}, signal))
const data = computed(() => diagnostics.value!)
onMounted(() => {
  monitoringJobs.value = true
})
onBeforeUnmount(() => {
  monitoringJobs.value = false
})
watch([changed, refreshing], () => void diagnostics.run(true))
watch([overview, overviewPoll], ([next, tick], [previous, last]) => {
  if (tick === last || !next || !previous || diagnostics.busy) return
  if (
    next.queue !== previous.queue ||
    next.window_counts.open !== previous.window_counts.open ||
    next.window_counts.failed !== previous.window_counts.failed ||
    next.window_counts.windows[0]?.ready_at !== previous.window_counts.windows[0]?.ready_at ||
    next.jobs[0]?.updated_at !== previous.jobs[0]?.updated_at ||
    next.jobs[0]?.id !== previous.jobs[0]?.id
  ) {
    void diagnostics.run(true)
  }
})
const index = computed(() =>
  overview.value?.index.state === 'building' ? overview.value.index : data.value.index,
)
const statuses: Record<string, string> = {
  collected: '已收集',
  waiting: '窗口等待',
  instant: '即时 LLM 落库',
  automatic: '窗口 LLM 落库',
  manual: '手动写入',
  dashboard: '管理页写入',
  filtered: '准入过滤',
  provider_wait: '等待模型就绪或限流解除',
  unselected: '模型未选中',
  unverified: '有候选被核验跳过的窗口',
  low_score: '低于模型采信分',
  revoked: '来源已撤销',
  full: '队列或容量已满',
  failed: '处理失败',
  miss: '未召回',
  recalled: '已召回',
  online_wait: '在线阶段排队',
  online_timeout: '在线阶段超时',
  local_fallback: '本地降级',
  chat_timeout: '首回复预算用尽',
  tool_timeout: '工具预算用尽',
  stats_full: '统计队列已满',
}
const actions = {
  backup: '立即备份',
  restore: '恢复备份',
  remove_backup: '删除备份',
  reindex: '重建索引',
  maintain: '执行维护',
  summarize: '整理待处理会话',
  check: '检查完整性',
  retry: '重试任务',
  retry_failed: '全部重试',
  ignore_failed: '忽略失败任务',
}
async function run(action: Maintenance, name?: string, id?: number) {
  const notices: Partial<Record<Maintenance, string>> = {
    restore: '将用「' + name + '」恢复数据。当前状态会先备份，并执行删除保护。请确认没有正在编辑的记录',
    remove_backup: '将彻底删除备份「' + name + '」。此文件无法恢复',
    reindex: '后台将分批重建检索索引。配置了向量模型时可能产生模型调用费用',
    summarize:
      '将整理当前所有待处理消息，已排队的内容不会重复提交。按设置的并发和间隔调用提取模型，可能产生费用。实际新增、合并和筛选结果可在任务记录查看',
    retry: '重新执行失败的后台任务，可能再次调用已配置的模型',
    retry_failed: '按现有队列容量、并发和间隔重试所有可重试的失败任务',
    ignore_failed: id ? '将忽略此任务并清理其待处理消息' : '将忽略所有失败任务并清理对应待处理消息',
  }
  const text = notices[action]
  if (
    text &&
    !(await confirmAction(
      actions[action] + '？',
      text,
      actions[action],
      ['restore', 'remove_backup', 'ignore_failed'].includes(action),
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
          <template v-if="data.role_life"
            ><dt>角色生活事实</dt>
            <dd>
              {{ numberText(data.role_life.active ?? 0) }} 条 · 归档
              {{ numberText(data.role_life.archived ?? 0) }} 条
            </dd></template
          >
          <dt>数据库体积</dt>
          <dd>{{ bytes(data.db_bytes) }}</dd>
          <dt>完整性检查</dt>
          <dd>{{ data.integrity || '尚未执行' }}</dd>
          <dt>全文检索</dt>
          <dd>{{ data.fts ? 'FTS5 已启用' : '使用本地降级检索' }}</dd>
          <dt>提取队列</dt>
          <dd>
            {{ numberText(data.window_counts.active) }} / {{ numberText(data.window_counts.limit) }} 条
          </dd>
          <dt>等待成批 · 排队 · 处理中</dt>
          <dd>
            {{ data.window_counts.open }} · {{ data.window_counts.pending }} ·
            {{ data.window_counts.running }} 条
          </dd>
          <dt>失败消息（不占队列）</dt>
          <dd>{{ numberText(data.window_counts.failed) }} 条</dd>
          <dt>估算复用 · 本次运行</dt>
          <dd>
            {{ data.counter.source }} · {{ numberText(data.counter.hits) }} /
            {{ numberText(data.counter.checks) }} 次
          </dd>
          <dt>后台队列</dt>
          <dd>{{ numberText(data.queue) }} 项</dd>
        </dl>
        <p v-if="data.window_counts.paused" class="hint">提取已暂停，检查自动采集与自动模型处理开关</p>
        <p class="hint">详细运行记录请在 AstrBot 日志中按插件名筛选。分享日志前请先检查隐私信息</p>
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
        <h3>待整理窗口</h3>
        <WindowList :counts="data.window_counts" />
        <IndexProgress :index="index" detail />
        <p class="hint">更换向量模型或修订号后会在后台重建。重建期间可继续使用本地检索</p>
        <div class="row wrap actions">
          <button
            type="button"
            class="btn"
            :disabled="mutation || index.state === 'building'"
            @click="run('reindex')"
          >
            <RefreshCw />重建索引
          </button>
          <button
            type="button"
            class="btn"
            :disabled="mutation || data.window_counts.paused || data.window_counts.quota_exhausted"
            @click="run('summarize')"
          >
            <FileClock />整理待处理会话
          </button>
        </div>
      </section>
    </div>
    <section class="panel stack">
      <header class="panel-head">
        <h2><History />最近处理</h2>
        <small class="muted">仅内存中最近 32 次 · 新记录在前</small>
      </header>
      <p class="hint">点击上方「刷新诊断」查看。只记录时间和结果，重载后清空</p>
      <div v-if="data.activity.length" class="activity row wrap">
        <span
          v-for="(item, i) in data.activity"
          :key="i"
          class="badge"
          :class="{
            warning: ['failed', 'full', 'online_timeout', 'chat_timeout', 'stats_full'].includes(
              item.state,
            ),
          }"
        >
          <time>{{ stamp(item.at, 'short') }}</time>{{ statuses[item.state] || item.state }}
        </span>
      </div>
      <p v-else class="hint">还没有处理记录</p>
      <div v-if="data.failure_counts.length">
        <h3>历史失败与清理统计</h3>
        <p class="hint">重试成功后仍保留历史次数，当前处理结果请看「后台任务」</p>
        <dl class="kv">
          <template v-for="r in data.failure_counts" :key="r.category">
            <dt>{{ jobErrors[r.category] || r.category }}</dt>
            <dd>
              {{ numberText(r.total) }}{{ r.category === 'PendingExpired' ? ' 条' : ' 次' }} ·
              {{ stamp(r.last_at, 'short') }}
            </dd>
          </template>
        </dl>
      </div>
    </section>
    <section class="panel">
      <header class="panel-head">
        <h2><DatabaseBackup />备份与恢复</h2>
        <button type="button" class="btn primary" :disabled="mutation" @click="run('backup')">
          <DatabaseBackup />立即备份
        </button>
      </header>
      <p class="hint">备份保留创建时的数据，可能包含随后删除的内容。请妥善保护本地备份目录并定期清理</p>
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
        <div v-if="data.jobs.some((j) => j.state === 'failed')" class="row wrap tight">
          <button type="button" class="btn small" :disabled="mutation" @click="run('retry_failed')">
            <RefreshCw />全部重试
          </button>
          <button type="button" class="btn small ghost" :disabled="mutation" @click="run('ignore_failed')">
            <Trash2 />全部忽略
          </button>
        </div>
      </header>
      <JobList
        :items="data.jobs"
        retryable
        @retry="run('retry', undefined, $event)"
        @ignore="run('ignore_failed', undefined, $event)"
      />
    </section>
  </div>
</template>
<style scoped>
.activity {
  gap: 8px;
  max-height: 190px;
  overflow: auto;
}
.activity time {
  color: var(--muted);
  font-variant-numeric: tabular-nums;
  margin-right: 6px;
}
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
