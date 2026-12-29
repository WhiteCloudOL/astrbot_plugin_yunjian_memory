<script setup lang="ts">
import { computed } from 'vue'
import { ChevronRight, Pin, Star, Users, UserRound, LockKeyhole } from '@lucide/vue'
import { isQQ } from '../qq'
import { percent, stamp } from '../format'
import { states, scopes, speakerLabels, types, type MemoryRow, type MemoryFilter } from '../types'
import { mutate, mutation, notify, personaName, showMemory } from '../workspace'
import { batchSelection, post } from '../api'
import QQBadge from './QQBadge.vue'
import KindIcon from './KindIcon.vue'
const props = defineProps<{ memory: MemoryRow; sort: MemoryFilter['sort']; timeline: boolean }>()
const selected = defineModel<number[]>({ required: true })
const m = computed(() => props.memory)
const historical = computed(() => ['superseded', 'expired'].includes(m.value.state))
const dateKey = computed(() =>
  props.timeline || props.sort === 'event_at'
    ? 'event_at'
    : props.sort === 'created_at'
      ? 'created_at'
      : 'updated_at',
)
const dateLabel = computed(
  () => ({ created_at: '创建于', event_at: '发生于', updated_at: '更新于' })[dateKey.value],
)
const pinLabel = computed(() =>
  historical.value
    ? '历史版本只读'
    : selected.value.length
      ? '多选中，请在上方统一更改固定状态'
      : m.value.pinned
        ? '解除固定'
        : '固定保护',
)
async function pin() {
  const entry = m.value
  if (historical.value || selected.value.length || mutation.value) return
  await mutate(async () => {
    await post('batch', {
      ...batchSelection([entry]),
      action: entry.pinned ? 'unpin' : 'pin',
      confirm: false,
    })
    notify(entry.pinned ? '已解除固定' : '已固定，这条记忆将不会自然衰减')
  })
}
</script>
<template>
  <article class="entry" :class="{ chosen: selected.includes(m.id) }">
    <UiInput type="checkbox" :value="m.id" v-model="selected" :aria-label="'选择记忆 ' + m.id" />
    <UiButton type="button" class="columns" @click="showMemory(m.id)">
      <KindIcon :kind="m.kind" class="kind-art" />
      <span class="copy">
        <strong class="clamp">{{ m.text }}</strong>
        <span class="meta">
          <span class="label" :class="m.kind">{{ types[m.kind] || m.kind }}</span>
          <span v-if="speakerLabels[m.subject]" class="accent">{{ speakerLabels[m.subject] }}</span>
          <span
            class="importance"
            :class="{ high: m.importance >= 0.8 }"
            :title="'重要性 ' + percent(m.importance, 0)"
            ><Star />{{ m.importance >= 0.8 ? '高重要度 · ' : '' }}{{ percent(m.importance, 0) }}</span
          >
          <span v-if="m.pinned" class="accent fixed"><Pin />已固定</span>
          <time :title="dateLabel + stamp(m[dateKey])">{{ stamp(m[dateKey], 'short') }}</time>
          <span class="scope">{{ scopes[m.scope] }}</span>
        </span>
      </span>
      <span v-if="isQQ(m)" class="qq-owner">
        <QQBadge :identity="m" />
        <QQBadge v-if="m.group_id" class="muted" :identity="m" group :size="16" />
        <small class="muted ellipsis">{{ personaName(m.persona_id) }} · QQ</small>
      </span>
      <span v-else class="owner">
        <span class="who" aria-hidden="true"><Users v-if="m.group_id" /><UserRound v-else /></span>
        <span class="owner-label">
          <span class="ellipsis" :title="m.user_id">{{ m.user_id || m.group_id || '未指定用户' }}</span>
          <small class="muted ellipsis" :title="m.persona_id + ' · ' + m.platform_id"
            >{{ personaName(m.persona_id) }} · {{ m.platform_id }}</small
          >
        </span>
      </span>
      <span class="badge" :class="m.state"><i class="dot" />{{ states[m.state] }}</span>
      <ChevronRight class="soft chevron" />
    </UiButton>
    <UiButton
      class="pin-it"
      :disabled="mutation || historical || !!selected.length"
      :title="pinLabel"
      :aria-label="pinLabel + ' · 记忆 ' + m.id"
      :aria-pressed="m.pinned"
      @click="pin"
    >
      <LockKeyhole v-if="historical" /><Pin v-else />
    </UiButton>
  </article>
</template>
<style scoped>
.entry {
  content-visibility: auto;
  contain-intrinsic-block-size: auto 93px;
  display: grid;
  grid-template-columns: 21px minmax(0, 1fr);
  align-items: center;
  gap: 15px;
  margin-bottom: 12px;
  position: relative;
  border-radius: 21px;
  background: var(--surface);
  border: 1px solid var(--line);
  box-shadow: var(--shadow);
  padding: 0 22px;
  transition:
    background var(--ease),
    border-color var(--ease),
    box-shadow 0.22s var(--ease-smooth);
}
.entry:has(.columns:hover),
.entry:focus-within {
  border-color: color-mix(in srgb, var(--berry) 58%, var(--line));
  box-shadow: 0 5px 22px color-mix(in srgb, var(--berry) 9%, transparent);
}
.entry.chosen {
  border-color: var(--berry);
  background: color-mix(in srgb, var(--tint) 57%, var(--surface));
}
.entry .columns {
  width: 100%;
  align-items: center;
  justify-items: start;
  justify-content: stretch;
  display: grid;
  text-align: left;
  grid-template-columns: 48px minmax(0, 1fr) minmax(110px, 0.33fr) 83px 37px 18px;
  min-height: 90px;
  padding: 18px 0;
  gap: clamp(11px, 1.14vw, 19px);
  border-radius: 16px;
}
.entry .columns:active {
  scale: 0.995;
}
.entry .columns > * {
  min-width: 0;
  max-width: 100%;
}
.entry .kind-art {
  width: 46px;
  height: 46px;
  border-radius: 16px;
}
.entry .kind-art :deep(svg) {
  width: 22px;
  height: 22px;
}
.copy {
  display: grid;
  gap: 9px;
}
.copy strong {
  display: -webkit-box;
  font-size: 15px;
  font-weight: 630;
  line-height: 1.53;
  word-break: break-word;
  overflow-wrap: anywhere;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}
.meta {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 5px 12px;
  color: var(--muted);
  font-size: 12px;
}
.meta > span,
.meta time {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}
.meta .lucide {
  width: 13px;
  height: 13px;
}
.label {
  background: var(--tint);
  color: var(--brand);
  border-radius: 999px;
  padding: 2px 9px;
  font-size: 12px;
  font-weight: 580;
}
.label.episode,
.label.summary {
  color: var(--purple);
  background: var(--purple-bg);
}
.label.plan,
.label.relation {
  color: var(--teal);
  background: var(--teal-bg);
}
.label.profile,
.label.status {
  color: var(--blue);
  background: var(--blue-bg);
}
.label.important,
.label.fact {
  color: var(--amber);
  background: var(--amber-bg);
}
.meta .scope {
  color: var(--soft);
}
.importance.high {
  color: var(--amber);
  font-weight: 600;
}
.high .lucide,
.fixed .lucide,
.pin-it[aria-pressed='true'] .lucide {
  fill: currentColor;
}
.owner {
  display: flex;
  gap: 9px;
  align-items: center;
  margin-left: 0;
}
.owner-label,
.qq-owner {
  display: grid;
  gap: 3px;
  min-width: 0;
  max-width: 100%;
  justify-items: start;
  align-items: center;
  font-size: 13px;
  font-weight: 570;
}
.qq-owner :deep(.qq) {
  max-width: 100%;
  min-width: 0;
}
.owner-label > *,
.qq-owner > * {
  min-width: 0;
  max-width: 100%;
}
.owner-label small,
.qq-owner small {
  font-size: 12px;
  font-weight: 400;
}
.who {
  width: 34px;
  height: 34px;
  flex: none;
  border-radius: 50%;
  display: grid;
  place-items: center;
  color: var(--blue);
  background: var(--blue-bg);
}
.who svg {
  width: 17px;
}
.pin-it {
  position: absolute;
  right: calc(39px + clamp(11px, 1.14vw, 19px));
  top: 50%;
  translate: 0 -50%;
  display: grid;
  place-items: center;
  width: 36px;
  height: 36px;
  color: var(--muted);
  border-radius: 50%;
}
.pin-it:is(:hover, [aria-pressed='true']) {
  background: var(--tint);
  color: var(--brand);
}
.pin-it .lucide {
  width: 17px;
  height: 17px;
  transition: transform 0.35s var(--ease-spring);
}
.pin-it:not(:disabled):hover svg {
  transform: rotate(-18deg) scale(1.1);
}
.chevron {
  grid-column: -2;
}
@media (max-width: 1000px) {
  .entry {
    padding-inline: 15px;
    gap: 11px;
  }
  .entry .columns {
    gap: 10px;
    grid-template-columns: 40px minmax(0, 1fr) minmax(105px, 0.38fr) 68px 34px 16px;
  }
  .entry .kind-art {
    width: 40px;
    height: 40px;
    border-radius: 14px;
  }
  .pin-it {
    right: 40px;
  }
  .who {
    display: none;
  }
  .meta {
    gap: 5px 7px;
  }
}
@media (max-width: 760px) {
  .entry {
    grid-template-columns: minmax(0, 1fr);
    padding: 0 15px;
    gap: 0;
    min-height: 110px;
  }
  .entry > input {
    position: absolute;
    bottom: 17px;
    left: 18px;
    z-index: 1;
  }
  .entry .columns {
    grid-template-columns: 40px minmax(0, 1fr) auto;
    align-items: start;
    gap: 14px 10px;
    padding: 16px 0 13px;
  }
  .columns .copy {
    grid-column: 2/-1;
    grid-row: 1;
    padding-right: 31px;
    gap: 8px;
  }
  .copy strong {
    font-size: 14px;
    -webkit-line-clamp: 3;
  }
  .meta {
    gap: 5px 8px;
    font-size: 11.5px;
  }
  .meta .label {
    font-size: 11.5px;
  }
  .owner,
  .qq-owner {
    grid-row: 2;
    grid-column: 2;
    align-self: center;
  }
  .who {
    display: grid;
    width: 25px;
    height: 25px;
  }
  .who svg {
    width: 13px;
  }
  .owner-label {
    display: flex;
    gap: 7px;
    flex-wrap: wrap;
    font-size: 12px;
  }
  .owner-label small {
    font-size: 11.5px;
  }
  .badge {
    grid-column: 3;
    grid-row: 2;
    align-self: center;
  }
  .pin-it {
    right: 6px;
    top: 6px;
    translate: none;
    width: 37px;
    height: 37px;
  }
  .chevron {
    display: none;
  }
}
@media (max-width: 420px) {
  .entry {
    padding-inline: 12px;
  }
  .entry .columns {
    grid-template-columns: 34px minmax(0, 1fr) auto;
    gap: 12px 8px;
  }
  .entry > input {
    left: 19px;
    bottom: 17px;
  }
  .entry .kind-art {
    width: 34px;
    height: 34px;
    border-radius: 12px;
  }
  .entry .kind-art :deep(svg) {
    width: 18px;
    height: 18px;
  }
  .meta .scope {
    display: none;
  }
}
</style>
