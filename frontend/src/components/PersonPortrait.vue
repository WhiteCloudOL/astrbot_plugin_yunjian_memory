<script setup lang="ts">
import { computed } from 'vue'
import { Link2 } from '@lucide/vue'
import { isQQ, qqName } from '../qq'
import { percent } from '../format'
import type { Person } from '../types'
import QQBadge from './QQBadge.vue'

const props = defineProps<{ person: Person; detail?: boolean }>()
const palette = ['teal', 'indigo', 'purple', 'blue', 'amber']
const tone = computed(
  () => palette[Array.from(props.person.user_id).reduce((a, b) => a + b.charCodeAt(0), 0) % palette.length],
)
const name = computed(() => {
  const p = props.person
  return p.name && p.name !== p.user_id ? p.name : qqName(p)
})
const subtitle = computed(() => {
  const p = props.person
  const service = isQQ(p) ? (name.value !== qqName(p) ? qqName(p) : 'QQ') : p.platform_id
  return service + ' · ' + p.user_id
})
</script>
<template>
  <span class="portrait-line" :class="{ detail }">
    <span
      class="ring"
      :style="{ '--degree': Math.min(1, Math.max(0, person.familiarity)) * 360 + 'deg' }"
      :title="'熟悉度 ' + percent(person.familiarity)"
    >
      <QQBadge v-if="isQQ(person)" :identity="person" photo-only :size="detail ? 54 : 43" />
      <span v-else class="avatar icon-tile" :class="tone" aria-hidden="true">{{
        Array.from(name.trim())[0]?.toLocaleUpperCase()
      }}</span>
    </span>
    <span class="person-name">
      <span class="row tight">
        <h2 v-if="detail" class="ellipsis" :title="name">{{ name }}</h2>
        <strong v-else class="ellipsis" :title="name">{{ name }}</strong>
        <Link2 v-if="person.binding" class="accent" aria-label="已绑定身份" />
      </span>
      <small class="ellipsis" :title="subtitle">{{ subtitle }}</small>
      <small v-if="person.aliases.length" class="ellipsis" :title="person.aliases.join('、')"
        >也叫 {{ person.aliases.join('、') }}</small
      >
    </span>
  </span>
</template>
<style scoped>
.portrait-line {
  display: flex;
  align-items: center;
  gap: 12px;
  min-width: 0;
  flex: 1;
}
.ring {
  display: grid;
  place-items: center;
  position: relative;
  flex: none;
  width: 54px;
  height: 54px;
  border-radius: 50%;
  background: conic-gradient(var(--berry) var(--degree), var(--line) var(--degree));
  isolation: isolate;
}
.ring::before {
  content: '';
  position: absolute;
  inset: 3px;
  border-radius: inherit;
  background: var(--surface);
  z-index: -1;
}
.avatar {
  width: 43px;
  height: 43px;
  border-radius: 50%;
  font-size: 19px;
  font-weight: 665;
}
.detail .avatar {
  width: 54px;
  height: 54px;
  font-size: 22px;
}
.detail .ring {
  width: 66px;
  height: 66px;
}
.person-name {
  display: grid;
  gap: 3px;
  min-width: 0;
}
.person-name strong {
  font-size: 17px;
  line-height: 1.45;
}
.person-name small {
  color: var(--muted);
  font-size: 12px;
}
.person-name .row {
  min-width: 0;
}
.person-name .lucide {
  width: 15px;
  height: 15px;
}
.detail h2 {
  font-size: 20px;
}
</style>
