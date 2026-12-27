<script setup lang="ts">
import { computed, nextTick, ref } from 'vue'
import {
  ArrowLeft,
  ArrowRight,
  BookHeart,
  Check,
  CheckCheck,
  ChevronRight,
  Compass,
  Cpu,
  Eye,
  MessagesSquare,
  PanelTop,
  PlugZap,
  Undo2,
} from '@lucide/vue'
import { modes, scopes, type Preset, type Settings, type Values } from '../types'
import { invalid } from '../configuration'
import { mutation, notify } from '../workspace'
import CapturePolicy from './CapturePolicy.vue'
import SettingField from './SettingField.vue'
import StrategyPresets from './StrategyPresets.vue'

const props = defineProps<{
  data: Settings
  draft: Values
  values: Values
  active?: string
  count: number
  canUndo: boolean
}>()
const emit = defineEmits<{
  preset: [value: Preset]
  review: []
  undo: []
  close: []
  locate: [key: string]
}>()
const stages = [
  {
    short: '模型',
    name: '策略与模型',
    title: '用什么方式整理记忆？',
    text: '先选一档策略，或保留现有设置。模型可以跟随 AstrBot，向量检索是可选项。',
    icon: Cpu,
  },
  {
    short: '采集',
    name: '记忆采集',
    title: '哪些消息可以记下来？',
    text: '决定采集哪些对话、何时交给模型整理。手动写入和自动采集可以分别使用。',
    icon: MessagesSquare,
  },
  {
    short: '召回',
    name: '范围与召回',
    title: '什么时候想起过去的事？',
    text: '选择能引用记忆的会话，再调整检索方式与每轮上下文预算。',
    icon: BookHeart,
  },
  {
    short: '联动',
    name: '联动与用量',
    title: '按需连接云栖和其他插件',
    text: '这一步可以跳过。云笺可独立运行，当前设置会保留。',
    icon: PlugZap,
  },
  {
    short: '确认',
    name: '确认设置',
    title: '确认这次的设置',
    text: '点任意一项返回调整。确认保存之前，当前对话仍然使用原设置。',
    icon: CheckCheck,
  },
]
const step = ref(0)
const seen = ref(new Set([0]))
const entry = computed(() => stages[step.value])
const top = ref<HTMLElement>()
const overview = computed(() => {
  const v = props.values
  const users = v.capture_sessions as string[]
  const peers = v.trusted_plugins as string[]
  const model = props.data.models.find((m) => m.id === v.extract_provider)
  const enabled = v.plugin_api_enabled && (!peers?.length || peers.includes('astrbot_plugin_yunqi'))
  const limit = Number(v.daily_calls)
  const scope = scopes[v.default_scope as keyof typeof scopes]
  const mode = modes[v.mode as keyof typeof modes]
  const capture: string[] = []
  if (!v.auto_capture) capture.push('自动采集已关闭')
  else if (v.capture_whitelist_enabled && !users?.length) capture.push('白名单为空，暂不采集')
  else {
    if (v.capture_whitelist_enabled) capture.push('仅限 ' + users.length + ' 个会话')
    capture.push(v.full_capture ? '含未唤醒的群消息' : '仅进入模型的消息')
    if (!v.use_llm) capture.push('自动整理已暂停')
    else capture.push(v.instant_llm ? '即时整理' : '每窗最多 ' + v.batch_messages + ' 条')
  }
  return [
    [
      model?.model || v.extract_provider || '跟随会话模型',
      v.embedding_provider ? '已选择向量模型' : '本地检索可用',
    ].join(' · '),
    capture.join(' · '),
    [
      '按' + scope + '检索',
      mode,
      Number(v.max_tokens) ? '每轮最多 ' + Number(v.max_tokens).toLocaleString() + ' Token' : '暂停注入',
    ].join(' · '),
    [
      enabled ? '允许云栖联动' : v.plugin_api_enabled ? '云栖未在联动名单内' : '插件联动关闭',
      limit ? '每日额外调用最多 ' + limit.toLocaleString() + ' 次' : '额外调用不限次数',
    ].join(' · '),
  ]
})
const fields = computed(() => {
  const v = props.draft
  const primary: string[] = []
  const more: string[] = []
  switch (step.value) {
    case 0:
      primary.push('extract_provider', 'embedding_provider')
      more.push('rerank_provider', 'deep_provider')
      break
    case 1:
      primary.push('auto_capture')
      if (!v.auto_capture) break
      primary.push('full_capture', 'capture_whitelist_enabled')
      if (v.capture_whitelist_enabled) primary.push('capture_sessions')
      primary.push('use_llm')
      more.push('capture_replies', 'image_captions')
      if (v.use_llm) {
        primary.push('instant_llm')
        more.push('extract_detail')
        if (!v.instant_llm) {
          primary.push('batch_messages')
          more.push('idle_seconds', 'max_window_seconds', 'batch_chars', 'extract_limit')
        }
      }
      break
    case 2:
      primary.push('default_scope', 'mode', 'max_tokens')
      more.push('rerank', 'deep_llm', 'tool_search', 'tool_remember', 'tool_update')
      break
    case 3:
      primary.push('plugin_api_enabled')
      if (v.plugin_api_enabled) primary.push('trusted_plugins')
      primary.push('commands_enabled', 'daily_calls')
      more.push('model_concurrency', 'backup_hours', 'backup_days')
      break
  }
  return {
    primary: primary.filter((k) => props.data.schema[k]),
    more: more.filter((k) => props.data.schema[k]),
  }
})
const peerHint = computed(() => {
  const peers = props.values.trusted_plugins as string[]
  if (!props.values.plugin_api_enabled) return '联动已关闭。云笺仍可自行采集和召回。'
  if (!peers?.length) return '名单为空，所有已启用的插件都可以联动，包括云栖。'
  return peers.includes('astrbot_plugin_yunqi')
    ? '名单中已有云栖。可在云栖的「设置 → 云笺记忆」查看连接状态。'
    : '联动仅限名单中的插件。'
})
async function move(index: number) {
  if (index < 0 || index >= stages.length || mutation.value) return
  for (const key of [...fields.value.primary, ...fields.value.more]) {
    const issue = invalid(key, props.values[key], props.data)
    if (!issue) continue
    const field = top.value?.querySelector<HTMLElement>('[data-setting="' + key + '"]')
    const fold = field?.closest('details')
    if (fold) fold.open = true
    notify(props.data.schema[key].description + ' · ' + issue, true)
    await nextTick()
    field?.scrollIntoView({ block: 'center' })
    field
      ?.querySelector<HTMLElement>('input:not([type=range]),textarea,[role=combobox]')
      ?.focus({ preventScroll: true })
    return
  }
  step.value = index
  seen.value.add(index)
  await nextTick()
  const guide = top.value
  if (!guide) return
  if (!guide.querySelector('nav')?.contains(document.activeElement)) guide.focus({ preventScroll: true })
  if (
    guide.getBoundingClientRect().top <
    parseFloat(getComputedStyle(document.documentElement).scrollPaddingTop) - 1
  )
    guide.scrollIntoView({ block: 'start', behavior: 'instant' })
}
function allowYunqi() {
  const old = props.draft.trusted_plugins as string[]
  if (old?.length && !old.includes('astrbot_plugin_yunqi'))
    props.draft.trusted_plugins = [...old, 'astrbot_plugin_yunqi']
}
</script>
<template>
  <div class="guide" aria-label="配置向导" tabindex="-1" ref="top">
    <aside class="panel steps">
      <div class="mascot">
        <img
          src="../assets/characters/memory-catgirl.webp"
          alt=""
          class="cat-art"
          width="151"
          height="138"
        />
        <strong>云笺配置向导</strong>
      </div>
      <nav v-rail aria-label="向导进度">
        <UiButton
          v-for="(stage, i) in stages"
          :key="stage.name"
          :class="{ active: step === i }"
          :aria-current="i === step ? 'step' : undefined"
          @click="move(i)"
        >
          <span class="index" :class="{ done: i < step && seen.has(i) }"
            ><Check v-if="i < step && seen.has(i)" /><component v-else :is="stage.icon"
          /></span>
          <span class="nav-name">{{ stage.name }}</span><span class="nav-short">{{ stage.short }}</span>
          <ChevronRight v-if="i === step" class="pointer" />
        </UiButton>
      </nav>
      <p>随时切回「参数设置」继续编辑，修改会留在同一份草稿里。</p>
    </aside>
    <div class="main-flow">
      <div class="lead" :key="'lead' + step">
        <div class="eyebrow">
          <Compass /> 配置向导　{{ step + 1 }} / {{ stages.length }}
          <span class="progress"
            ><i :style="{ transform: 'scaleX(' + (step + 1) / stages.length + ')' }"
          /></span>
        </div>
        <h2>{{ entry.title }}</h2>
        <p>{{ entry.text }}</p>
      </div>
      <div class="body" :key="step">
        <StrategyPresets
          v-if="!step"
          :presets="data.presets"
          :active="active"
          @choose="emit('preset', $event)"
        />
        <p class="notice" v-if="!step">
          应用预设会开启「全量记忆」，关闭「即时 LLM」和「采集白名单」。下一步可单独调整。
        </p>
        <section v-if="step < 4" class="panel fields">
          <h3 class="row"><component :is="entry.icon" />{{ !step ? '常用模型' : entry.name }}</h3>
          <template v-for="key in fields.primary" :key="key">
            <SettingField :settings="data" :name="key" :draft="draft" v-model="draft[key]" />
            <div
              class="note"
              v-if="key === 'capture_sessions' && !(values.capture_sessions as string[])?.length"
            >
              名单还是空的，暂时不会自动采集任何会话。
            </div>
            <div
              v-if="
                key === 'trusted_plugins' || (key === 'plugin_api_enabled' && !draft.plugin_api_enabled)
              "
              class="note row wrap between"
            >
              <span>{{ peerHint }}</span>
              <UiButton
                class="link"
                v-if="
                  draft.plugin_api_enabled &&
                  (values.trusted_plugins as string[])?.length &&
                  !(values.trusted_plugins as string[]).includes('astrbot_plugin_yunqi')
                "
                @click="allowYunqi"
                ><PlugZap />加入云栖</UiButton
              >
            </div>
          </template>
          <details v-if="fields.more.length" class="advanced">
            <summary>
              <ChevronRight />{{
                ['重排与深度校验模型', '回复、图片与整理窗口', '检索增强与对话工具', '并发与自动备份'][
                  step
                ]
              }}<span>选配</span>
            </summary>
            <SettingField
              v-for="key in fields.more"
              :key="key"
              :settings="data"
              :name="key"
              :draft="draft"
              v-model="draft[key]"
            />
          </details>
        </section>
        <template v-else>
          <section class="panel summary">
            <UiButton v-for="(label, i) in overview" :key="i" @click="move(i)">
              <span class="index"><component :is="stages[i].icon" /></span>
              <span
                ><strong>{{ stages[i].name }}</strong
                ><small>{{ label }}</small></span
              >
              <ChevronRight />
            </UiButton>
          </section>
          <div class="panel path">
            <CapturePolicy :settings="data" :draft="values" @locate="emit('locate', $event)" />
          </div>
        </template>
      </div>
      <footer class="guide-actions">
        <UiButton class="btn ghost" :disabled="mutation" @click="emit('close')" v-if="!step"
          ><PanelTop />全部参数</UiButton
        >
        <UiButton class="btn" :disabled="mutation" v-else @click="move(step - 1)"
          ><ArrowLeft />上一步</UiButton
        >
        <span class="grow"></span>
        <span class="counter" aria-live="polite">{{
          count ? '已改动 ' + count + ' 项' : '沿用当前设置'
        }}</span>
        <UiButton
          v-if="canUndo"
          class="icon-btn ghost"
          title="撤销向导内的调整"
          aria-label="撤销向导内的调整"
          :disabled="mutation"
          @click="emit('undo')"
          ><Undo2
        /></UiButton>
        <UiButton v-if="step === 2" class="link skip" @click="move(4)">跳过选配</UiButton>
        <UiButton v-if="step < 4" class="btn primary" @click="move(step + 1)"
          >{{ step === 3 ? '查看确认' : '下一步' }}<ArrowRight
        /></UiButton>
        <UiButton v-else-if="count" class="btn primary" :disabled="mutation" @click="emit('review')"
          ><Eye />检查并保存</UiButton
        >
        <UiButton v-else class="btn primary" :disabled="mutation" @click="emit('close')"
          ><Check />完成</UiButton
        >
      </footer>
    </div>
  </div>
</template>
<style scoped>
.guide {
  display: grid;
  grid-template-columns: 238px minmax(0, 1fr);
  gap: var(--gap);
  align-items: start;
}
.guide:focus {
  outline: 0;
}
.steps {
  padding: 13px;
  position: sticky;
  top: calc(var(--top) + 20px);
  display: grid;
  gap: 13px;
}
.mascot {
  display: grid;
  justify-items: center;
  gap: 3px;
  border-radius: 17px;
  background: linear-gradient(137deg, var(--tint), color-mix(in srgb, var(--amber-bg) 66%, var(--surface)));
  padding: 8px 10px 14px;
}
.mascot img {
  object-fit: contain;
  width: 135px;
  height: 120px;
}
.mascot strong {
  font-size: 17px;
}
.steps nav {
  display: grid;
  gap: 4px;
  --paint: var(--tint);
  --rail-shadow: none;
}
.steps button,
.index,
.eyebrow,
.summary button,
.guide-actions,
.advanced summary {
  display: flex;
  align-items: center;
  gap: 11px;
}
.steps button {
  padding: 10px;
  border-radius: 17px;
  color: var(--muted);
  font-size: 14px;
  font-weight: 570;
}
.steps button:hover {
  background: var(--hover);
}
.steps .active {
  color: var(--brand);
  background: var(--tint);
  font-weight: 650;
}
.index {
  justify-content: center;
  width: 34px;
  height: 34px;
  flex: none;
  border-radius: 12px;
  color: var(--primary);
  background: var(--subtle);
}
.index.done {
  background: var(--teal-bg);
  color: var(--teal);
}
.active .index {
  background: var(--berry);
  color: var(--on-berry);
  animation: arrive 0.35s var(--ease-spring);
}
.index svg {
  width: 17px;
  height: 17px;
}
.nav-short {
  display: none;
}
.pointer {
  width: 15px;
  margin-left: auto;
}
.steps p {
  font-size: 12px;
  color: var(--muted);
  margin: 0 9px 6px;
  line-height: 1.7;
}
.main-flow,
.body {
  display: grid;
  gap: 16px;
  grid-template-columns: minmax(0, 1fr);
  min-width: 0;
}
.main-flow {
  min-height: calc(100dvh - var(--top) - 32px);
  grid-template-rows: auto 1fr auto;
}
.body {
  align-content: start;
}
.body,
.lead {
  animation: ui-arrive 0.3s var(--ease-smooth);
}
.eyebrow {
  gap: 6px;
  color: var(--brand);
  font-size: 13px;
  font-weight: 600;
}
.eyebrow svg {
  width: 15px;
  height: 15px;
}
.progress {
  background: var(--line);
  border-radius: 9px;
  overflow: hidden;
  width: 80px;
  height: 5px;
  margin-left: 7px;
}
.progress i {
  display: block;
  background: var(--berry);
  width: 100%;
  height: 100%;
  transform-origin: left;
  transition: transform 0.3s var(--ease-smooth);
}
.lead {
  padding: 7px 5px 0;
}
.lead h2 {
  margin: 10px 0 6px;
  font-size: clamp(20px, 1.8vw, 25px);
  letter-spacing: 0.01em;
}
.lead p,
.note,
.notice {
  font-size: 14px;
  line-height: 1.65;
  color: var(--muted);
}
.fields {
  padding-block: 20px;
}
.fields h3 {
  font-size: 17px;
  border-bottom: 1px solid var(--line);
  padding-bottom: 15px;
}
.fields h3 svg {
  color: var(--primary);
}
.note,
.notice {
  font-size: 13px;
  border-radius: 14px;
  padding: 11px 15px;
  background: var(--subtle);
  overflow-wrap: anywhere;
}
.notice {
  background: color-mix(in srgb, var(--blue-bg) 53%, var(--surface));
  color: var(--blue);
}
.note span {
  min-width: 0;
  flex: 1 0 160px;
}
.advanced {
  border-top: 1px solid var(--line);
  padding-top: 16px;
}
.advanced summary {
  gap: 7px;
  list-style: none;
  font-size: 14px;
  cursor: pointer;
  font-weight: 560;
}
.advanced summary span {
  font-size: 12px;
  margin-left: auto;
  font-weight: 500;
  color: var(--muted);
}
.advanced summary svg {
  width: 16px;
  color: var(--primary);
  transition: transform 0.28s var(--ease-smooth);
}
.advanced[open] summary svg {
  transform: rotate(90deg);
}
.summary {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 12px;
  padding: 16px;
}
.summary button {
  text-align: left;
  background: var(--subtle);
  padding: 15px;
  border-radius: 16px;
  gap: 13px;
  min-width: 0;
}
.summary button:hover {
  background: var(--hover);
}
.summary .index {
  background: var(--surface);
}
.summary button > svg {
  width: 16px;
  flex: none;
  margin-left: auto;
  color: var(--muted);
}
.summary small {
  display: block;
  font-size: 13px;
  line-height: 1.6;
  color: var(--muted);
  margin-top: 4px;
  font-weight: 440;
  overflow-wrap: anywhere;
}
.summary button > span:nth-child(2) {
  min-width: 0;
  flex: 1;
}
.path {
  padding-block: 10px 19px;
}
.guide-actions {
  position: sticky;
  bottom: max(14px, env(safe-area-inset-bottom));
  margin: 0 auto;
  min-width: min(100%, 560px);
  max-width: 100%;
  padding: 10px 14px;
  gap: 10px;
  z-index: 8;
  background: var(--surface);
  border: 1px solid var(--border);
  box-shadow: var(--raised);
  border-radius: 22px;
}
.counter {
  font-size: 13px;
  color: var(--muted);
  white-space: nowrap;
}
.grow {
  flex: 1;
}
.guide-actions .skip {
  font-size: 13px;
}
@keyframes arrive {
  from {
    transform: scale(0.9);
  }
  to {
    transform: scale(1);
  }
}
@media (max-width: 1260px), (max-height: 740px) {
  .guide {
    grid-template-columns: minmax(0, 1fr);
  }
  .steps {
    position: static;
    padding: 6px;
  }
  .mascot,
  .steps p,
  .pointer {
    display: none;
  }
  .steps nav {
    grid-template-columns: repeat(5, minmax(0, 1fr));
  }
  .steps button {
    justify-content: center;
    padding: 8px;
    min-width: 0;
  }
}
@media (max-width: 780px) {
  .nav-name {
    display: none;
  }
  .nav-short {
    display: inline;
  }
  .steps button {
    gap: 5px;
    font-size: 13px;
    padding: 6px 2px;
    border-radius: 13px;
  }
  .index {
    width: 28px;
    height: 28px;
    border-radius: 10px;
  }
  .index svg {
    width: 15px;
    height: 15px;
  }
  .summary {
    grid-template-columns: minmax(0, 1fr);
    padding: 10px;
  }
  .lead p {
    font-size: 13px;
  }
  .main-flow,
  .body {
    gap: 12px;
  }
  .guide-actions {
    gap: 7px;
    border-radius: 19px;
    bottom: max(10px, env(safe-area-inset-bottom));
  }
}
@media (max-width: 565px) {
  .steps button {
    flex-direction: column;
    gap: 3px;
  }
  .steps nav {
    gap: 2px;
  }
  .guide-actions {
    width: 100%;
    min-width: 0;
    padding: 9px;
    justify-content: space-between;
  }
  .guide-actions .btn {
    padding: 9px 10px;
    font-size: 13px;
    min-height: 39px;
    gap: 5px;
  }
  .guide-actions .link {
    font-size: 12px;
  }
  .guide-actions .icon-btn {
    width: 31px;
    height: 31px;
  }
  .guide-actions .btn > svg,
  .counter {
    display: none;
  }
  .guide-actions .grow {
    flex: 0;
  }
}
@media (max-width: 355px) {
  .guide-actions {
    gap: 4px;
    padding: 7px;
  }
  .guide-actions .btn {
    padding: 7px;
    font-size: 12px;
  }
  .guide-actions .grow {
    display: none;
  }
}
</style>
