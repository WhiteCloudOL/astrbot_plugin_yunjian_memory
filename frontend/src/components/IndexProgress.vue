<script setup lang="ts">
import { Database, Info } from '@lucide/vue'
import { bytes, numberText, percent } from '../format'
import type { IndexState } from '../types'
defineProps<{ index: IndexState; detail?: boolean }>()
const stateLabel = { off: '本地检索', ready: '可用', building: '重建中', failed: '不可用' }
</script>
<template>
  <div class="stack tight">
    <div class="row between">
      <span class="row"><Database class="accent" />向量索引</span>
      <span class="badge" :class="index.state"><i class="dot" />{{ stateLabel[index.state] }}</span>
    </div>
    <div v-if="index.state === 'building'" class="stack tight" role="status">
      <div class="progress">
        <span :style="{ width: percent(Math.min(1, index.indexed / Math.max(index.total, 1))) }"></span>
      </div>
      <small class="row between muted"
        ><span>已处理 {{ numberText(index.indexed) }} / {{ numberText(index.total) }}</span
        ><span>待处理 {{ numberText(index.pending) }}</span></small
      >
    </div>
    <p v-if="index.state === 'failed' || index.error" class="notice warning">
      <Info />{{ index.error || '向量模型暂时不可用，已降级为本地检索。' }}
    </p>
    <template v-if="detail">
      <p v-if="index.state === 'off'" class="hint">
        可在模型设置中选择向量模型。未启用时可使用本地全文、事实和关系检索。
      </p>
      <dl class="kv" v-else>
        <dt>向量维度</dt>
        <dd>{{ index.dimension || '待识别' }}</dd>
        <dt>向量体积</dt>
        <dd>{{ bytes(index.bytes) }}</dd>
        <dt>模型指纹</dt>
        <dd class="mono">{{ index.fingerprint || '—' }}</dd>
      </dl>
    </template>
  </div>
</template>
