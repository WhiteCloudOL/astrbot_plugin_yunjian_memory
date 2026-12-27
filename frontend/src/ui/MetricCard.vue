<script setup lang="ts">
import type { Component } from 'vue'
import { numberText } from '../format'
defineProps<{
  label: string
  icon: Component
  color: string
  value: number
  precision?: number
  unit?: string
}>()
</script>
<template>
  <article class="metric panel" :class="[color, { large: value >= 10000000 }]">
    <span class="sticker"><component :is="icon" /></span>
    <div class="metric-copy">
      <h3>{{ label }}</h3>
      <div class="number" :class="{ long: value >= 10000 }">
        {{ numberText(value, precision ?? 0) }}<small v-if="unit">{{ unit }}</small>
      </div>
      <slot />
    </div>
  </article>
</template>
<style scoped>
.berry {
  --ink: var(--brand);
  --paper: var(--tint);
  --wash: var(--berry);
}
.mint {
  --ink: var(--teal);
  --paper: var(--teal-bg);
  --wash: var(--plot-teal);
}
.lilac {
  --ink: var(--purple);
  --paper: var(--purple-bg);
  --wash: var(--plot-purple);
}
.peach {
  --ink: var(--amber);
  --paper: var(--amber-bg);
  --wash: var(--plot-gold);
}
.metric {
  display: flex;
  align-items: center;
  gap: clamp(12px, 1.55cqi, 21px);
  padding: clamp(15px, 1.84cqi, 24px);
  background:
    linear-gradient(112deg, color-mix(in srgb, var(--paper) 74%, transparent), transparent 75%),
    var(--surface);
}
.sticker {
  position: relative;
  display: grid;
  flex: none;
  place-items: center;
  width: clamp(42px, 5cqi, 58px);
  aspect-ratio: 1;
  border-radius: 45% 55% 49% 46% / 50% 45% 54% 50%;
  color: var(--ink);
  background: var(--paper);
  box-shadow:
    0 0 0 3px var(--surface),
    0 5px 9px #76344512;
  transform: rotate(-7deg);
  transition: transform 0.35s var(--ease-spring);
}
.sticker svg {
  width: 50%;
  height: 50%;
}
.sticker:before,
.sticker:after {
  content: '';
  position: absolute;
  top: -4px;
  right: 5px;
  width: 14%;
  aspect-ratio: 1;
  border-radius: 50%;
  background: var(--wash);
  box-shadow: 0 0 0 2px var(--surface);
}
.sticker:after {
  top: 8px;
  right: -4px;
  width: 10%;
}
.metric:nth-child(even) .sticker {
  transform: rotate(8deg);
}
.metric:hover .sticker {
  transform: rotate(0deg) scale(1.06);
}
.metric-copy {
  min-width: 0;
}
.metric-copy h3 {
  font-size: 14px;
  font-weight: 550;
  color: var(--muted);
}
.number {
  font-size: clamp(24px, 2.7cqi, 33px);
  font-weight: 750;
  line-height: 1.35;
  letter-spacing: -0.035em;
}
.number.long {
  font-size: clamp(19px, 2cqi, 27px);
}
.number small {
  display: inline-block;
  letter-spacing: 0;
  margin-left: 6px;
  font-weight: 500;
  color: var(--muted);
  font-size: 12px;
}

.number {
  overflow-wrap: anywhere;
}
.metric.large .sticker {
  display: none;
}
@container (width < 495px) {
  .metric {
    position: relative;
    border-radius: 19px;
    padding: 13px 14px;
  }
  .metric-copy h3 {
    font-size: 13px;
  }
  .sticker {
    position: absolute;
    right: 13px;
    top: 15px;
    width: 30px;
  }
  .metric-copy h3 {
    padding-right: 31px;
  }
  .number {
    margin: 2px 0 4px;
  }
}
@container (width < 333px) {
  .sticker {
    display: none;
  }
  .metric-copy h3 {
    padding: 0;
  }
}
</style>
