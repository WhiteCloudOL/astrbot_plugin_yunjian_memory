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
      if (!chat.length) return '跟随会话（当前没有可用的聊天模型）'
      const labels = chat.map((m) => (m.model && m.model !== m.id ? m.id + ' · ' + m.model : m.id))
      return '跟随会话，仅使用当时选中的实例（可选 ' + labels.join('、') + '）'
    }
    const model = props.settings.models.find((m) => m.id === id && m.type === type)
    if (!model) return id + '（当前不可用）'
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
          .join('、') +
        '。每条附发言者 ID、发言时间、群聊 ID（私聊留空）和可确认的回复、提及关系。单条消息也可能在空闲后发送',
    })
  if (v.embedding_provider)
    targets.push({
      label: '向量化',
      name: describe(String(v.embedding_provider), 'embedding'),
      content: online ? '已入库的记忆和检索问题' : '仅后台向量化已入库的记忆，含索引重建，可能产生费用',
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
    <p class="hint">
      下列服务按需接收相应文本。聊天模型还会看到本轮临时引用的内容和已启用的工具说明。管理页的语义搜索和模型实验按所选策略调用
    </p>
    <div class="target" v-for="target of destinations" :key="target.label">
      <span>{{ target.label }}</span>
      <div>
        <strong>{{ target.name }}</strong>
        <p class="hint">{{ target.content }}</p>
      </div>
    </div>
    <p v-if="!destinations.length" class="hint">当前设置下，后台和自动召回均不额外调用模型</p>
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
