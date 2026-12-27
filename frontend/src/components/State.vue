<script setup lang="ts">
import { Inbox, LoaderCircle, RefreshCw, WifiOff } from '@lucide/vue'
defineProps<{
  error?: string
  busy?: boolean
  title?: string
  hint?: string
  compact?: boolean
  onRetry?: () => void
}>()
</script>
<template>
  <div class="empty stack" :class="{ compact }" :role="error ? 'alert' : 'status'">
    <template v-if="busy"><LoaderCircle class="spin" /><span>正在读取…</span></template>
    <template v-else-if="error">
      <WifiOff class="danger" /><strong>暂时无法读取</strong>
      <p>{{ error }}</p>
      <UiButton v-if="onRetry" type="button" class="btn" @click="onRetry()"><RefreshCw />重试</UiButton>
    </template>
    <template v-else>
      <slot name="icon"
        ><Inbox v-if="compact" /><img
          v-else
          class="cat-art memory-guardian"
          src="../assets/characters/memory-catgirl.webp"
          width="144"
          height="134"
          alt=""
          decoding="async"
      /></slot>
      <strong>{{ title || '暂时没有记录' }}</strong>
      <p v-if="hint">{{ hint }}</p>
      <slot />
    </template>
  </div>
</template>
