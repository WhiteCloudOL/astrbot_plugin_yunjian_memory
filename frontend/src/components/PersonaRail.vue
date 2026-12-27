<script setup lang="ts">
import { computed, ref, onMounted, onUnmounted } from 'vue'
import { UserRound } from '@lucide/vue'
import { personaName, personaOptions } from '../workspace'
import Choice from './Choice.vue'
const model = defineModel<string>()
defineProps<{ disabled?: boolean; label?: string }>()
const emit = defineEmits<{ change: [] }>()
const space = window.matchMedia('(max-width:640px)')
const narrow = ref(space.matches)
function fit() {
  narrow.value = space.matches
}
onMounted(() => space.addEventListener('change', fit))
onUnmounted(() => space.removeEventListener('change', fit))
const options = computed(() => personaOptions('全部角色'))
const visible = computed(() => {
  const shown = options.value.slice(0, narrow.value ? 3 : 4)
  if (model.value && !shown.some((item) => item.value === model.value)) {
    const other = { label: personaName(model.value), value: model.value }
    if (shown.length === 1) shown.push(other)
    else shown.splice(-1, 1, other)
  }
  return shown
})
function choose(id: string) {
  if ((model.value || '') === id) return
  model.value = id
  emit('change')
}
</script>
<template>
  <div class="persona-select" role="group" :aria-label="label || '按角色查看记忆'">
    <span class="rail-label">按角色</span>
    <div class="persona-strip">
      <div v-rail class="role-switches">
        <UiButton
          v-for="(item, index) in visible"
          :key="item.value"
          :disabled="disabled"
          :aria-pressed="(model || '') === item.value"
          :title="item.value ? item.label + ' · ' + item.value : item.label"
          @click="choose(item.value)"
        >
          <i v-if="index" aria-hidden="true"><UserRound /></i>
          <span class="ellipsis">{{ item.label }}</span>
        </UiButton>
      </div>
      <Choice
        free
        :model-value="model"
        placeholder="全部角色"
        :options="options"
        aria-label="人格"
        :disabled="disabled"
        @update:model-value="choose($event || '')"
        class="extra-selector"
      >
        <template #label><span class="more-label">更多角色</span></template>
      </Choice>
    </div>
  </div>
</template>
<style scoped>
.persona-select,
.persona-strip,
.role-switches {
  display: flex;
  align-items: center;
  max-width: 100%;
  min-width: 0;
}
.persona-select {
  gap: 11px;
}
.rail-label {
  flex: none;
  font-size: 13px;
  color: var(--muted);
  font-weight: 540;
}
.persona-strip {
  padding: 4px;
  gap: 4px;
  background: var(--subtle);
  border: 1px solid var(--line);
  border-radius: 999px;
}
.role-switches {
  gap: 3px;
  flex: 1;
}
.role-switches button {
  display: flex;
  align-items: center;
  justify-content: center;
  min-height: 35px;
  max-width: 144px;
  min-width: 0;
  border-radius: 999px;
  outline-offset: -2px;
  font-size: 13px;
  font-weight: 570;
  padding: 4px 12px;
  gap: 7px;
  color: var(--muted);
  flex: 0 1 auto;
}
.role-switches button:first-child {
  flex-shrink: 0;
}
.role-switches button:hover,
.role-switches button[aria-pressed='true'] {
  color: var(--brand);
}
.role-switches button i {
  display: grid;
  place-items: center;
  border-radius: 50%;
  background: var(--tint);
  width: 24px;
  height: 24px;
  flex: none;
  color: var(--brand);
}
.role-switches button:nth-child(3) i {
  background: var(--purple-bg);
  color: var(--purple);
}
.role-switches button:nth-child(4) i {
  background: var(--teal-bg);
  color: var(--teal);
}
.role-switches button i svg {
  width: 14px;
  height: 14px;
}
.persona-strip :deep(.extra-selector) {
  background: transparent;
  box-shadow: none;
  border: 0;
  border-radius: 50%;
  flex: none;
  width: 34px;
  min-height: 34px;
  justify-content: center;
  padding: 0;
}
.persona-strip :deep(.extra-selector:is(:hover, :focus-visible, [aria-expanded='true'])) {
  background: var(--surface);
}
.more-label {
  display: none;
}
@media (max-width: 1060px) {
  .role-switches button {
    max-width: 115px;
  }
}
@media (max-width: 640px) {
  .persona-select {
    width: 100%;
    gap: 7px;
  }
  .rail-label {
    font-size: 12px;
  }
  .persona-strip {
    flex: 1;
  }
  .role-switches button {
    max-width: none;
    font-size: 12px;
    padding: 5px 9px;
    gap: 4px;
    flex: 1 1 auto;
  }
  .role-switches button:first-child {
    flex: 0 0 auto;
  }
  .role-switches button i {
    height: 21px;
    width: 21px;
  }
}
@media (max-width: 405px) {
  .role-switches button {
    padding-inline: 6px;
  }
  .role-switches button i {
    width: 18px;
    height: 18px;
  }
}
@media (max-width: 375px) {
  .role-switches button i {
    display: none;
  }
}
</style>
