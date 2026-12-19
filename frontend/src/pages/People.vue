<script setup lang="ts">
import Choice from '../components/Choice.vue'
import { isQQ, qqName } from '../qq'
import QQBadge from '../components/QQBadge.vue'
import { computed, onMounted, onUnmounted, ref, shallowRef, watch } from 'vue'
import {
  BookOpen,
  Check,
  ChevronRight,
  Contact,
  Layers,
  Link2,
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
  mutate,
  mutation,
  notify,
  overview,
  personaName,
  personaOptions,
  showMemory,
} from '../workspace'
import type { Identity, MemoryKind, Person } from '../types'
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
const form = ref({ name: '', aliases: '', binding: '' })
const colors = ['indigo', 'teal', 'purple', 'blue', 'amber']
function displayName(p: Person) {
  return p.name && p.name !== p.user_id ? p.name : qqName(p)
}
const avatar = (p: Person) => [...(p.name || p.user_id).trim()].slice(0, 1).join('').toLocaleUpperCase()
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
function search(n = 1) {
  if (n === 1) filters.value = { q: q.value, persona_id: persona.value }
  first = (n - 1) * size.value
  page.value = n
  void list.run(true)
}
function open(p: Person) {
  identity.value = identityOf(p)
  edit.value = false
  currentTab.value = 'all'
  void profile.run()
}
function begin(p: Person) {
  form.value = { name: p.name, aliases: p.aliases.join('\n'), binding: p.binding }
  edit.value = true
}
async function close() {
  if (mutation.value) return
  if (edit.value && !(await confirmAction('退出档案编辑？', '未保存的修改会丢失', '退出编辑', true))) return
  edit.value = false
  identity.value = null
}
async function save() {
  const p = profile.value?.person
  if (!p || !identity.value) return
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
    await post('profile', {
      identity: identity.value!,
      name: form.value.name.trim(),
      binding,
      aliases,
      confirm: true,
    })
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
watch([changed, refreshing], async () => {
  await list.run(true)
  if (page.value > 1 && !list.value?.items.length) search(1)
  if (identity.value) await profile.run(true)
})
</script>
<template>
  <div class="page">
    <header class="page-head">
      <div class="row">
        <h1>人物与关系</h1>
        <span class="badge indigo">{{ numberText(list.value?.total ?? overview?.people) }} 份档案</span>
      </div>
      <button type="button" class="btn" @click="go('graph')"><Network />探索图谱</button>
    </header>
    <form class="search-bar" @submit.prevent="search()">
      <label class="search grow"
        ><Search /><input
          v-model.trim="q"
          type="search"
          aria-label="查找人物"
          maxlength="256"
          placeholder="查找姓名、别名或用户 ID"
      /></label>
      <Choice v-model="persona" free aria-label="按人格筛选" :options="personaOptions()" />
      <button type="submit" class="btn primary" :disabled="list.busy">查找</button>
    </form>
    <section
      ref="profiles"
      class="grid profiles"
      aria-label="人物档案"
      :aria-busy="list.busy"
      :inert="list.busy && !!list.value"
    >
      <State v-if="!list.value" :busy="list.busy" :error="list.error" @retry="list.run()" />
      <State
        v-else-if="!list.value.items.length"
        class="panel"
        title="暂无匹配的人物"
        hint="人物档案随记忆形成。创建记忆时请填入稳定的平台身份，避免把同名用户合为一人"
      >
        <template #icon><Contact /></template
        ><button type="button" class="btn" @click="createMemory()"><Plus />新建记忆</button>
      </State>
      <template v-else>
        <button
          v-for="(p, i) in list.value.items"
          :key="JSON.stringify(identityOf(p))"
          type="button"
          class="panel stack profile"
          @click="open(p)"
        >
          <span class="row">
            <QQBadge v-if="isQQ(p)" :identity="p" photo-only :size="43" />
            <span v-else class="avatar icon-tile" :class="colors[i % colors.length]">{{ avatar(p) }}</span>
            <span class="grow person-name">
              <strong class="ellipsis">{{ displayName(p) }}</strong>
              <small class="ellipsis muted"
                >{{ isQQ(p) ? (displayName(p) !== qqName(p) ? qqName(p) : 'QQ') : p.platform_id }} ·
                {{ p.user_id }}</small
              >
            </span>
            <Link2 v-if="p.binding" class="accent" aria-label="已绑定身份" /><ChevronRight class="soft" />
          </span>
          <QQBadge v-if="p.group_id && isQQ(p)" class="muted" :identity="p" group show-id />
          <span v-else-if="p.group_id" class="row muted tight">
            <UsersRound /><span class="ellipsis" :title="p.group_id">群 {{ p.group_id }}</span>
          </span>
          <span v-if="p.aliases.length" class="aliases ellipsis muted" :title="p.aliases.join('、')"
            >也叫 {{ p.aliases.join('、') }}</span
          >
          <span class="row wrap persona">
            <span class="badge indigo"><UserRound />{{ compact(personaName(p.persona_id), 12) }}</span
            ><span class="hint ellipsis">{{ p.adapter_id }} · {{ p.bot_id }}</span>
          </span>
          <span class="stack tight strength">
            <span class="row between"
              ><small class="muted">熟悉度</small><b>{{ percent(p.familiarity) }}</b></span
            >
            <span class="progress"><span :style="{ width: percent(p.familiarity) }"></span></span>
          </span>
          <span class="row between wrap"
            ><span class="row tight"><BookOpen />{{ numberText(p.count) }} 条</span
            ><time class="hint">{{ stamp(p.last_at, 'short') }}</time></span
          >
        </button>
      </template>
    </section>
    <PageNav
      v-if="list.value?.items.length"
      :page="page"
      :size="size"
      :total="list.value.total"
      :busy="list.busy"
      @change="search"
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
        <section class="stack">
          <div class="row">
            <QQBadge
              v-if="isQQ(profile.value.person)"
              :identity="profile.value.person"
              photo-only
              :size="45"
            />
            <span v-else class="avatar icon-tile">{{ avatar(profile.value.person) }}</span>
            <div class="grow">
              <h2>{{ displayName(profile.value.person) }}</h2>
              <p v-if="profile.value.person.aliases.length" class="hint">
                别名 {{ profile.value.person.aliases.join('、') }}
              </p>
            </div>
            <button type="button" v-if="!edit" class="btn" @click="begin(profile.value.person)">
              <Pencil />编辑档案
            </button>
          </div>
          <dl class="kv">
            <dt>平台身份</dt>
            <dd v-if="isQQ(profile.value.person)"><QQBadge :identity="profile.value.person" show-id /></dd>
            <dd v-else>{{ identity.platform_id }} · {{ identity.user_id }}</dd>
            <template v-if="profile.value.person.group_id"
              ><dt>来源群聊</dt>
              <dd v-if="isQQ(profile.value.person)">
                <QQBadge :identity="profile.value.person" group show-id />
              </dd>
              <dd v-else>{{ profile.value.person.group_id }}</dd></template
            >
            <dt>适配器 / 机器人</dt>
            <dd>{{ identity.adapter_id }} / {{ identity.bot_id }}</dd>
            <dt>人格</dt>
            <dd>
              {{ personaName(identity.persona_id)
              }}<small v-if="identity.persona_id !== personaName(identity.persona_id)" class="hint">
                · {{ identity.persona_id }}</small
              >
            </dd>
            <dt>跨平台绑定</dt>
            <dd>{{ profile.value.person.binding || '未绑定' }}</dd>
            <dt>最后互动</dt>
            <dd>{{ stamp(profile.value.person.last_at) }}</dd>
            <dt>熟悉度</dt>
            <dd>{{ percent(profile.value.person.familiarity) }}</dd>
          </dl>
        </section>
        <form v-if="edit" id="person-form" class="stack" @submit.prevent="save">
          <label class="field"
            >姓名或称呼<input type="text" v-model="form.name" maxlength="80" autocomplete="off"
          /></label>
          <label class="field"
            >别名（每行一个，最多 20 个）<textarea v-model="form.aliases" rows="3" maxlength="1500" />
          </label>
          <label class="field"
            >跨平台绑定标识<input
              type="text"
              v-model.trim="form.binding"
              maxlength="80"
              autocomplete="off"
              placeholder="留空表示不绑定"
          /></label>
          <p class="notice warning">
            仅为同一个人的私人账号设置相同标识。绑定会影响同一人格下的记忆访问，不能凭昵称判断
          </p>
        </form>
        <template v-else>
          <section v-if="profile.value.history.length" class="stack">
            <h3>互动变化</h3>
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
          <section class="stack">
            <div class="row between wrap">
              <h3 class="row"><Network class="accent" />共同参与者与关联实体</h3>
              <button
                v-if="profile.value.graph_focus"
                type="button"
                class="link"
                @click="go('graph', { graphFocus: profile.value.graph_focus })"
              >
                查看关系图谱<ChevronRight />
              </button>
            </div>
            <p v-if="!profile.value.relations.length" class="hint">暂无可追溯的关系记录</p>
            <div v-else class="row wrap">
              <button
                v-for="(r, i) in profile.value.relations"
                :key="i"
                type="button"
                class="entity"
                @click="showMemory(r.memory_id)"
              >
                <QQBadge v-if="r.identity && isQQ(r.identity)" :identity="r.identity" show-id />
                <span v-else>{{ r.name }}</span>{{ r.relation ? ' · ' + r.relation : '' }} <ChevronRight />
              </button>
            </div>
            <p class="hint">共同参与表示双方出现在同一事件里。点击查看对应记忆</p>
          </section>
          <section class="stack tight">
            <div class="row between">
              <h3 class="row"><Layers class="accent" />相关记忆</h3>
              <button class="link" type="button" @click="openAll">
                全部 {{ profile.value.person.count }} 条<ChevronRight />
              </button>
            </div>
            <div class="segment">
              <button
                v-for="(t, k) in tabs"
                :key="k"
                type="button"
                :aria-pressed="currentTab === k"
                @click="currentTab = k"
              >
                {{ t.label }}
              </button>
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
            <button
              class="btn small"
              type="button"
              v-if="shownLinks < memories.length"
              @click="shownLinks += pageLinks"
            >
              再显示 {{ Math.min(pageLinks, memories.length - shownLinks) }} 条
            </button>
          </section>
          <details class="fold">
            <summary class="danger">清理此人物的记忆</summary>
            <PurgeForm :identity="identity" @done="identity = null" />
          </details>
        </template>
      </template>
      <template #footer>
        <template v-if="edit">
          <button type="button" class="btn" :disabled="mutation" @click="edit = false">取消</button>
          <button type="submit" form="person-form" class="btn primary" :disabled="mutation">
            <Check />保存档案
          </button>
        </template>
        <button v-else-if="profile.value" type="button" class="btn primary" @click="createMemory(identity)">
          <Plus />为此人添加记忆
        </button>
      </template>
    </DialogFrame>
  </div>
</template>
<style scoped>
.search-bar {
  display: grid;
  grid-template-columns: minmax(0, 1fr) clamp(180px, 20vw, 290px) auto;
  align-items: stretch;
  gap: 10px;
}
.search-bar .btn {
  min-width: 84px;
}
.profiles {
  grid-template-columns: repeat(auto-fill, minmax(min(294px, 100%), 1fr));
}
.profiles > .empty {
  grid-column: 1 / -1;
}
.profile {
  text-align: left;
  gap: 13px;
  font-size: 13px;
  padding: clamp(17px, 1.5vw, 23px);
  transition:
    box-shadow var(--ease),
    border-color var(--ease);
}
.profile:hover {
  box-shadow: 0 5px 20px color-mix(in srgb, var(--primary) 10%, transparent);
  border-color: color-mix(in srgb, var(--primary) 38%, var(--border));
}
.avatar {
  height: 48px;
  width: 48px;
  flex: none;
  font-size: 20px;
  border-radius: 16px;
  font-weight: 670;
}
.person-name {
  display: flex;
  flex-direction: column;
  gap: 3px;
}
.person-name strong {
  font-size: 16px;
}
.aliases {
  font-size: 12px;
  margin: -6px 0 0;
}
.persona {
  gap: 6px;
  margin-top: auto;
}
.strength .progress {
  height: 6px;
}
.profile .lucide {
  color: var(--primary);
}
.entity {
  max-width: 100%;
  text-align: left;
  padding: 8px 11px;
  font-size: 13px;
  color: var(--primary);
  background: var(--tint);
  border-radius: 10px;
  overflow-wrap: anywhere;
}
.entity .lucide {
  width: 14px;
  height: 14px;
}
@media (max-width: 600px) {
  .search-bar {
    grid-template-columns: minmax(0, 1fr) auto;
  }
  .search-bar .search {
    grid-column: 1 / -1;
  }
  .profile {
    padding: 18px;
  }
}
</style>
