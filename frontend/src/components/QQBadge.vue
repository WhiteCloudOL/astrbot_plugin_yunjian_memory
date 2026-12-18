<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { UserRound, UsersRound } from '@lucide/vue'
import { isQQ, qqName, requestQQ, requestPhoto } from '../qq'
import type { Identity } from '../types'

const props = withDefaults(
  defineProps<{
    identity: Identity
    group?: boolean
    size?: number
    photoOnly?: boolean
    showId?: boolean
  }>(),
  { size: 19 },
)
const root = ref<HTMLElement>()
const canvas = ref<HTMLCanvasElement>()
const visible = ref(false)
const shown = ref(false)
const name = computed(() => qqName(props.identity, props.group))
const id = computed(() => (props.group ? props.identity.group_id : props.identity.user_id))
const title = computed(
  () => (props.group ? '群 ' : 'QQ ') + (name.value !== id.value ? name.value + ' · ' : '') + id.value,
)
let observer: IntersectionObserver | undefined
onMounted(() => {
  if (!root.value || !('IntersectionObserver' in window)) {
    visible.value = true
    return
  }
  observer = new IntersectionObserver((entries) => {
    visible.value = entries.some((e) => e.isIntersecting)
  })
  observer.observe(root.value)
})
onBeforeUnmount(() => observer?.disconnect())
watch(
  () => [
    visible.value,
    props.group,
    props.identity.platform_id,
    props.identity.adapter_id,
    props.identity.bot_id,
    props.identity.persona_id,
    props.identity.group_id,
    props.identity.user_id,
  ],
  (_, __, cleanup) => {
    shown.value = false
    if (!visible.value || !isQQ(props.identity)) return
    const done = requestQQ(props.identity)
    const clear = requestPhoto(props.identity, props.group, (image) => {
      const target = canvas.value?.getContext('2d')
      if (!image || !target) return
      target.clearRect(0, 0, 100, 100)
      target.drawImage(image, 0, 0, 100, 100)
      shown.value = true
    })
    cleanup(() => {
      done?.()
      clear?.()
    })
  },
  { flush: 'post' },
)
</script>
<template>
  <span ref="root" :title="title" class="qq-badge" :class="{ room: group }">
    <span class="portrait" :style="{ width: size + 'px', height: size + 'px' }" aria-hidden="true">
      <canvas v-show="shown" ref="canvas" width="100" height="100"></canvas>
      <component v-if="!shown" :is="group ? UsersRound : UserRound" />
    </span>
    <span v-if="!photoOnly" class="ellipsis"
      ><span v-if="group">群 </span>{{ name
      }}<span v-if="showId && name !== id" class="muted"> · {{ id }}</span></span
    >
  </span>
</template>
<style scoped>
.qq-badge {
  display: inline-flex;
  align-items: center;
  vertical-align: middle;
  gap: 5px;
  min-width: 0;
  max-width: 100%;
}
.portrait {
  flex: none;
  border-radius: 50%;
  overflow: hidden;
  display: inline-grid;
  place-items: center;
  background: var(--subtle);
  color: var(--primary);
  box-shadow: inset 0 0 0 1px var(--line);
}
.room .portrait {
  border-radius: 28%;
  color: var(--teal);
}
.portrait canvas {
  display: block;
  width: 100%;
  height: 100%;
}
.portrait svg {
  width: 62%;
  height: 62%;
}
</style>
