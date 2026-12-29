<script setup lang="ts">
import PersonaRail from '../components/PersonaRail.vue'
import PersonPortrait from '../components/PersonPortrait.vue'
import { isQQ } from '../qq'
import QQBadge from '../components/QQBadge.vue'
import { computed, onMounted, onUnmounted, ref, shallowRef, watch } from 'vue'
import {
  BookOpen,
  Check,
  ChevronRight,
  Contact,
  Layers,
  List,
  LayoutGrid,
  Heart,
  Clock3,
  X,
  FlaskConical,
  Activity,
  Network,
  Pencil,
  Plus,
  Search,
  UserRound,
  UsersRound,
} from '@lucide/vue'
import { post, useLoad } from '../api'
import { chartDays, compact, identityOf, numberText, percent, stamp } from '../format'
import {
  changed,
  refreshing,
  confirmAction,
  createMemory,
  go,
  guardDraft,
  mutate,
  mutation,
  notify,
  overview,
  personaName,
  showMemory,
} from '../workspace'
import { emptyIdentity, type Identity, type MemoryKind, type Person } from '../types'
import DialogFrame from '../components/DialogFrame.vue'
import MemoryLinks from '../components/MemoryLinks.vue'
import PageNav from '../components/PageNav.vue'
import PurgeForm from '../components/PurgeForm.vue'
import State from '../components/State.vue'
import TrendChart from '../components/TrendChart.vue'

const q = ref('')
const persona = ref('')
const filters = shallowRef({ q: '', persona_id: '' })
const profiles = ref<HTMLElement>()
const page = ref(1)
const size = ref(0)
const list = useLoad(
  (signal) => post('people', { ...filters.value, page: page.value, size: size.value }, signal),
  false,
)
let first = 0
let observer: ResizeObserver | undefined
let resizeTimer: ReturnType<typeof setTimeout> | undefined
onMounted(() => {
  const grid = profiles.value!
  function fitPage() {
    if (!grid.clientWidth) return
    // Read the actual auto-fill tracks, including those in the AstrBot iframe.
    const columns = getComputedStyle(grid).gridTemplateColumns.split(' ').length
    const next = Math.ceil(18 / columns) * columns
    if (next === size.value) return
    size.value = next
    page.value = Math.floor(first / next) + 1
    void list.run(true)
  }
  fitPage()
  let width = grid.clientWidth
  observer = new ResizeObserver(() => {
    if (width === grid.clientWidth) return
    width = grid.clientWidth
    clearTimeout(resizeTimer)
    resizeTimer = setTimeout(fitPage, 100)
  })
  observer.observe(grid)
})
onUnmounted(() => {
  observer?.disconnect()
  clearTimeout(resizeTimer)
})
const identity = shallowRef<Identity | null>(null)
const profile = useLoad((signal) => post('person', { identity: identity.value! }, signal), false)
const edit = ref(false)
const form = ref({ name: '', aliases: '', binding: '', profile_version: undefined as string | undefined })
const original = ref('')
const dirty = computed(() => edit.value && original.value !== JSON.stringify(form.value))
guardDraft(dirty)
const rows = ref(window.matchMedia('(max-width: 600px)').matches)
function clear(all = false) {
  if (all) persona.value = ''
  q.value = ''
  search()
}
const currentTab = ref('all')
const tabs: Record<string, { label: string; types?: MemoryKind[] }> = {
  all: { label: '时间线' },
  interests: { label: '偏好与档案', types: ['preference', 'profile', 'fact'] },
  events: { label: '共同经历', types: ['episode', 'important', 'plan', 'summary'] },
  relations: { label: '关系与情绪', types: ['relation', 'emotion', 'status'] },
}
const pageLinks = 24
const shownLinks = ref(pageLinks)
watch([currentTab, identity], () => (shownLinks.value = pageLinks))
const memories = computed(() => {
  const match = tabs[currentTab.value].types
  return (profile.value?.memories ?? [])
    .filter((m) => !match || match.includes(m.kind))
    .sort((a, b) => b.event_at - a.event_at)
})
function search() {
  filters.value = { q: q.value, persona_id: persona.value }
  void loadPage(1)
}
async function loadPage(n: number): Promise<void> {
  first = (n - 1) * size.value
  page.value = n
  if (!(await list.run(true)) || !list.value || list.value.items.length || page.value === 1) return
  const last = Math.max(1, Math.ceil(list.value.total / size.value))
  if (last < page.value) await loadPage(last)
}
function open(p: Person) {
  identity.value = identityOf(p)
  edit.value = false
  currentTab.value = 'all'
  void profile.run()
}
function begin(p: Person) {
  form.value = {
    name: p.name,
    aliases: p.aliases.join('\n'),
    binding: p.binding,
    profile_version: p.profile_version,
  }
  original.value = JSON.stringify(form.value)
  edit.value = true
}
async function close(cancel = false) {
  if (mutation.value) return
  if (dirty.value && !(await confirmAction('退出档案编辑？', '未保存的修改会丢失', '退出编辑', true)))
    return
  edit.value = false
  if (!cancel) identity.value = null
}
let savedProfile = false
async function save() {
  const previous = profile.value
  if (!previous || !identity.value || profile.busy) return
  const p = previous.person
  const binding = form.value.binding.trim()
  const aliases = [
    ...new Set(
      form.value.aliases
        .split(/\r?\n/)
        .map((s) => s.trim())
        .filter(Boolean),
    ),
  ]
  if (aliases.length > 20 || aliases.some((alias) => [...alias].length > 80))
    return notify('最多 20 个别名，每个不超过 80 字', true)
  const changedBinding = binding !== p.binding
  const text = changedBinding
    ? '即将修改「' +
      p.user_id +
      '」的跨平台绑定。相同绑定标识的私人账号可共享同人格记忆。请先核实均属于同一人'
    : '将更新人物称呼和别名，不会更改平台身份'
  if (!(await confirmAction('保存人物档案？', text, '保存档案', changedBinding))) return
  await mutate(async () => {
    const { person } = await post('profile', {
      identity: identity.value!,
      profile_version: form.value.profile_version,
      name: form.value.name.trim(),
      binding,
      aliases,
      confirm: true,
    })
    // The editor can reopen before the directory finishes refreshing.
    profile.value = { ...previous, person }
    savedProfile = true
    edit.value = false
    notify('人物档案已更新')
  })
}
function openAll() {
  const i = identity.value
  if (!i) return
  identity.value = null
  void go('memories', {
    filters: {
      user_id: i.user_id,
      persona_id: i.persona_id,
      platform_id: i.platform_id,
      adapter_id: i.adapter_id,
      bot_id: i.bot_id,
    },
  })
}
watch([changed, refreshing], () => {
  void loadPage(page.value)
  if (identity.value && !savedProfile && !edit.value) void profile.run(true)
  savedProfile = false
})
</script>
<template>
  <div class="page directory">
    <header class="page-head">
      <div class="row tight">
        <h1>人物与关系</h1>
        <span class="badge indigo">{{ numberText(list.value?.total ?? overview?.people) }} 份档案</span>
      </div>
      <UiButton class="btn" @click="go('graph', { filters: { persona_id: filters.persona_id } })"
        ><Network />探索图谱</UiButton
      >
    </header>
    <section class="panel toolbox" aria-label="人物筛选">
      <PersonaRail v-model="persona" label="按角色查看人物" :disabled="list.busy" @change="search()" />
      <form class="search-bar" @submit.prevent="search()">
        <div class="search grow">
          <Search /><UiInput
            type="search"
            v-model.trim="q"
            aria-label="查找人物"
            maxlength="256"
            placeholder="姓名、别名或用户 ID"
            @keydown.esc.prevent="clear()"
          />
          <UiButton
            v-if="q || filters.q"
            type="button"
            class="clear"
            aria-label="清空人物搜索"
            @click="clear()"
            ><X
          /></UiButton>
        </div>
        <UiButton type="submit" class="btn primary" :disabled="list.busy">查找</UiButton>
      </form>
      <div class="segment" v-rail role="group" aria-label="档案布局">
        <UiButton aria-label="卡片" title="卡片" :aria-pressed="!rows" @click="rows = false"
          ><LayoutGrid
        /></UiButton>
        <UiButton aria-label="列表" title="列表" :aria-pressed="rows" @click="rows = true"
          ><List
        /></UiButton>
      </div>
    </section>
    <section
      ref="profiles"
      class="grid profiles"
      :class="{ rows }"
      aria-label="人物档案"
      :aria-busy="list.busy"
      :inert="list.busy && !!list.value"
    >
      <State v-if="!list.value" :busy="list.busy" :error="list.error" @retry="list.run()" />
      <State
        v-else-if="!list.value.items.length"
        class="panel"
        title="暂无匹配的人物"
        :hint="
          filters.q || filters.persona_id
            ? '尝试更换姓名或角色，也可以清除筛选查看全部档案。'
            : '添加第一条记忆时填入平台身份，即可在这里查看对方的档案。'
        "
      >
        <template #icon><Contact /></template>
        <UiButton v-if="filters.q || filters.persona_id" class="btn" @click="clear(true)"
          >清除筛选</UiButton
        >
        <UiButton
          class="btn primary"
          @click="
            createMemory(
              filters.persona_id ? { ...emptyIdentity, persona_id: filters.persona_id } : undefined,
            )
          "
          ><Plus />新建记忆</UiButton
        >
      </State>
      <template v-else>
        <UiButton
          v-for="p in list.value.items"
          :key="JSON.stringify(identityOf(p))"
          class="panel profile"
          @click="open(p)"
        >
          <PersonPortrait :person="p" />
          <span class="scope">
            <span class="badge indigo" :title="personaName(p.persona_id)"
              ><UserRound />{{ compact(personaName(p.persona_id), 12) }}</span
            >
            <QQBadge v-if="p.group_id && isQQ(p)" class="muted" :identity="p" group show-id />
            <span v-else-if="p.group_id" class="row tight muted"
              ><UsersRound /><span class="ellipsis" :title="p.group_id">群 {{ p.group_id }}</span></span
            >
            <span v-else class="hint ellipsis" :title="p.adapter_id + ' · ' + p.bot_id"
              >{{ p.adapter_id }} · {{ p.bot_id }}</span
            >
          </span>
          <span class="stats">
            <span class="muted"
              ><Heart />熟悉度 <b>{{ percent(p.familiarity) }}</b></span
            >
            <span class="muted"
              ><BookOpen /><b>{{ numberText(p.count) }}</b> 条记忆</span
            >
          </span>
          <time class="hint" :title="stamp(p.last_at)"><Clock3 />{{ stamp(p.last_at, 'short') }}</time>
          <ChevronRight class="arrow" />
        </UiButton>
      </template>
    </section>
    <PageNav
      v-if="list.value?.items.length"
      :page="page"
      :size="size"
      :total="list.value.total"
      :busy="list.busy"
      @change="loadPage"
    />
    <DialogFrame
      v-if="identity"
      side
      :title="edit ? '编辑人物档案' : '人物档案'"
      :busy="mutation"
      @close="close"
    >
      <State v-if="!profile.value" :busy="profile.busy" :error="profile.error" @retry="profile.run()" />
      <template v-else>
        <section class="identity-card">
          <div class="row">
            <PersonPortrait :person="profile.value.person" detail />
            <UiButton
              v-if="!edit"
              class="btn small"
              :disabled="profile.busy"
              @click="begin(profile.value.person)"
              ><Pencil />编辑档案</UiButton
            >
          </div>
          <div class="attributes">
            <div>
              <small><UserRound />所属角色</small
              ><strong class="ellipsis" :title="personaName(identity.persona_id)">{{
                personaName(identity.persona_id)
              }}</strong>
            </div>
            <div>
              <small><Heart />熟悉度</small><strong>{{ percent(profile.value.person.familiarity) }}</strong>
            </div>
            <div>
              <small><BookOpen />相关记忆</small
              ><strong>{{ numberText(profile.value.person.count) }} 条</strong>
            </div>
          </div>
          <details class="identity-details">
            <summary class="row">
              <ChevronRight />详细资料
              <span class="hint">最近互动 {{ stamp(profile.value.person.last_at, 'short') }}</span>
            </summary>
            <dl class="kv">
              <dt>平台身份</dt>
              <dd v-if="isQQ(profile.value.person)">
                <QQBadge :identity="profile.value.person" show-id />
              </dd>
              <dd v-else>{{ identity.platform_id }} · {{ identity.user_id }}</dd>
              <template v-if="profile.value.person.group_id">
                <dt>来源群聊</dt>
                <dd v-if="isQQ(profile.value.person)">
                  <QQBadge :identity="profile.value.person" group show-id />
                </dd>
                <dd v-else>{{ profile.value.person.group_id }}</dd>
              </template>
              <dt>适配器 / 机器人</dt>
              <dd>{{ identity.adapter_id }} / {{ identity.bot_id }}</dd>
              <dt>人格 ID</dt>
              <dd>{{ identity.persona_id }}</dd>
              <template v-if="profile.value.person.aliases.length">
                <dt>全部别名</dt>
                <dd>{{ profile.value.person.aliases.join('、') }}</dd>
              </template>
              <dt>跨平台绑定</dt>
              <dd>{{ profile.value.person.binding || '未绑定' }}</dd>
              <dt>最后互动</dt>
              <dd>{{ stamp(profile.value.person.last_at) }}</dd>
            </dl>
          </details>
        </section>
        <form v-if="edit" id="person-form" class="stack" @submit.prevent="save">
          <fieldset class="stack" :disabled="mutation">
            <label class="field"
              >姓名或称呼<UiInput type="text" v-model="form.name" maxlength="80" autocomplete="off"
            /></label>
            <label class="field"
              >别名（每行一个，最多 20 个）<UiTextarea v-model="form.aliases" rows="3" maxlength="1500" />
            </label>
            <label class="field"
              >跨平台绑定标识<UiInput
                type="text"
                v-model.trim="form.binding"
                maxlength="80"
                autocomplete="off"
                placeholder="留空表示不绑定"
            /></label>
          </fieldset>
          <p class="notice warning">
            仅为同一个人的私人账号设置相同标识。绑定会影响同一人格下的记忆访问，不能凭昵称判断
          </p>
        </form>
        <template v-else>
          <section class="stack">
            <div class="row between wrap">
              <h3 class="row"><Network class="accent" />共同参与者与关联实体</h3>
              <UiButton
                v-if="profile.value.graph_focus"
                type="button"
                class="link"
                @click="
                  go('graph', {
                    graphFocus: profile.value.graph_focus,
                    filters: { persona_id: identity.persona_id },
                  })
                "
              >
                查看关系图谱<ChevronRight />
              </UiButton>
            </div>
            <p v-if="!profile.value.relations.length" class="hint">暂无可追溯的关系记录</p>
            <div v-else class="row wrap">
              <UiButton
                v-for="(r, i) in profile.value.relations"
                :key="i"
                type="button"
                class="entity"
                @click="showMemory(r.memory_id)"
              >
                <QQBadge v-if="r.identity && isQQ(r.identity)" :identity="r.identity" show-id />
                <span v-else>{{ r.name }}</span>{{ r.relation ? ' · ' + r.relation : '' }} <ChevronRight />
              </UiButton>
            </div>
            <p class="hint">共同参与表示双方出现在同一事件里。点击查看对应记忆</p>
          </section>
          <section class="stack tight">
            <div class="row between">
              <h3 class="row"><Layers class="accent" />相关记忆</h3>
              <UiButton class="link" type="button" @click="openAll">
                全部 {{ profile.value.person.count }} 条<ChevronRight />
              </UiButton>
            </div>
            <div v-rail class="segment memory-tabs" role="group" aria-label="按记忆类型查看">
              <UiButton
                v-for="(t, k) in tabs"
                :key="k"
                type="button"
                :aria-pressed="currentTab === k"
                @click="currentTab = k"
              >
                {{ t.label }}
              </UiButton>
            </div>
            <p v-if="profile.value.memories.length < profile.value.person.count" class="hint">
              按事件时间显示最近
              {{ profile.value.memories.length }} 条记录中的匹配项。选择「全部」可继续查找
            </p>
            <MemoryLinks
              v-if="memories.length"
              :items="memories.slice(0, shownLinks)"
              time="event_at"
              status
            />
            <p v-else class="hint">当前类型暂无记录</p>
            <UiButton
              class="btn small"
              type="button"
              v-if="shownLinks < memories.length"
              @click="shownLinks += pageLinks"
            >
              再显示 {{ Math.min(pageLinks, memories.length - shownLinks) }} 条
            </UiButton>
          </section>
          <section v-if="profile.value.history.length" class="stack history">
            <h3 class="row"><Activity class="accent" />互动变化</h3>
            <TrendChart
              title="互动变化"
              :height="137"
              :labels="chartDays(profile.value.history)"
              :series="[
                {
                  name: '互动记录',
                  color: 'var(--plot-teal)',
                  values: profile.value.history.map((h) => h.count),
                },
              ]"
            />
          </section>
          <details class="fold">
            <summary class="danger">清理此人物的记忆</summary>
            <PurgeForm :identity="identity" @done="identity = null" />
          </details>
        </template>
      </template>
      <template #footer>
        <template v-if="edit">
          <UiButton type="button" class="btn" :disabled="mutation" @click="close(true)">取消</UiButton>
          <UiButton type="submit" form="person-form" class="btn primary" :disabled="mutation">
            <Check />保存档案
          </UiButton>
        </template>
        <template v-else-if="profile.value">
          <UiButton class="btn" @click="go('lab', { filters: identity })"
            ><FlaskConical />模拟召回</UiButton
          >
          <UiButton type="button" class="btn primary" @click="createMemory(identity)">
            <Plus />为此人添加记忆
          </UiButton></template
        >
      </template>
    </DialogFrame>
  </div>
</template>
<style scoped>
.directory .page-head {
  align-items: center;
}
.toolbox {
  display: grid;
  gap: 14px;
  grid-template-columns: minmax(0, 1.25fr) minmax(280px, 1fr) auto;
  align-items: center;
  padding: 16px 18px;
}
.toolbox .segment button {
  padding: 0;
  width: 37px;
  min-height: 35px;
}
.toolbox .segment .lucide {
  width: 17px;
  height: 17px;
}
.search-bar {
  display: flex;
  align-items: stretch;
  gap: 9px;
  min-width: 0;
}
.search-bar .search input {
  border-radius: 999px;
  padding-inline-end: 35px;
}
.search-bar .btn {
  padding-inline: 19px;
}
.clear {
  position: absolute;
  right: 5px;
  top: 50%;
  translate: 0 -50%;
  display: grid;
  place-items: center;
  border-radius: 50%;
  width: 29px;
  height: 29px;
  color: var(--muted);
}
.clear:hover {
  background: var(--tint);
  color: var(--brand);
}
.clear svg {
  width: 15px;
  height: 15px;
}
.profiles {
  grid-template-columns: repeat(auto-fill, minmax(min(280px, 100%), 1fr));
  gap: 18px;
}
.profiles > .empty {
  grid-column: 1/-1;
}
.profile {
  display: grid;
  align-items: center;
  grid-template-columns: minmax(0, 1fr) auto;
  grid-template-rows: minmax(64px, auto) auto auto auto;
  grid-template-areas: 'portrait arrow' 'identity identity' 'stats stats' 'date date';
  text-align: left;
  background:
    linear-gradient(155deg, color-mix(in srgb, var(--tint) 44%, transparent), transparent 48%),
    var(--surface);
  padding: 19px;
  gap: 14px 7px;
  transition:
    box-shadow var(--ease),
    border-color var(--ease),
    translate 240ms var(--ease-smooth);
}
.profile:hover {
  box-shadow: var(--ui-pop);
  border-color: color-mix(in srgb, var(--berry) 55%, var(--line));
  translate: 0 -2px;
}
.profile :deep(.portrait-line) {
  grid-area: portrait;
}
.scope {
  grid-area: identity;
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
  font-size: 12px;
}
.scope > .row {
  max-width: 100%;
  min-width: 0;
}
.scope .badge {
  max-width: 60%;
  flex: none;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.scope .lucide,
.stats svg,
.profile time svg {
  width: 14px;
  height: 14px;
}
.stats {
  grid-area: stats;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 7px;
  flex-wrap: wrap;
  border-top: 1px solid var(--line);
  padding-top: 13px;
}
.stats span,
.profile time {
  display: flex;
  align-items: center;
  gap: 5px;
  font-size: 12px;
}
.stats b {
  font-size: 14px;
  font-weight: 640;
  color: var(--text);
}
.stats svg {
  color: var(--primary);
}
.stats span:last-child svg {
  color: var(--purple);
}
.profile time {
  grid-area: date;
  margin-top: -6px;
}
.profile .arrow {
  grid-area: arrow;
  width: 16px;
  height: 16px;
  color: var(--muted);
  transition: translate 220ms var(--ease-smooth);
}
.profile:hover .arrow {
  color: var(--brand);
  translate: 2px 0;
}
.profiles.rows {
  row-gap: 10px;
}
.rows .profile {
  grid-column: 1/-1;
  grid-template-columns:
    minmax(170px, 1.15fr) minmax(115px, 0.85fr) minmax(185px, 1fr) minmax(90px, auto)
    auto;
  grid-template-rows: auto;
  grid-template-areas: 'portrait identity stats date arrow';
  gap: 18px;
  padding: 14px 18px;
  border-radius: 19px;
  background: var(--surface);
}
.rows .profile time {
  margin: 0;
}
.rows .stats {
  padding: 0;
  border: 0;
  justify-content: space-around;
}
.rows .scope {
  flex-direction: column;
  align-items: flex-start;
  gap: 3px;
}
.rows .scope .badge {
  max-width: 100%;
}
.rows .scope .hint {
  max-width: 100%;
}
.rows .profile:hover {
  translate: 0 0;
}
.identity-card {
  display: grid;
  gap: 16px;
  padding: 18px 18px 10px;
  border-radius: 21px;
  background: linear-gradient(138deg, var(--tint), var(--subtle) 75%);
}
.identity-card .row {
  min-width: 0;
}
.attributes {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  background: var(--surface);
  border-radius: 15px;
  padding: 13px 0;
}
.attributes div {
  display: grid;
  gap: 5px;
  min-width: 0;
  text-align: center;
  padding-inline: 6px;
}
.attributes div + div {
  border-inline-start: 1px solid var(--line);
}
.attributes small {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 5px;
  color: var(--muted);
}
.attributes strong {
  font-weight: 660;
  font-size: 16px;
}
.attributes .lucide {
  width: 14px;
  height: 14px;
  color: var(--primary);
}
.identity-details {
  margin-top: -9px;
}
.identity-details summary {
  gap: 4px;
  min-height: 37px;
  color: var(--brand);
  font-size: 13px;
}
.identity-details summary::-webkit-details-marker {
  display: none;
}
.identity-details summary .hint {
  margin-inline-start: auto;
}
.identity-details summary svg {
  width: 15px;
  height: 15px;
  transition: rotate 200ms var(--ease-smooth);
}
.identity-details[open] summary svg {
  rotate: 90deg;
}
.identity-details dl {
  padding-block: 8px;
}
.entity {
  max-width: 100%;
  text-align: left;
  padding: 8px 11px;
  font-size: 13px;
  color: var(--primary);
  background: var(--tint);
  border-radius: 999px;
  overflow-wrap: anywhere;
}
.entity .lucide {
  width: 14px;
  height: 14px;
}
.history {
  padding: 14px 16px 7px;
  border: 1px solid var(--line);
  border-radius: 17px;
}
.memory-tabs {
  width: 100%;
}
.memory-tabs button {
  flex: 1 0 auto;
}
@media (max-width: 1079px) {
  .toolbox {
    grid-template-columns: minmax(0, 1fr) auto;
    gap: 12px;
  }
  .toolbox .segment {
    grid-area: 1/2;
  }
  .search-bar {
    grid-column: 1/-1;
  }
}
@media (max-width: 900px) {
  .profiles {
    gap: 14px;
    grid-template-columns: repeat(auto-fill, minmax(min(266px, 100%), 1fr));
  }
  .rows .profile {
    grid-template-columns: minmax(180px, 1fr) minmax(0, 0.8fr) auto;
    grid-template-areas: 'portrait stats arrow' 'identity date arrow';
    gap: 9px 14px;
  }
  .rows .stats {
    display: grid;
    justify-content: start;
    gap: 5px;
  }
  .rows .scope {
    flex-direction: row;
    align-items: center;
    gap: 7px;
  }
  .rows .scope .badge {
    max-width: 60%;
  }
}
@media (max-width: 640px) {
  .directory .page-head {
    gap: 6px;
  }
  .directory .page-head h1 {
    font-size: 21px;
  }
  .directory .page-head .btn {
    font-size: 13px;
    min-height: 36px;
    padding-inline: 11px;
  }
  .toolbox {
    padding: 12px;
    gap: 10px;
  }
  .toolbox :deep(.persona-select) {
    grid-column: 1/-1;
  }
  .toolbox .segment {
    grid-area: 2/2;
  }
  .toolbox .segment button {
    width: 30px;
    min-height: 32px;
  }
  .search-bar {
    grid-column: 1;
    gap: 6px;
  }
  .search-bar .btn {
    padding-inline: 13px;
    min-height: 39px;
  }
  .search-bar .search input {
    font-size: 13px;
    padding-left: 33px;
    padding-right: 27px;
  }
  .search-bar .search > svg {
    left: 10px;
    width: 16px;
  }
  .clear {
    right: 3px;
  }
  .profile {
    padding: 16px;
  }
  .rows .profile {
    grid-template-columns: minmax(0, 1fr) auto;
    grid-template-areas: 'portrait stats' 'identity date';
    gap: 8px;
    padding: 13px;
  }
  .rows .profile .arrow {
    display: none;
  }
  .rows .stats {
    justify-content: end;
  }
  .rows .stats span {
    font-size: 11px;
    gap: 4px;
  }
  .rows .stats b {
    font-size: 13px;
  }
  .rows .scope {
    gap: 5px;
  }
  .rows .scope .hint {
    min-width: 0;
  }
  .rows .scope .badge {
    max-width: 54%;
  }
  .rows .profile time {
    justify-self: end;
  }
  .identity-card {
    padding: 14px 12px 7px;
  }
  .attributes strong {
    font-size: 15px;
  }
  .identity-card .btn {
    padding-inline: 8px;
  }
  .memory-tabs {
    display: grid;
    grid-template-columns: repeat(4, minmax(0, 1fr));
    border-radius: 999px;
  }
  .memory-tabs button {
    font-size: 12px;
    padding-inline: 2px;
  }
}
@media (max-width: 370px) {
  .directory .page-head h1 {
    font-size: 19px;
  }
  .directory .page-head .btn {
    min-height: 34px;
    padding-inline: 8px;
  }
  .directory .page-head .btn svg,
  .attributes .lucide {
    display: none;
  }
  .directory .page-head .badge {
    font-size: 11px;
  }
  .search-bar .btn {
    padding-inline: 10px;
  }
  .search-bar .search input {
    font-size: 12px;
  }
  .rows .profile {
    padding: 11px;
  }
  .rows .stats svg {
    display: none;
  }
  .memory-tabs {
    grid-template-columns: repeat(2, minmax(0, 1fr));
    border-radius: 18px;
  }
}
</style>
