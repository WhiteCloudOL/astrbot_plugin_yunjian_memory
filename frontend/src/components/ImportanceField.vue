<script setup lang="ts">
import { Star } from '@lucide/vue'
import { percent } from '../format'
const value = defineModel<number>({ required: true })
const grades = [
  ['日常', 0.35],
  ['一般', 0.65],
  ['重要', 0.85],
  ['最高', 1],
] as const
</script>
<template>
  <section class="importance-field">
    <div class="row between">
      <h3 class="row tight"><Star class="accent" />重要性</h3>
      <output>{{ percent(value, 0) }}</output>
    </div>
    <UiInput
      type="range"
      aria-label="重要性"
      :aria-valuetext="percent(value, 0)"
      min="0"
      max="1"
      step="0.01"
      v-model.number="value"
    />
    <div class="grades">
      <UiButton
        v-for="[label, n] in grades"
        :key="label"
        :aria-pressed="value === n"
        :title="label + ' · ' + percent(n, 0)"
        @click="value = n"
        >{{ label }}</UiButton
      >
    </div>
    <slot />
  </section>
</template>
<style scoped>
.importance-field {
  display: grid;
  gap: 9px;
  padding: 15px 16px 16px;
  border-radius: 17px;
  background: var(--subtle);
}
h3 {
  font-size: 14px;
}
output {
  font-size: 17px;
  font-weight: 680;
  color: var(--brand);
}
.grades {
  display: flex;
  gap: 7px;
}
.grades button {
  flex: 1;
  border-radius: 999px;
  border: 1px solid var(--line);
  background: var(--surface);
  font-weight: 560;
  color: var(--muted);
  font-size: 13px;
  min-height: 32px;
}
.grades button[aria-pressed='true'],
.grades button:hover {
  background: var(--tint);
  color: var(--brand);
  border-color: var(--berry);
}
.importance-field input {
  width: 100%;
  margin: 0;
}
</style>
