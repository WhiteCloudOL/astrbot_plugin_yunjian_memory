<script setup lang="ts">
import { CloudCheck, CloudOff, Moon, RefreshCw, Search, Sun } from '@lucide/vue'
import icon from '../../../logo.png'
defineProps<{
  title: string
  name: string
  homeLabel: string
  searchLabel: string
  searchText: string
  refreshLabel: string
  themeLabel: string
  connected: boolean
  dark: boolean
  reading?: boolean
  busy?: boolean
  disabled?: boolean
}>()
defineEmits<{ home: []; find: []; refresh: []; theme: [] }>()
</script>
<template>
  <header class="station">
    <div class="station-inner">
      <UiButton class="product-home brandmark brand" :aria-label="homeLabel" @click="$emit('home')">
        <img :src="icon" alt="" width="34" height="34" />
        <b>{{ title }}</b>
        <span>{{ name }}</span>
      </UiButton>
      <slot name="context" />
      <div class="station-tools">
        <UiButton
          class="station-query"
          :aria-label="searchText + ' Ctrl K · ' + searchLabel"
          aria-keyshortcuts="Control+k Meta+k"
          :title="searchText + '（Ctrl + K）'"
          :disabled="disabled || busy"
          @click="$emit('find')"
        >
          <Search /><span>{{ searchText }}</span
          ><kbd>Ctrl K</kbd>
        </UiButton>
        <div class="sync-set">
          <UiButton
            class="station-sync"
            :class="{ inactive: !connected }"
            :aria-label="refreshLabel"
            :title="connected ? '已连接 · ' + refreshLabel : refreshLabel"
            :disabled="reading || busy"
            @click="$emit('refresh')"
          >
            <RefreshCw v-if="reading" class="turning" /><CloudCheck v-else-if="connected" /><CloudOff
              v-else
            />
          </UiButton>
          <span>{{ reading ? '同步中' : connected ? '已连接' : '未连接' }}</span>
        </div>
        <div class="station-theme">
          <UiButton
            class="theme-btn"
            :title="dark ? '切换到草莓奶霜' : '切换到黑巧莓果'"
            :aria-label="themeLabel"
            @click="$emit('theme')"
          >
            <Sun v-if="dark" /><Moon v-else />
          </UiButton>
          <slot name="themeOptions" />
        </div>
        <slot />
      </div>
    </div>
    <i v-if="reading" class="loading-line" aria-hidden="true" />
  </header>
</template>
<style scoped>
.station {
  position: sticky;
  top: 0;
  z-index: 23;
  isolation: isolate;
  background: color-mix(in srgb, var(--surface) 94%, transparent);
  border-bottom: 1px solid var(--line);
  backdrop-filter: blur(14px);
}
.station-inner,
.station-tools,
.station-theme,
.station .ui-button {
  display: flex;
  align-items: center;
  min-width: 0;
}
.station-inner {
  width: 100%;
  max-width: var(--portal-width, 1432px);
  margin: auto;
  height: calc(var(--mast-height, 74px) - 1px);
  padding-inline: var(--portal-pad, clamp(24px, 4vw, 64px));
  gap: 14px;
}
.station .product-home {
  flex: none;
  min-height: 44px;
  gap: 9px;
  white-space: nowrap;
  border-radius: 999px;
  border: 1px solid var(--line);
  padding: 5px 16px 5px 6px;
  background: var(--surface);
  box-shadow: var(--shadow);
  color: var(--color-text);
}
.product-home img {
  width: 33px;
  height: 33px;
  border-radius: 12px;
  flex: none;
}
.product-home b {
  font-size: 17px;
  font-weight: 750;
  letter-spacing: 0.015em;
}
.product-home span {
  color: var(--brand);
  font-size: 13px;
  font-weight: 650;
}
.station-tools {
  margin-left: auto;
  gap: clamp(10px, 1.34vw, 19px);
  justify-content: flex-end;
}
.station-query,
.station-sync,
.station-theme {
  flex: none;
  white-space: nowrap;
}
.station .station-query,
.station-sync {
  font-size: 13px;
  gap: 9px;
  color: var(--muted);
  height: 40px;
}
.station .station-query {
  border: 1px solid var(--line);
  border-radius: 13px;
  background: var(--subtle);
  padding: 0 10px 0 14px;
}
.station-query kbd {
  margin-left: 26px;
  padding: 2px 6px;
  border-radius: 7px;
  font: inherit;
  font-size: 11px;
  color: var(--muted);
  background: var(--surface);
  border: 1px solid var(--line);
  box-shadow: 0 1px 0 var(--line);
}
.sync-set {
  display: flex;
  align-items: center;
  gap: 0;
  font-size: 13px;
  font-weight: 580;
  color: var(--ok, var(--teal));
  white-space: nowrap;
}
.sync-set:has(.inactive) {
  color: var(--red);
}
.station .station-sync {
  font-weight: 600;
  min-width: 32px;
  color: inherit;
  padding: 0 6px 0 4px;
  border-radius: 12px;
}
.station .station-sync:hover {
  background: var(--mint, var(--teal-bg));
  color: inherit;
}

.station .station-sync.inactive {
  color: var(--red);
}
.station-theme {
  display: flex;
  align-items: center;
  border: 1px solid var(--line);
  border-radius: 999px;
  background: var(--surface);
}
.station-theme .theme-btn {
  width: 39px;
  height: 39px;
  justify-content: center;
  border-radius: 50%;
  color: var(--muted);
}
.station .ui-button:hover,
.station-theme:focus-within {
  color: var(--brand);
  border-color: var(--berry);
  background-color: var(--tint);
}
.station .ui-button:focus-visible {
  outline: 2px solid var(--brand);
  outline-offset: 3px;
}
.station svg {
  width: 18px;
  height: 18px;
}
.turning {
  animation: ui-spin 1.2s linear infinite;
}
.loading-line {
  position: absolute;
  left: 0;
  right: 0;
  bottom: -1px;
  height: 2px;
  background: linear-gradient(90deg, transparent, var(--berry), transparent);
  background-size: 65% 100%;
  background-repeat: no-repeat;
  animation: slide 1.3s ease-in-out infinite;
}
@keyframes slide {
  from {
    background-position: -200% 0;
  }
  to {
    background-position: 310% 0;
  }
}
@media (max-width: 1040px) {
  .station-query kbd {
    margin-left: 8px;
  }
  .station-tools,
  .station-inner {
    gap: 10px;
  }
  .sync-set > span {
    display: none;
  }
  .station .station-sync {
    width: 37px;
    justify-content: center;
  }
}
@media (max-width: 890px) {
  .station .station-query span,
  .station .station-query kbd {
    display: none;
  }
  .station .station-query {
    width: 39px;
    height: 39px;
    justify-content: center;
    border-radius: 50%;
    padding: 0;
  }
}
@media (max-width: 760px) {
  .station-inner {
    gap: 6px;
  }
  .station-tools {
    gap: 5px;
  }
  .station .product-home {
    min-height: 38px;
    padding: 3px 11px 3px 4px;
    gap: 6px;
  }
  .product-home b {
    font-size: 15px;
  }
  .product-home span {
    display: none;
  }
  .product-home img {
    width: 28px;
    height: 28px;
    border-radius: 10px;
  }
  .station .station-query,
  .station-theme .theme-btn,
  .station .station-sync {
    height: 38px;
    width: 38px;
  }
  .station .station-query,
  .station-theme {
    background: none;
    border-color: transparent;
  }
  .station .ui-button:hover {
    border-color: transparent;
  }
  .station .station-query svg,
  .station .theme-btn svg {
    width: 19px;
    height: 19px;
  }
}
@media (max-width: 380px) {
  .station .station-query,
  .station-theme .theme-btn,
  .station .station-sync {
    width: 34px;
  }
  .station-tools {
    gap: 2px;
  }
  .station .product-home {
    min-width: 0;
    padding: 4px;
    background: none;
    border: 0;
    box-shadow: none;
  }
}
</style>
