<script setup lang="ts">
import { ref, useId } from 'vue'
import { Check, CircleHelp, CloudSun, Leaf, SlidersHorizontal, Sparkles } from '@lucide/vue'
import { modes, type Preset, type Settings } from '../types'

defineProps<{ presets: Settings['presets']; active?: string }>()
const emit = defineEmits<{ choose: [key: Preset] }>()
const help = ref(false)
const description = useId()
const cards = {
  light: { title: '轻量', icon: Leaf, hint: '减少整理频率，少带入上下文' },
  balanced: { title: '均衡', icon: CloudSun, hint: '兼顾日常对话的速度和细节' },
  deep: { title: '增强', icon: Sparkles, hint: '分批整理得更勤，按需复核候选记忆' },
}
const labels: Record<string, string> = { ...modes, hybrid: '本地 + 语义', deep: '混合 + 复核' }
</script>
<template>
  <section class="panel presets" aria-label="策略预设">
    <header class="row between wrap">
      <h2 class="row"><SlidersHorizontal />策略预设 <small v-if="!active">自定义</small></h2>
      <UiButton class="link" :aria-controls="description" :aria-expanded="help" @click="help = !help"
        ><CircleHelp />预设会改什么？</UiButton
      >
    </header>
    <div class="choices">
      <UiButton
        v-for="(item, key) in cards"
        :key="key"
        :class="key"
        :aria-pressed="active === key"
        :title="item.hint"
        @click="emit('choose', key)"
      >
        <span class="strategy-icon"><component :is="item.icon" /></span>
        <span class="copy">
          <strong>{{ item.title }}</strong>
          <span class="description">
            <span
              >每窗 <b>{{ presets[key].batch_messages }}</b> 条</span
            >
            <span>{{ labels[String(presets[key].mode)] || presets[key].mode }}</span>
          </span>
        </span>
        <span aria-hidden="true" class="indicator"><Check v-if="active === key" /></span>
      </UiButton>
    </div>
    <section
      :id="description"
      class="extra"
      :class="{ expanded: help }"
      :inert="!help"
      :aria-hidden="!help"
    >
      <div>
        <div class="help">
          <p>
            轻量减少整理频率和注入量，均衡适合日常聊天，增强会更频繁地整理并按需复核。三档都调整整理窗口和检索预算，开启全量记忆，关闭即时
            LLM 和采集白名单开关。
          </p>
          <p>
            保留已选模型、名单内容、提示词、访问规则和保留期。向量模型会接收记忆摘要和检索问题，建库与查询可能产生费用。切换预设只会修改草稿，确认保存后才生效。
          </p>
        </div>
      </div>
    </section>
  </section>
</template>
<style scoped>
.presets {
  padding: clamp(17px, 1.7vw, 24px);
}
h2 svg {
  width: 19px;
  height: 19px;
  color: var(--primary);
}
h2 small {
  display: inline-flex;
  align-items: center;
  border-radius: 999px;
  background: var(--tint);
  color: var(--primary);
  padding: 3px 9px;
}
header {
  gap: 4px;
}
header button.link {
  min-height: 29px;
  font-size: 13px;
  gap: 6px;
}
header button.link svg {
  width: 15px;
  height: 15px;
}
.choices {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 14px;
  margin-top: 14px;
}
.choices button {
  position: relative;
  display: flex;
  align-items: center;
  gap: 13px;
  min-height: 86px;
  text-align: left;
  background: color-mix(in srgb, var(--subtle) 72%, var(--surface));
  border: 1px solid var(--line);
  border-radius: 17px;
  padding: 14px 30px 14px 16px;
  transition:
    box-shadow 0.24s var(--ease-smooth),
    background-color 0.22s,
    border-color 0.18s,
    translate 0.25s var(--ease-smooth);
}
.choices button[aria-pressed='true'] {
  border-color: var(--berry);
  box-shadow: inset 0 0 0 1px var(--berry);
  background: linear-gradient(115deg, var(--tint), color-mix(in srgb, var(--tint) 23%, var(--surface)));
}
.choices button[aria-pressed='true'] strong {
  color: var(--brand);
}
.strategy-icon,
.indicator {
  display: inline-grid;
  place-items: center;
  flex: none;
}
.strategy-icon {
  width: 45px;
  height: 45px;
  border-radius: 16px;
  color: var(--brand);
  background: var(--tint);
}
.light .strategy-icon {
  background: var(--teal-bg);
  color: var(--teal);
}
.balanced[aria-pressed='true'] .strategy-icon {
  background: var(--surface);
}
.deep .strategy-icon {
  background: var(--lilac-bg);
  color: var(--lilac);
}
.strategy-icon svg {
  width: 23px;
  height: 23px;
}
[aria-pressed='true'] .strategy-icon {
  animation: ui-badge 0.45s var(--ease-smooth);
}
.copy {
  display: grid;
  gap: 4px;
  min-width: 0;
}
.copy strong {
  font-size: 16px;
}
.description {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 0 10px;
  font-size: 13px;
  color: var(--muted);
}
.description span {
  white-space: nowrap;
}
.description b {
  color: var(--text);
}
.indicator {
  width: 18px;
  height: 18px;
  position: absolute;
  top: 13px;
  right: 13px;
  background: var(--surface);
  border-radius: 50%;
  border: 1px solid var(--border);
}
[aria-pressed='true'] .indicator {
  background: var(--berry);
  border-color: transparent;
  color: var(--on-berry);
}
.indicator svg {
  width: 12px;
  height: 12px;
  stroke-width: 3;
  animation: ui-pop 0.32s var(--ease-spring);
}
.extra {
  display: grid;
  grid-template-rows: 0fr;
  transition: grid-template-rows 0.34s var(--ease-smooth);
}
.extra.expanded {
  grid-template-rows: 1fr;
}
.extra > div {
  overflow: hidden;
  min-height: 0;
}
.help {
  color: var(--muted);
  font-size: 13px;
  margin-top: 14px;
  padding: 13px 16px;
  border-radius: 16px;
  background: var(--subtle);
  display: grid;
  gap: 6px;
}
@media (hover: hover) {
  .choices button:hover {
    border-color: var(--berry);
    translate: 0 -1.5px;
  }
}
@media (min-width: 1000px) {
  .description span + span {
    display: inline-flex;
    align-items: center;
    gap: 10px;
  }
  .description span + span::before {
    content: '';
    width: 1px;
    height: 12px;
    background: var(--border);
  }
}
@media (max-width: 999px) {
  .choices {
    gap: 9px;
  }
  .choices button {
    padding: 12px;
    gap: 10px;
  }
  .description {
    display: grid;
    gap: 0;
  }
  .indicator {
    width: 16px;
    height: 16px;
    right: 9px;
    top: 9px;
  }
  .strategy-icon {
    width: 38px;
    height: 38px;
    border-radius: 13px;
  }
  .strategy-icon svg {
    width: 21px;
    height: 21px;
  }
}
@media (max-width: 640px) {
  .presets {
    padding: 14px;
  }
  .choices {
    margin-top: 10px;
    gap: 7px;
  }
  .choices button {
    flex-direction: column;
    justify-content: center;
    gap: 6px;
    padding: 12px 3px;
    text-align: center;
  }
  .strategy-icon {
    width: 32px;
    height: 32px;
    border-radius: 12px;
  }
  .strategy-icon svg {
    width: 18px;
    height: 18px;
  }
  .copy {
    gap: 2px;
  }
  .copy strong {
    font-size: 14px;
  }
  .description {
    font-size: 12px;
  }
  .indicator {
    width: 14px;
    height: 14px;
    right: 5px;
    top: 6px;
  }
  .indicator svg {
    width: 10px;
    height: 10px;
  }
  header button.link {
    font-size: 12px;
    gap: 4px;
  }
  header h2 {
    font-size: 16px;
  }
}
@media (max-width: 369px) {
  .presets {
    padding: 12px;
  }
  .choices {
    gap: 5px;
  }
  .description {
    font-size: 11px;
  }
  .indicator {
    right: 4px;
    top: 5px;
  }
  .strategy-icon {
    width: 28px;
    height: 28px;
  }
  .copy strong {
    font-size: 13px;
  }
}
</style>
