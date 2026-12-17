<script setup lang="ts">
import { ChevronRight, Pin } from '@lucide/vue'
import { memoryOwner, stamp } from '../format'
import { states, types, type Memory } from '../types'
import { showMemory } from '../workspace'
import KindIcon from './KindIcon.vue'
defineProps<{
  items: Memory[]
  time?: 'event_at' | 'updated_at' | 'created_at'
  status?: boolean
  owner?: boolean
  deadline?: boolean
}>()
</script>
<template>
  <div class="memory-links">
    <button
      type="button"
      v-for="item of items"
      :key="item.id"
      class="link-row row"
      @click="showMemory(item.id)"
    >
      <KindIcon :kind="item.kind" />
      <span class="grow stack">
        <span class="clamp" :title="item.text">{{ item.text }}</span>
        <small class="row muted tight">
          <Pin v-if="item.pinned" class="accent" aria-label="已固定" />
          <span>{{ types[item.kind] || item.kind }}</span>
          <span v-if="owner" class="ellipsis">{{ memoryOwner(item) }}</span>
          <time class="soft" v-if="deadline && item.deadline"
            >预计 {{ stamp(item.deadline, 'date') }} 归档</time
          ><time v-else class="soft">{{ stamp(item[time || 'updated_at'], 'short') }}</time>
        </small>
      </span>
      <span v-if="status" class="badge" :class="item.state">{{ states[item.state] }}</span>
      <ChevronRight class="soft chevron" />
    </button>
  </div>
</template>
<style scoped>
.memory-links {
  display: flex;
  flex-direction: column;
}
.link-row {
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
small {
  gap: 10px;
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
  small {
    font-size: 11px;
    gap: 6px;
  }
}
</style>
