<script setup lang="ts">
import { computed } from 'vue'
import { Route } from '@lucide/vue'
import type { Settings, Values } from '../types'

const props = defineProps<{ settings: Settings; draft: Values }>()
const destinations = computed(() => {
  const v = props.draft
  const targets: { label: string; name: string; content: string }[] = []
  const describe = (id: string, type: string) => {
    if (!id) {
      const chat = props.settings.models.filter((m) => m.type === 'llm')
      if (!chat.length) return '跟随会话（等待配置聊天模型）'
      const labels = chat.map((m) => (m.model && m.model !== m.id ? m.id + ' · ' + m.model : m.id))
      return '跟随会话（可选 ' + labels.join('、') + '）'
    }
    const model = props.settings.models.find((m) => m.id === id && m.type === type)
    if (!model) return id + '（待配置）'
    return model.model && model.model !== id ? id + ' · ' + model.model : id
  }
  const chat = String(v.extract_provider || '')
  const online = v.mode !== 'keyword' && Number(v.max_tokens) > 0
  if (v.auto_capture && v.use_llm)
    targets.push({
      label: v.instant_llm ? '即时 LLM' : '窗口 LLM',
      name: describe(chat, 'llm'),
      content:
        ['当前消息', v.capture_replies && '已发送的自身回复', v.image_captions && '已有图片描述']
          .filter(Boolean)
          .join('、') + '，包含发言者 ID、时间、群聊 ID、回复和提及关系',
    })
  if (v.embedding_provider)
    targets.push({
      label: '向量化',
      name: describe(String(v.embedding_provider), 'embedding'),
      content: online ? '已入库的记忆和检索问题' : '后台记忆向量化及索引重建',
    })
  if (online && v.rerank && v.rerank_provider)
    targets.push({
      label: '重排序',
      name: describe(String(v.rerank_provider), 'rerank'),
      content: '问题和候选记忆',
    })
  if (online && v.deep_llm && v.mode !== 'dense')
    targets.push({
      label: '深度校验',
      name: describe(String(v.deep_provider || chat), 'llm'),
      content: '问题和候选记忆',
    })
  return targets
})
</script>
<template>
  <div class="policy inset">
    <h3 class="row"><Route />候选文本去向</h3>
    <p class="hint">按任务展示当前模型及接收的数据</p>
    <div class="target" v-for="target of destinations" :key="target.label">
      <span>{{ target.label }}</span>
      <div>
        <strong>{{ target.name }}</strong>
        <p class="hint">{{ target.content }}</p>
      </div>
    </div>
    <p v-if="!destinations.length" class="hint">当前采用本地检索，后台模型处理已暂停</p>
  </div>
</template>
<style scoped>
.policy {
  display: grid;
  gap: 10px;
  margin-top: 16px;
  overflow-wrap: anywhere;
}
.target {
  display: grid;
  grid-template-columns: 76px minmax(0, 1fr);
  gap: 10px;
  border-top: 1px solid var(--line);
  padding-top: 10px;
  font-size: 13px;
}
.target > span {
  color: var(--muted);
}
.target strong {
  font-weight: 600;
}
.target p {
  margin-top: 3px;
}
</style>
