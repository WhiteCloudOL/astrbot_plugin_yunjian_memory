<script setup lang="ts">
import { ref } from 'vue'
import { FolderOpen } from '@lucide/vue'
defineOptions({ inheritAttrs: false })
const emit = defineEmits<{ change: [event: Event] }>()
const name = ref('')
function select(event: Event) {
  name.value = (event.target as HTMLInputElement).files?.[0]?.name || ''
  emit('change', event)
}
</script>
<template>
  <span class="ui-file">
    <input type="file" v-bind="$attrs" @change="select" />
    <span><FolderOpen aria-hidden="true" />选择文件</span>
    <small>{{ name || '尚未选择' }}</small>
  </span>
</template>
