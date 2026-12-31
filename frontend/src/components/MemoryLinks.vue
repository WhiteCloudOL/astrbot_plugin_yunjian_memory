<script setup lang="ts">
import QQBadge from './QQBadge.vue'
import { isQQ } from '../qq'
import { ChevronRight, Pin } from '@lucide/vue'
import { memoryOwner, stamp } from '../format'
import { speakerLabels, states, types, type MemoryLink } from '../types'
import { personaName, showMemory } from '../workspace'
import KindIcon from './KindIcon.vue'
defineProps<{
  items: MemoryLink[]
  time?: 'event_at' | 'updated_at' | 'created_at'
  status?: boolean
  owner?: boolean
  deadline?: boolean
}>()
</script>
<template>
  <div class="memory-links">
    <UiButton
      type="button"
      v-for="item of items"
      :key="item.id"
      class="link-row row"
      @click="showMemory(item.id)"
    >
      <KindIcon :kind="item.kind" />
      <span class="grow stack">
        <span class="clamp" :title="item.text">{{ item.text }}</span>
        <small class="row muted tight link-meta">
          <Pin v-if="item.pinned" class="accent" aria-label="已固定" />
          <span v-if="speakerLabels[item.subject]" class="accent">{{ speakerLabels[item.subject] }}</span>
          <span>{{ types[item.kind] || item.kind }}</span>
          <template v-if="owner && isQQ(item)"
            ><QQBadge :identity="item" :size="16" /><span class="ellipsis">{{
              personaName(item.persona_id)
            }}</span
            ><QQBadge v-if="item.group_id" :identity="item" group :size="16" /></template
          ><span v-else-if="owner" class="ellipsis">{{ memoryOwner(item) }}</span>
          <time class="soft" v-if="deadline && item.deadline"
            >预计 {{ stamp(item.deadline, 'date') }} 删除</time
          ><time v-else class="soft">{{ stamp(item[time || 'updated_at'], 'short') }}</time>
        </small>
      </span>
      <span v-if="status" class="badge" :class="item.state">{{ states[item.state] }}</span>
      <ChevronRight class="soft chevron" />
    </UiButton>
  </div>
</template>
<style scoped>
.memory-links {
  display: flex;
  flex-direction: column;
}
.link-row {
  content-visibility: auto;
  contain-intrinsic-block-size: auto 42px;
  padding: 12px 4px;
  width: 100%;
  text-align: left;
  border-top: 1px solid var(--line);
  gap: 13px;
}
.link-row:first-child {
  border: 0;
}
.link-row:hover {
  color: var(--primary);
  background: var(--subtle);
}
.link-row .stack {
  gap: 4px;
}
.clamp {
  --lines: 1;
  font-weight: 500;
}
.link-meta {
  flex-wrap: wrap;
  gap: 3px 10px;
}
.link-meta > .ellipsis {
  max-width: 100%;
}
small .lucide {
  width: 13px;
  height: 13px;
}
small > span:first-of-type,
small time {
  flex: none;
}
small time {
  white-space: nowrap;
}
@media (max-width: 520px) {
  .link-row {
    gap: 8px;
    padding-inline: 0;
  }
  .clamp {
    --lines: 2;
  }
  .badge,
  .chevron {
    display: none;
  }
  .link-meta {
    font-size: 11px;
    gap: 3px 6px;
  }
}
</style>
