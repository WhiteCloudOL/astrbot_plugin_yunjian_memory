<script setup lang="ts">
import { personaName } from '../workspace'
import { numberText, stamp } from '../format'
import type { Diagnostics, Identity } from '../types'
import QQBadge from './QQBadge.vue'

defineProps<{ counts: Diagnostics['window_counts']; sources?: Identity[] }>()
</script>
<template>
  <div class="pending-windows stack">
    <p class="hint">
      满 {{ counts.messages }} 条或 {{ numberText(counts.chars) }} 字就整理，每窗最多写入
      {{ counts.max_writes }} 条记忆
    </p>
    <p v-if="!counts.windows.length" class="hint">
      {{ counts.paused ? '提取已暂停' : counts.open ? '正在划分窗口' : '暂无积累中的消息' }}
    </p>
    <div class="pending-window" v-for="(w, i) in counts.windows" :key="i">
      <div class="row wrap">
        <strong class="grow">{{ w.size }} / {{ counts.messages }} 条</strong>
        <span v-if="w.speakers" class="muted">{{ w.speakers }} 位发言者</span>
        <span class="muted">{{ numberText(w.chars) }} 字</span>
      </div>
      <progress
        :value="Math.min(1, Math.max(w.size / counts.messages, w.chars / counts.chars))"
        max="1"
        :aria-label="'窗口 ' + (i + 1) + ' 的积累进度'"
      />
      <div v-if="sources?.[i]" class="row wrap sources">
        <QQBadge v-if="!sources[i].group_id || (w.speakers ?? 1) === 1" :identity="sources[i]" />
        <QQBadge v-if="sources[i].group_id" :identity="sources[i]" group />
        <span v-else class="muted">私聊</span>
        <span class="muted ellipsis">{{ personaName(sources[i].persona_id) }}</span>
      </div>
      <p class="hint">
        始于 {{ stamp(w.first_at, 'short') }}
        <template v-if="w.last_at > w.first_at"> · 最近 {{ stamp(w.last_at, 'short') }}</template>
        ·
        {{ counts.paused ? '提取已暂停' : '预计整理 ' + stamp(w.ready_at, 'short') }}
      </p>
    </div>
    <p class="hint" v-if="counts.windows.length">
      按到期时间展示前 8 个窗口。新消息只顺延空闲期限，达到最长等待时间仍会排队整理
    </p>
  </div>
</template>
<style scoped>
.pending-windows {
  gap: 10px;
  padding-block: 6px;
}
.pending-window {
  border: 1px solid var(--line);
  border-radius: 12px;
  padding: 12px;
  font-size: 13px;
}
.sources {
  margin-bottom: 6px;
}
.sources > * {
  max-width: 100%;
  min-width: 0;
}
.pending-window progress {
  width: 100%;
  height: 6px;
  margin: 10px 0;
  display: block;
  accent-color: var(--primary);
}
</style>
