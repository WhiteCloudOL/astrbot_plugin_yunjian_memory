<script setup lang="ts">
import Choice from './components/Choice.vue'

import {
  computed,
  defineAsyncComponent,
  nextTick,
  onBeforeUnmount,
  onMounted,
  ref,
  watch,
  watchEffect,
} from 'vue'
import {
  BookOpen,
  ChartNoAxesCombined,
  ChevronDown,
  CircleCheck,
  Clock3,
  CloudOff,
  FlaskConical,
  LayoutDashboard,
  Monitor,
  Moon,
  Network,
  RefreshCw,
  Settings2,
  ShieldAlert,
  Sun,
  TriangleAlert,
  Users,
  X,
} from '@lucide/vue'
import logo from '../../logo.png'
import DialogFrame from './components/DialogFrame.vue'
import State from './components/State.vue'
import Home from './pages/Home.vue'
import { connect, explain, hostDark, loadingViews, locked, post } from './api'
import {
  changed,
  confirmation,
  current,
  dirty,
  drawer,
  go,
  mayLeave,
  monitoringJobs,
  mutation,
  notify,
  overview,
  overviewPoll,
  pages,
  refreshing,
  toast,
  type PageKey,
} from './workspace'

const views = {
  home: Home,
  memories: defineAsyncComponent(() => import('./pages/Memories.vue')),
  people: defineAsyncComponent(() => import('./pages/People.vue')),
  graph: defineAsyncComponent(() => import('./pages/Graph.vue')),
  lab: defineAsyncComponent(() => import('./pages/Lab.vue')),
  lifecycle: defineAsyncComponent(() => import('./pages/Lifecycle.vue')),
  usage: defineAsyncComponent(() => import('./pages/Usage.vue')),
  settings: defineAsyncComponent(() => import('./pages/Settings.vue')),
}
const pageIcons = {
  home: LayoutDashboard,
  memories: BookOpen,
  people: Users,
  graph: Network,
  lab: FlaskConical,
  lifecycle: Clock3,
  usage: ChartNoAxesCombined,
  settings: Settings2,
}
const MemoryDrawer = defineAsyncComponent(() => import('./components/MemoryDrawer.vue'))
const theme = ref<'auto' | 'light' | 'dark'>('auto')
const themeIcon = computed(() => (theme.value === 'auto' ? Monitor : theme.value === 'dark' ? Moon : Sun))
const menu = ref(false)
const rootError = ref('')
const reading = ref(false)
const phrase = ref('')
const notice = ref<HTMLElement>()
const navAnchor = ref<HTMLElement>()
let disconnect: (() => void) | undefined
let request = 0
let poll: ReturnType<typeof setTimeout> | undefined
let dueAt = 0
const live = computed(
  () => current.value === 'home' || current.value === 'memories' || monitoringJobs.value,
)
function schedule() {
  clearTimeout(poll)
  if (document.hidden || !live.value || locked.value || !overview.value) return
  poll = setTimeout(() => void refresh(true, true), Math.max(0, dueAt - Date.now()))
}

watchEffect(() => {
  const mode = theme.value === 'auto' ? (hostDark.value ? 'dark' : 'light') : theme.value
  document.documentElement.dataset.mode = mode
  document.documentElement.style.setProperty('color-scheme', mode, 'important')
})
watch(confirmation, () => (phrase.value = ''))
watch(toast, async (t) => {
  await nextTick()
  if (t && notice.value?.showPopover && !notice.value.matches(':popover-open')) notice.value.showPopover()
})
watch(locked, (message) => {
  if (!message) return
  ++request
  clearTimeout(poll)
  overview.value = null
  confirmation.value?.finish(false)
  drawer.value = null
  dirty.value = false
  current.value = 'home'
  reading.value = false
  toast.value = null
})

async function refresh(silent = false, automatic = false) {
  const id = ++request
  clearTimeout(poll)
  if (!silent) reading.value = true
  rootError.value = ''
  try {
    if (!disconnect) disconnect = await connect()
    const result = await post('overview', {})
    if (id !== request) return
    overview.value = result
    if (automatic) overviewPoll.value++
    const working =
      result.index.state === 'building' ||
      (result.queue > 0 && !result.window_counts?.paused && !result.window_counts?.quota_exhausted) ||
      result.jobs.some((j) => j.state === 'running')
    // An empty job queue can still have open windows. Keep the visible
    // dashboard live even when it was opened before the first message.
    const next = result.window_counts?.windows[0]?.ready_at
    const delay =
      next && !result.window_counts.paused && !result.window_counts.quota_exhausted
        ? Math.max(8000, Math.min(60000, next * 1000 - Date.now() + 1000))
        : 60000
    dueAt = Date.now() + (working ? 8000 : delay)
    schedule()
  } catch (e) {
    if (id !== request || (e instanceof DOMException && e.name === 'AbortError')) return
    if (overview.value) notify(explain(e), true)
    else rootError.value = explain(e)
    dueAt = Date.now() + 60000
    schedule()
  } finally {
    if (id === request) reading.value = false
  }
}

async function reloadPage() {
  if (rootError.value || locked.value) {
    locked.value = ''
    disconnect?.()
    disconnect = undefined
    await refresh()
  } else if (await mayLeave()) {
    dirty.value = false
    refreshing.value++
    await refresh()
  }
}

function navigate(page: PageKey) {
  menu.value = false
  if (current.value !== page) void go(page)
}
function closeMenu(event: Event) {
  if (!navAnchor.value?.contains(event.target as Node)) menu.value = false
}
function warnUnsaved(event: BeforeUnloadEvent) {
  if (dirty.value) {
    event.preventDefault()
    event.returnValue = true
  }
}
function onPreloadFailure(event: Event) {
  event.preventDefault()
  rootError.value = '页面资源未能加载，请从 AstrBot 重新打开云笺记忆'
  overview.value = null
}

watch(changed, () => void refresh(true))
watch(live, schedule)
onMounted(() => {
  document.addEventListener('pointerdown', closeMenu)
  document.addEventListener('visibilitychange', schedule)
  window.addEventListener('beforeunload', warnUnsaved)
  window.addEventListener('vite:preloadError', onPreloadFailure)
  void refresh()
})
onBeforeUnmount(() => {
  ++request
  clearTimeout(poll)
  disconnect?.()
  document.removeEventListener('pointerdown', closeMenu)
  document.removeEventListener('visibilitychange', schedule)
  window.removeEventListener('beforeunload', warnUnsaved)
  window.removeEventListener('vite:preloadError', onPreloadFailure)
})
</script>
<template>
  <header class="topbar" :class="{ loading: reading || loadingViews > 0 }">
    <div class="top-inner">
      <button class="brand" type="button" @click="navigate('home')" aria-label="云笺记忆首页">
        <img :src="logo" alt="" width="39" height="39" />
        <span>云笺记忆<small>YUNJIAN MEMORY</small></span>
      </button>
      <div class="nav-anchor" ref="navAnchor" @keydown.esc="menu = false">
        <button
          class="btn mobile-nav"
          type="button"
          aria-controls="nav"
          :aria-expanded="menu"
          :disabled="!overview"
          @click="menu = !menu"
        >
          <component :is="pageIcons[current]" />{{ pages[current] }}<ChevronDown />
        </button>
        <nav id="nav" :class="{ opened: menu }" aria-label="云笺记忆">
          <button
            v-for="(label, key) in pages"
            :key="key"
            type="button"
            :disabled="!overview || mutation"
            :aria-current="current === key ? 'page' : undefined"
            @click="navigate(key)"
          >
            <component :is="pageIcons[key]" />{{ label }}
          </button>
        </nav>
      </div>
      <div class="header-actions row">
        <label class="switch-theme icon-btn ghost" title="切换主题">
          <component :is="themeIcon" />
          <Choice
            v-model="theme"
            aria-label="显示主题"
            :options="{ auto: '跟随宿主', light: '浅色', dark: '深色' }"
          />
        </label>
        <button
          type="button"
          class="icon-btn ghost"
          title="刷新页面数据"
          aria-label="刷新页面数据"
          :disabled="reading || mutation"
          @click="reloadPage"
        >
          <RefreshCw :class="{ spin: reading }" />
        </button>
      </div>
    </div>
  </header>
  <main tabindex="-1" class="workspace">
    <template v-if="overview">
      <component :is="views[current]" />
    </template>
    <State
      v-else-if="locked || rootError"
      :title="locked ? '无法访问' : '连接未完成'"
      :hint="locked || rootError"
      @retry="reloadPage"
    >
      <template #icon><ShieldAlert v-if="locked" /><CloudOff v-else /></template>
      <button class="btn primary" type="button" @click="reloadPage"><RefreshCw />重新连接</button>
    </State>
    <State v-else busy />
  </main>
  <MemoryDrawer v-if="overview && drawer" :key="drawer.id ?? 'new'" :source="drawer" />
  <DialogFrame v-if="confirmation" :title="confirmation.title" @close="confirmation.finish(false)">
    <div class="row align-start">
      <TriangleAlert v-if="confirmation.destructive" class="danger" />
      <ShieldAlert v-else class="accent" />
      <p class="pre">{{ confirmation.text }}</p>
    </div>
    <label v-if="confirmation.phrase" class="field">
      输入「{{ confirmation.phrase }}」以确认
      <input type="text" v-model="phrase" autocomplete="off" />
    </label>
    <template #footer>
      <button type="button" class="btn" @click="confirmation.finish(false)">取消</button>
      <button
        type="button"
        class="btn"
        :class="confirmation.destructive ? 'danger-fill' : 'primary'"
        :disabled="!!confirmation.phrase && phrase !== confirmation.phrase"
        @click="confirmation.finish(true)"
      >
        {{ confirmation.action }}
      </button>
    </template>
  </DialogFrame>
  <div
    v-if="toast"
    ref="notice"
    class="toast row"
    :class="{ failure: toast.error }"
    popover="manual"
    :role="toast.error ? 'alert' : 'status'"
  >
    <TriangleAlert v-if="toast.error" /><CircleCheck v-else />
    <span>{{ toast.text }}</span>
    <button type="button" class="icon-btn ghost" aria-label="关闭提示" @click="toast = null"><X /></button>
  </div>
</template>
