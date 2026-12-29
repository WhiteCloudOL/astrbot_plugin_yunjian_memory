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
  Clock4,
  PenLine,
  CircleCheck,
  Clock3,
  CloudOff,
  FlaskConical,
  LayoutDashboard,
  Network,
  RefreshCw,
  Settings2,
  ShieldAlert,
  TriangleAlert,
  Users,
  X,
} from '@lucide/vue'
import WorkbenchBar from './ui/WorkbenchBar.vue'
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
const QuickFind = defineAsyncComponent(() => import('./components/QuickFind.vue'))
const finding = ref(false)
const MemoryDrawer = defineAsyncComponent(() => import('./components/MemoryDrawer.vue'))
const theme = ref<'auto' | 'light' | 'dark'>('auto')
const dark = computed(() => (theme.value === 'auto' ? hostDark.value : theme.value === 'dark'))
const menu = ref(false)
const shortcutPages: PageKey[] = ['home', 'memories', 'settings']
const lastRead = ref('')
const connected = ref(false)
const foldedActive = computed(() => !shortcutPages.includes(current.value))
const rootError = ref('')
const reading = ref(false)
const switching = ref(false)
// A quick return must start a new visit, even while Suspense still displays a discarded draft.
const visit = ref(0)
watch(current, () => visit.value++)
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
  const mode = dark.value ? 'dark' : 'light'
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
  switching.value = false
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
    connected.value = true
    lastRead.value = new Date().toLocaleTimeString('zh-CN', {
      hour: '2-digit',
      minute: '2-digit',
      hour12: false,
    })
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
    connected.value = false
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
function find(event: KeyboardEvent) {
  if ((!event.ctrlKey && !event.metaKey) || event.key.toLowerCase() !== 'k' || event.isComposing) return
  if (!overview.value || locked.value || mutation.value || document.querySelector('dialog[open]')) return
  event.preventDefault()
  menu.value = false
  finding.value = true
}
function warnUnsaved(event: BeforeUnloadEvent) {
  if (dirty.value) {
    event.preventDefault()
    event.returnValue = true
  }
}
function onPreloadFailure(event: Event) {
  event.preventDefault()
  switching.value = false
  rootError.value = '页面资源未能加载，请从 AstrBot 重新打开云笺记忆'
  overview.value = null
}

watch(changed, () => void refresh(true))
watch(live, schedule)
onMounted(() => {
  document.addEventListener('keydown', find)
  document.addEventListener('pointerdown', closeMenu)
  document.addEventListener('focusin', closeMenu)
  document.addEventListener('visibilitychange', schedule)
  window.addEventListener('beforeunload', warnUnsaved)
  window.addEventListener('vite:preloadError', onPreloadFailure)
  void refresh()
})
onBeforeUnmount(() => {
  ++request
  clearTimeout(poll)
  disconnect?.()
  document.removeEventListener('keydown', find)
  document.removeEventListener('pointerdown', closeMenu)
  document.removeEventListener('focusin', closeMenu)
  document.removeEventListener('visibilitychange', schedule)
  window.removeEventListener('beforeunload', warnUnsaved)
  window.removeEventListener('vite:preloadError', onPreloadFailure)
})
</script>
<template>
  <WorkbenchBar
    title="云笺记忆"
    name="Yunjian"
    home-label="云笺记忆 Yunjian 首页"
    search-label="快速查找"
    search-text="搜索设置、角色、记忆"
    refresh-label="刷新页面数据"
    :theme-label="dark ? '切换到草莓奶霜' : '切换到黑巧莓果'"
    :dark="dark"
    :connected="!!overview && connected"
    :reading="reading || switching || loadingViews > 0"
    :busy="mutation"
    :disabled="!overview"
    @home="navigate('home')"
    @find="finding = true"
    @theme="theme = dark ? 'light' : 'dark'"
    @refresh="reloadPage"
  >
    <template #themeOptions>
      <label class="switch-theme" title="选择主题或跟随宿主">
        <ChevronDown />
        <Choice
          v-model="theme"
          aria-label="显示主题"
          :options="{ auto: '跟随宿主', light: '浅色 · 草莓奶霜', dark: '深色 · 黑巧莓果' }"
        />
      </label>
    </template>
  </WorkbenchBar>
  <div class="nav-anchor" ref="navAnchor" @keydown.esc="menu = false">
    <nav v-rail id="nav" class="page-strip" :class="{ opened: menu }" aria-label="云笺记忆">
      <UiButton
        v-for="(label, key) in pages"
        :key="key"
        type="button"
        :disabled="!overview || mutation"
        :class="{ extra: !shortcutPages.includes(key) }"
        :aria-current="current === key ? 'page' : undefined"
        @click="navigate(key)"
      >
        <component :is="pageIcons[key]" />{{ label }}
      </UiButton>
    </nav>
    <UiButton
      class="mobile-nav"
      :class="{ on: foldedActive && !menu }"
      aria-controls="nav"
      :aria-expanded="menu"
      :disabled="!overview || mutation"
      @click="menu = !menu"
    >
      {{ menu ? '收起' : foldedActive ? pages[current] : '更多'
      }}<ChevronDown :style="{ rotate: menu ? '180deg' : undefined }" />
    </UiButton>
    <div class="portal-info" v-if="overview">
      <span v-if="dirty" class="pending"><PenLine />有未保存的改动</span>
      <template v-else-if="lastRead"><Clock4 />{{ lastRead }} 更新</template>
    </div>
  </div>
  <main tabindex="-1" class="workspace" :aria-busy="switching">
    <div v-if="overview" :inert="switching">
      <Suspense @pending="switching = true" @resolve="switching = false">
        <component :is="views[current]" :key="visit" />
      </Suspense>
    </div>
    <State
      v-else-if="locked || rootError"
      :title="locked ? '无法访问' : '连接未完成'"
      :hint="locked || rootError"
      @retry="reloadPage"
    >
      <template #icon><ShieldAlert v-if="locked" /><CloudOff v-else /></template>
      <UiButton class="btn primary" type="button" @click="reloadPage"><RefreshCw />重新连接</UiButton>
    </State>
    <State v-else busy />
  </main>
  <QuickFind v-if="finding && overview" @close="finding = false" />
  <MemoryDrawer v-if="overview && drawer" :source="drawer" />
  <DialogFrame v-if="confirmation" :title="confirmation.title" @close="confirmation.finish(false)">
    <div class="row align-start">
      <TriangleAlert v-if="confirmation.destructive" class="danger" />
      <ShieldAlert v-else class="accent" />
      <p class="pre">{{ confirmation.text }}</p>
    </div>
    <label v-if="confirmation.phrase" class="field">
      输入「{{ confirmation.phrase }}」以确认
      <UiInput type="text" v-model="phrase" autocomplete="off" />
    </label>
    <template #footer>
      <UiButton type="button" class="btn" @click="confirmation.finish(false)">取消</UiButton>
      <UiButton
        type="button"
        class="btn"
        :class="confirmation.destructive ? 'danger-fill' : 'primary'"
        :disabled="!!confirmation.phrase && phrase !== confirmation.phrase"
        @click="confirmation.finish(true)"
      >
        {{ confirmation.action }}
      </UiButton>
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
    <UiButton type="button" class="icon-btn ghost" aria-label="关闭提示" @click="toast = null"
      ><X
    /></UiButton>
  </div>
</template>
