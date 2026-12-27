<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import {
  ArrowRight,
  Brain,
  Check,
  ChevronDown,
  Cpu,
  ListFilter,
  MessageSquareText,
  Route,
} from '@lucide/vue'
import type { Settings, Values } from '../types'

const props = defineProps<{ settings: Settings; draft: Values }>()
const emit = defineEmits<{ locate: [key: string] }>()
const saved = ref(false)
const affectsRoute = computed(() =>
  [
    'auto_capture',
    'use_llm',
    'instant_llm',
    'capture_replies',
    'full_capture',
    'image_captions',
    'capture_whitelist_enabled',
    'capture_sessions',
    'mode',
    'max_tokens',
    'rerank',
    'deep_llm',
    'extract_provider',
    'embedding_provider',
    'rerank_provider',
    'deep_provider',
  ].some((key) => JSON.stringify(props.settings.values[key]) !== JSON.stringify(props.draft[key])),
)
watch(affectsRoute, () => {
  saved.value = false
})
const steps = computed(() => {
  const v = saved.value ? props.settings.values : props.draft
  const models = props.settings.models
  function model(id: string, type: 'llm' | 'embedding' | 'rerank') {
    if (!id) {
      const available = models.filter((item) => item.type === 'llm')
      const names = available.map((item) =>
        item.model && item.model !== item.id ? item.id + ' · ' + item.model : item.id,
      )
      return {
        name: '跟随会话',
        details: names.length ? '跟随会话，可选 ' + names.join('、') : '等待配置聊天模型',
        missing: !available.length,
      }
    }
    const service = models.find((m) => m.type === type && m.id === id)
    return {
      name: id,
      details: !service
        ? id + '（待配置）'
        : service.model && service.model !== id
          ? id + ' · ' + service.model
          : id,
      missing: !service,
    }
  }
  const extract = String(v.extract_provider || '')
  const encoder = String(v.embedding_provider || '')
  const ranker = String(v.rerank_provider || '')
  const online = v.mode !== 'keyword' && Number(v.max_tokens) > 0
  const captureEmpty =
    v.capture_whitelist_enabled &&
    !Array.from((v.capture_sessions as string[]) ?? []).some((item) => item.trim())
  const collecting = v.auto_capture && v.use_llm && !captureEmpty
  const withRank = online && v.rerank && ranker
  const withCheck = online && v.mode !== 'dense' && v.deep_llm
  return [
    {
      key: 'extract_provider',
      name: v.instant_llm ? '即时提取' : '窗口提取',
      icon: MessageSquareText,
      target: collecting ? model(extract, 'llm') : null,
      hint: collecting
        ? [
            v.instant_llm ? '单条消息' : '窗口对话',
            v.capture_replies && '已发回复',
            v.image_captions && '图片描述',
          ]
            .filter(Boolean)
            .join('、')
        : captureEmpty
          ? '白名单为空'
          : '自动提取已暂停',
      text: collecting
        ? (v.instant_llm ? '即时 LLM' : '窗口 LLM') +
          ' 接收当前消息' +
          (v.capture_replies ? '、已发送的自身回复' : '') +
          (v.image_captions ? '、已有图片描述' : '') +
          '，包含发言者 ID、时间、群聊 ID、回复和提及关系。'
        : '暂停自动提取时不会向提取模型发送窗口。',
    },
    {
      key: 'embedding_provider',
      name: '向量化',
      icon: Cpu,
      target: encoder ? model(encoder, 'embedding') : null,
      hint: !encoder ? '使用本地检索' : online ? '记忆与检索问题' : '仅后台建索引',
      text: !encoder
        ? '未选择向量模型，检索使用本地索引。'
        : online
          ? '向量模型接收已入库的记忆和检索问题。'
          : '仅进行后台记忆向量化及索引重建。',
    },
    {
      key: 'rerank_provider',
      name: '重排序',
      icon: ListFilter,
      target: withRank ? model(ranker, 'rerank') : null,
      hint: !online
        ? '当前策略跳过'
        : !v.rerank
          ? '未开启候选重排序'
          : !ranker
            ? '待选择重排序模型'
            : '问题与候选记忆',
      text: withRank
        ? '候选相关性接近时，按需复核问题和候选记忆的匹配程度。'
        : '需选择重排序模型并在「召回与上下文」开启候选重排序。',
    },
    {
      key: 'deep_provider',
      name: '深度校验',
      icon: Brain,
      target: withCheck ? model(String(v.deep_provider || extract), 'llm') : null,
      hint:
        !online || v.mode === 'dense' ? '当前策略跳过' : !v.deep_llm ? '未开启深度校验' : '问题与候选记忆',
      text: withCheck
        ? '对于复杂或有冲突的问题，按需校验问题与候选记忆。未单独指定时复用提取模型。'
        : '需在「召回与上下文」开启深度回忆模型校验。本地关键词与语义优先会跳过此步。',
    },
  ]
})
</script>
<template>
  <section class="policy">
    <header class="row between wrap">
      <h3 class="row"><Route />候选文本去向</h3>
      <div class="segment" v-if="affectsRoute" v-rail role="group" aria-label="模型链路版本">
        <UiButton :aria-pressed="saved" @click="saved = true">当前生效</UiButton>
        <UiButton :aria-pressed="!saved" @click="saved = false">修改预览</UiButton>
      </div>
      <span v-else class="live"><Check />当前生效</span>
    </header>
    <div class="routes">
      <div v-for="(step, i) in steps" :key="step.key" class="step">
        <UiButton
          class="target"
          :class="{ sleeping: !step.target, unavailable: step.target?.missing }"
          type="button"
          :aria-label="'调整' + step.name + '模型'"
          :title="(step.target?.details || step.hint) + ' · 点击定位设置'"
          @click="emit('locate', step.key)"
        >
          <span class="stage"><component :is="step.icon" />{{ step.name }}</span>
          <strong>{{ step.target?.name || '未启用' }}</strong>
          <small>{{ step.target?.missing ? '模型待配置' : step.hint }}</small>
        </UiButton>
        <ArrowRight v-if="i < steps.length - 1" class="arrow" aria-hidden="true" />
      </div>
    </div>
    <details class="explain">
      <summary><ChevronDown />每个模型会收到什么？</summary>
      <p v-for="step of steps" :key="step.key">
        <b>{{ step.name }} · {{ step.target?.details || '未启用' }}</b
        >{{ step.text }}
      </p>
    </details>
  </section>
</template>
<style scoped>
.policy {
  display: grid;
  min-width: 0;
  gap: 12px;
  background: var(--subtle);
  border-radius: 17px;
  padding: 15px 16px 10px;
  overflow-wrap: anywhere;
  container-type: inline-size;
}
.policy h3 {
  gap: 8px;
}
.policy h3 svg {
  color: var(--primary);
  width: 18px;
  height: 18px;
}
.segment {
  background: var(--surface);
  border: 1px solid var(--line);
  --paint: var(--tint);
}
.segment button {
  min-height: 26px;
  padding: 3px 10px;
  font-size: 12px;
}
.segment button[aria-pressed='true'] {
  box-shadow: none;
}
.live {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  background: var(--teal-bg);
  color: var(--teal);
  font-size: 12px;
  font-weight: 600;
  padding: 4px 10px;
  border-radius: 999px;
}
.live svg {
  width: 14px;
  height: 14px;
}
.routes {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 18px;
}
.step {
  display: flex;
  position: relative;
  min-width: 0;
}
.step:nth-child(1) {
  --tone: var(--amber);
  --wash: var(--amber-bg);
}
.step:nth-child(2) {
  --tone: var(--sky);
  --wash: var(--sky-bg);
}
.step:nth-child(3) {
  --tone: var(--teal);
  --wash: var(--teal-bg);
}
.step:nth-child(4) {
  --tone: var(--lilac);
  --wash: var(--lilac-bg);
}
.arrow {
  position: absolute;
  left: calc(100% + 2px);
  width: 14px;
  height: 14px;
  top: calc(50% - 7px);
  color: var(--brand);
}
.target {
  width: 100%;
  display: grid;
  gap: 4px;
  align-content: start;
  text-align: left;
  background: var(--surface);
  padding: 12px 13px;
  border: 1px solid var(--line);
  border-radius: 15px;
  font-size: 13px;
  min-width: 0;
}
.target.sleeping {
  background: color-mix(in srgb, var(--surface) 57%, transparent);
  border-style: dashed;
  border-color: var(--border);
}
button.target:hover {
  border-color: var(--berry);
  box-shadow: var(--shadow);
}
.stage {
  display: flex;
  gap: 7px;
  align-items: center;
  color: var(--text);
  font-weight: 620;
  margin-bottom: 1px;
}
.stage svg {
  flex: none;
  width: 24px;
  height: 24px;
  border-radius: 9px;
  background: var(--wash);
  color: var(--tone);
  padding: 5px;
}
.target strong {
  color: var(--brand);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  max-width: 100%;
  font-weight: 620;
}
.target small,
.target.sleeping strong {
  color: var(--muted);
}
.unavailable small {
  color: var(--amber);
}
.explain {
  margin-top: -6px;
  color: var(--muted);
}
.explain summary {
  list-style: none;
  display: flex;
  align-items: center;
  gap: 5px;
  font-size: 12px;
  font-weight: 500;
  min-height: 27px;
  width: fit-content;
}
.explain summary::-webkit-details-marker {
  display: none;
}
.explain summary:hover {
  color: var(--primary);
}
.explain svg {
  width: 14px;
  height: 14px;
  transition: rotate 0.25s var(--ease-smooth);
}
.explain[open] svg {
  rotate: 180deg;
}
.explain p {
  font-size: 13px;
  padding: 8px 0;
  overflow-wrap: anywhere;
  border-top: 1px solid var(--line);
}
.explain b {
  display: block;
  color: var(--text);
  margin-bottom: 3px;
}
@container (max-width:630px) {
  .routes {
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 10px 18px;
  }
  .step:nth-child(2) .arrow {
    display: none;
  }
}
@container (max-width:410px) {
  .target {
    padding: 10px;
  }
  .stage {
    font-size: 12px;
    gap: 5px;
  }
  .stage svg {
    width: 21px;
    height: 21px;
    padding: 4px;
  }
  .segment button {
    font-size: 12px;
    min-height: 29px;
  }
  .policy h3 {
    font-size: 14px;
  }
}
@container (max-width:260px) {
  .routes {
    grid-template-columns: minmax(0, 1fr);
  }
  .step .arrow {
    display: none;
  }
}
@media (max-width: 520px) {
  .policy {
    padding: 12px 11px 8px;
  }
}
</style>
