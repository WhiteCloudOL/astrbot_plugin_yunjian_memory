<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { Plus, ListPlus, Tags, X } from '@lucide/vue'

const props = defineProps<{ input: string; name: string; title: string; invalid: boolean; empty: string }>()
const model = defineModel<string>({ required: true })
const batch = ref(false)
const inputField = ref<HTMLInputElement>()
const chips = ref<HTMLElement>()
const entering = ref('')
const items = computed(() => {
  const lines = model.value.split('\n')
  if (entering.value && entering.value === lines.at(-1)) lines.pop()
  return [...new Set(lines.map((s) => s.trim()).filter(Boolean))]
})
watch(model, (v) => {
  if (entering.value && v.split('\n').at(-1) !== entering.value) entering.value = ''
})
function update(s: string) {
  const committed = items.value
  entering.value = s
  model.value = [...committed, s].join('\n')
}
function finish() {
  const next = [...new Set([...items.value, entering.value.trim()].filter(Boolean))]
  entering.value = ''
  model.value = next.join('\n')
}
function accept(event: KeyboardEvent) {
  if (event.isComposing || event.keyCode === 229) return
  event.preventDefault()
  finish()
}
function paste(event: ClipboardEvent) {
  const text = event.clipboardData?.getData('text/plain')
  if (!text) return
  const separator = props.name === 'trusted_plugins' ? /[\r\n,，;；]+/ : /[\r\n]+/
  if (!separator.test(text)) return
  event.preventDefault()
  const el = event.target as HTMLInputElement
  const combined =
    el.value.slice(0, el.selectionStart ?? 0) + text + el.value.slice(el.selectionEnd ?? el.value.length)
  const next = [
    ...new Set([
      ...items.value,
      ...combined
        .split(separator)
        .map((s) => s.trim())
        .filter(Boolean),
    ]),
  ]
  entering.value = ''
  model.value = next.join('\n')
}
function remove(item: string) {
  model.value = [...items.value.filter((s) => s !== item), entering.value].filter(Boolean).join('\n')
  void nextTick(() => inputField.value?.focus({ preventScroll: true }))
}
function toggle() {
  finish()
  batch.value = !batch.value
  void nextTick(() => document.getElementById(props.input)?.focus({ preventScroll: true }))
}
</script>
<template>
  <div class="tag-editor">
    <div v-if="batch" class="batch">
      <UiTextarea
        :id="input"
        v-model="model"
        rows="4"
        spellcheck="false"
        :aria-invalid="invalid"
        placeholder="每行一项，重复内容将自动合并"
      />
    </div>
    <div v-else class="tagbox" :class="{ invalid }">
      <div ref="chips" class="items">
        <span v-for="item in items" :key="item" class="chip">
          <span>{{ item }}</span>
          <UiButton :aria-label="'移除 ' + item" @click="remove(item)"><X /></UiButton>
        </span>
        <UiInput
          ref="inputField"
          :id="input"
          :model-value="entering"
          @update:model-value="update"
          :aria-invalid="invalid"
          :placeholder="
            items.length
              ? '继续添加…'
              : name === 'custom_rules'
                ? '粘贴单条 JSON，或使用下方规则生成器'
                : name === 'capture_sessions'
                  ? '例如 qq:GroupMessage:123'
                  : '输入一项后回车，可粘贴多行'
          "
          spellcheck="false"
          autocomplete="off"
          @keydown.enter="accept"
          @keydown.backspace="
            !entering &&
            !$event.isComposing &&
            chips?.querySelector<HTMLButtonElement>('.chip:last-of-type button')?.focus()
          "
          @paste="paste"
          @blur="finish"
        />
      </div>
      <UiButton
        :disabled="!entering.trim()"
        class="btn small add"
        :aria-label="'添加到' + title"
        @pointerdown.prevent
        @click="finish"
        ><Plus />添加</UiButton
      >
    </div>
    <div class="row between wrap options">
      <span class="hint">{{ items.length ? '已添加 ' + items.length + ' 项' : empty }}</span>
      <UiButton class="link" @click="toggle">
        <template v-if="batch"><Tags />标签编辑</template>
        <template v-else><ListPlus />批量编辑</template>
      </UiButton>
    </div>
  </div>
</template>
<style scoped>
.tag-editor {
  width: 100%;
  display: grid;
  gap: 5px;
  min-width: 0;
}
.tagbox,
.items,
.chip,
.chip button {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}
.tagbox {
  border: 1px solid var(--border);
  border-radius: 16px;
  padding: 8px 9px 8px 10px;
  background: var(--surface);
  transition:
    box-shadow 0.2s,
    border-color 0.2s;
}
.tagbox:focus-within {
  border-color: var(--berry);
  box-shadow: var(--ui-ring);
}
.tagbox.invalid {
  border-color: var(--red);
}
.tagbox .items {
  flex: 1;
  flex-wrap: wrap;
}
.chip {
  background: var(--tint);
  border-radius: 17px;
  padding: 3px 4px 3px 12px;
  max-width: 100%;
  color: var(--brand);
  font-weight: 550;
  font-size: 13px;
  overflow-wrap: anywhere;
  line-height: 1.55;
}
.chip button {
  justify-content: center;
  width: 26px;
  height: 26px;
  border-radius: 50%;
  flex: none;
  color: inherit;
}
.chip button:hover {
  background: var(--surface);
}
.chip svg {
  width: 15px;
  height: 15px;
}
.tagbox .items input.ui-input:not([type='range']) {
  flex: 1 1 145px;
  min-width: 0;
  min-height: 32px;
  border: 0;
  padding: 3px 5px;
  font-size: 13px;
  background: transparent;
  box-shadow: none;
}
.tagbox .items input.ui-input:focus {
  outline: none;
}
.add {
  align-self: flex-end;
}
.options {
  gap: 4px;
  padding-inline: 3px;
}
.options .link {
  font-size: 12px;
  min-height: 30px;
}
.options svg {
  width: 15px;
  height: 15px;
}
.batch textarea {
  line-height: 1.65;
}
@media (max-width: 520px) {
  .tagbox {
    padding: 7px;
  }
  .tagbox .items input.ui-input:not([type='range']) {
    min-height: 36px;
    font-size: 13px;
    padding-inline: 3px;
  }
  .tagbox .btn {
    padding-inline: 8px;
    min-height: 34px;
  }
  .options .link {
    min-height: 34px;
  }
}
</style>
