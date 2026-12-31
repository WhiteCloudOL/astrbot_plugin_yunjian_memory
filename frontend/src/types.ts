export const types = {
  preference: '偏好',
  fact: '事实',
  episode: '经历',
  important: '重要经历',
  profile: '档案',
  relation: '关系',
  emotion: '情绪',
  plan: '约定与计划',
  core: '核心记忆',
  working: '工作记忆',
  status: '近期状态',
  summary: '会话摘要',
} as const
export const states = {
  active: '活跃',
  fading: '淡化',
  dormant: '休眠',
  deleting: '30 天内删除',
  superseded: '已替代',
  expired: '已失效',
} as const
export const scopes = {
  default: '跟随默认检索范围',
  persona_user: '人格',
  session: '会话',
  user: '用户',
  group: '当前群聊',
  persona: '人格公共',
  bot: '机器人公共',
  custom: '自定义共享',
} as const
export const visibilityLabels = {
  default: '按设置检索',
  private: '私人',
  group: '群聊',
  public: '公共',
  custom: '自定义',
} as const
export const planStates = {
  pending: '待完成',
  completed: '已完成',
  cancelled: '已取消',
  unknown: '未知',
} as const
export const entityKinds = {
  person: '人物',
  event: '事件',
  place: '地点',
  project: '项目',
  topic: '主题',
  relation: '关系',
} as const
export const nodeKinds = { ...entityKinds, group: '群聊', memory: '记忆' } as const
export const speakerLabels: Record<string, string> = {
  assistant: '自身回复',
  reported: '转述',
  dialogue: '对话经过',
  interaction: '互动与经历',
  context: '上下文线索',
}
export const jobErrors: Record<string, string> = {
  ReviewUnavailable: '旧任务未记录具体原因，可用当前提取设置重试',
  ReviewProvider: '提取模型不可用或请求失败，请检查所选服务和连接状态',
  ReviewContext: '完整窗口超出上下文限制。请缩短提取提示词或换用更长上下文的模型后手动重试',
  ReviewTimeout: '提取请求超时，可调整模型超时时间后重试',
  ReviewEmpty: '模型返回了空正文，请检查输出限制或模型配置',
  ReviewJSON: '模型返回的 JSON 不完整或无法解析，请检查输出限制',
  ReviewSchema: '模型返回的字段或消息编号不符合提取格式',
  ReviewEvidence: '候选身份、来源或格式无法确认，未写入记忆',
  ReviewTruncated: '提取输出被截断，请检查插件和服务商的输出上限，或减小窗口',
  ProviderBackoff: '等待模型就绪、限流或配额恢复，未发出请求，不占重试次数',
  PendingExpired: '超期或超量清理',
}

export const taskLabels: Record<string, string> = {
  recall: '检索',
  instant: '即时处理',
  extract: '记忆提取',
  embedding: '向量化',
  rerank: '重排序',
  deep: '深度回忆',
  tool: '工具',
  maintain: '维护',
  maintenance: '维护',
  reindex: '重建索引',
  summarize: '会话总结',
  backup: '备份',
  index: '建立索引',
  vector: '向量索引',
}
export const providerSlots = {
  extract_provider: { label: '记忆提取', type: 'llm', fallback: '跟随会话' },
  embedding_provider: { label: '向量检索', type: 'embedding', fallback: '不使用' },
  rerank_provider: { label: '重排序', type: 'rerank', fallback: '不使用' },
  deep_provider: { label: '深度回忆', type: 'llm', fallback: '复用提取模型' },
} as const
export const modes = {
  keyword: '本地关键词',
  auto: '自动选择',
  dense: '语义优先',
  hybrid: '混合检索',
  deep: '深度回忆',
} as const
export type Mode = keyof typeof modes
export type MemoryKind = keyof typeof types
export type MemoryState = keyof typeof states
export type Scope = keyof typeof scopes
export type Visibility = keyof typeof visibilityLabels
export type NodeKind = keyof typeof nodeKinds

export const identityFields = {
  platform_id: '平台',
  adapter_id: '适配器实例',
  bot_id: '机器人 ID',
  persona_id: '人格 ID',
  user_id: '用户 ID',
  group_id: '群聊 ID',
  conversation_id: '对话 ID',
  source_session_id: '来源会话',
} as const
export type Identity = Record<keyof typeof identityFields, string>
export const emptyIdentity: Identity = {
  platform_id: '',
  adapter_id: '',
  bot_id: '',
  persona_id: '',
  user_id: '',
  group_id: '',
  conversation_id: '',
  source_session_id: '',
}
export interface Memory extends Identity {
  id: number
  text: string
  kind: MemoryKind
  scope: Scope
  visibility: Visibility
  state: MemoryState
  attribute: string
  value: string
  subject: string
  subject_name?: string
  plan_status: keyof typeof planStates | ''
  source: string
  event_at: number
  created_at: number
  updated_at: number
  valid_from: number
  valid_to: number | null
  reinforced_at: number
  stability: number
  reinforcements: number
  importance: number
  confidence: number
  pinned: boolean
  activity: number
  half_life: number | null
  revision: number
  deadline?: number | null
}
export type MemoryLink = Identity &
  Pick<
    Memory,
    | 'id'
    | 'text'
    | 'kind'
    | 'state'
    | 'subject'
    | 'pinned'
    | 'event_at'
    | 'created_at'
    | 'updated_at'
    | 'deadline'
  >
export type MemoryRow = MemoryLink &
  Pick<Memory, 'subject_name' | 'scope' | 'importance'> & {
    revision?: number
  }
export interface Entity {
  name: string
  kind: keyof typeof entityKinds
  relation: string
}
export interface Detail {
  memory: Memory
  participants?: string[]
  speakers?: { user_id: string; label: string; said_at: number }[]
  entities: Entity[]
  versions: MemoryLink[]
  related: MemoryLink[]
  reason: string
}
export interface MemoryFilter extends Partial<Identity> {
  q?: string
  semantic?: boolean
  kind?: MemoryKind
  scope?: Scope
  visibility?: Visibility
  state?: MemoryState
  min_importance?: number
  start?: number
  end?: number
  pinned?: boolean
  ids?: number[]
  page?: number
  size?: number
  sort?: 'updated_at' | 'created_at' | 'event_at' | 'importance'
  order?: 'desc' | 'asc'
}
export interface Page<T> {
  items: T[]
  total: number
}
export interface IndexState {
  state: 'off' | 'ready' | 'building' | 'failed'
  total: number
  indexed: number
  pending: number
  dimension: number
  fingerprint: string
  error: string
  bytes: number
}
export interface Job {
  id: number
  kind: string
  state: 'pending' | 'running' | 'done' | 'failed'
  created_at: number
  updated_at: number
  error: string
  attempts: number
  ready_at?: number
  total?: number | null
  processed?: number | null
  submitted?: number | null
  selected?: number | null
  filtered?: number | null
  invalid?: number | null
  review_counts?: Record<string, number>
  covered?: number
  added?: number | null
  revised?: number | null
  merged?: number | null
  summaries?: number | null
  limited?: number | null
  first_at?: number | null
  last_at?: number | null
  remaining?: number | null
  failed?: number | null
}
export interface Model {
  id: string
  model: string
  type: 'llm' | 'embedding' | 'rerank'
}
export interface Counts {
  active: number
  fading: number
  dormant: number
  deleting: number
}
export interface Overview extends Counts {
  fading_30d: number
  dormant_30d: number
  window_counts: Diagnostics['window_counts']
  default_scope: 'persona_user' | 'session' | 'user'
  commands_enabled: boolean
  max_tokens: number
  retrieval_mode: Mode
  rerank_enabled: boolean
  window_sources: Identity[]
  total: number
  people: number
  today_new: number
  today_hits: number
  avg_tokens: number
  latency_ms: number
  cache_rate: number | null
  db_bytes: number
  index: IndexState
  queue: number
  jobs: Job[]
  models: Model[]
  providers: Record<keyof typeof providerSlots, string>
  recent: MemoryLink[]
  trend: {
    day: string
    new: number
    recalls: number
    hits: number
    tokens: number
    latency_ms?: number | null
  }[]
  warnings: string[]
  identities: Identity[]
  personas: string[]
  persona_labels?: Record<string, string>
}
export interface Person extends Identity {
  profile_version?: string
  name: string
  aliases: string[]
  count: number
  last_at: number
  familiarity: number
  binding: string
}
export interface Profile {
  person: Person
  graph_focus?: string
  memories: MemoryLink[]
  relations: (Entity & { memory_id: number; identity?: Identity })[]
  history: { day: string; count: number }[]
}
export type QQLabels = { user?: string; group?: string }
export interface GraphNode {
  identity?: Identity
  id: string
  label: string
  kind: NodeKind
  memory_id: number | null
  detail: string
}
export interface GraphEdge {
  source: string
  target: string
  label: string
  kind?: 'origin' | 'participant' | 'coevent' | 'appearance' | 'shared'
  count?: number
  memory_ids?: number[]
  via?: string[]
}
export interface Graph {
  nodes: GraphNode[]
  edges: GraphEdge[]
  truncated: boolean
}

export interface Candidate {
  subject?: string
  id: number
  text: string
  score: number
  keywords: string[]
  similarity: number | null
  paths: string[]
  reason: string
  kind: MemoryKind
  event_at: number
}
export interface LabResult {
  intent: string
  group_filter?: boolean
  miss_reason?: string
  query: string
  keywords: string[]
  paths: Record<string, { id: number; text: string; score: number }[]>
  stages: Record<string, number>
  candidates: Candidate[]
  selected: Candidate[]
  text: string
  tokens: number
  estimated: boolean
  budget: number
  cache: Record<string, boolean>
  elapsed_ms: number
  degraded: string[]
}
export interface Curve {
  kind: MemoryKind
  half_life: number | null
  fading_days: number | null
  dormant_days: number | null
  retention_days: number | null
}
export interface Lifecycle {
  curves: Curve[]
  historical: number
  upcoming: MemoryLink[]
  protected: MemoryLink[]
  jobs: Job[]
  forecast: Counts
}
export interface TokenUsage {
  input: number
  output: number
  estimated_input: number
  estimated_output: number
  injected: number
  embedding: number
  rerank: number
  extract: number
  deep: number
}
export interface UsageSource {
  task: string
  input: number
  output: number
  cache_read: number | null
  cache_miss: number | null
  cache_write: number | null
  reported: number
  samples: number
  provider_cache_rate: number | null
}
export interface Usage extends TokenUsage {
  hits: number
  checks: number
  estimate_source: string
  cache_write: number | null
  provider_cache_rate: number | null
  sources: UsageSource[]
  cache_read: number | null
  cache_miss: number | null
  cache_rate: number | null
  p50: number
  p95: number
  p99: number
  queue: number
  db_bytes: number
  index_bytes: number
  failures: number
  degraded: number
  calls: number
  trend: (TokenUsage & { day: string })[]
  tasks: string[]
  models: string[]
}

export type Value = string | number | boolean | string[]
export type Values = Record<string, Value>
export interface Field {
  type: 'int' | 'float' | 'string' | 'text' | 'bool' | 'list'
  description: string
  hint?: string
  options?: string[]
  labels?: string[]
  _special?: string
  _max_chars?: number
  default: Value
  slider?: { min: number; max: number; step: number }
}
export type Preset = 'light' | 'balanced' | 'deep'
export interface Settings {
  sessions: string[]
  plugins: { value: string; label: string; hint: string }[]
  presets: Record<Preset, Values>
  schema: Record<string, Field>
  values: Values
  version: string
  models: Model[]
  groups: { key: string; title: string; keys: string[]; advanced: string[] }[]
  bounds: Record<string, [number, number]>
}
export interface Diagnostics {
  role_life?: Partial<Record<'active' | 'revoked' | 'deleted', number>>
  counter: { source: string; hits: number; checks: number }
  activity: { state: string; at: number }[]
  pending_evidence: number
  window_counts: {
    open: number
    pending: number
    running: number
    failed: number
    active: number
    limit: number
    paused: boolean
    quota_exhausted: boolean
    messages: number
    chars: number
    max_writes: number
    windows: {
      size: number
      speakers?: number
      chars: number
      first_at: number
      last_at: number
      ready_at: number
    }[]
  }
  failure_counts: { category: string; total: number; last_at: number }[]
  index: IndexState
  jobs: Job[]
  backups: { name: string; bytes: number; created_at: number }[]
  db_bytes: number
  queue: number
  fts: boolean
  schema_version: number
  integrity: string
  warnings: string[]
}
export type Maintenance =
  | 'backup'
  | 'restore'
  | 'remove_backup'
  | 'reindex'
  | 'maintain'
  | 'summarize'
  | 'check'
  | 'retry'
  | 'retry_failed'
  | 'ignore_failed'
export type BatchAction = 'pin' | 'unpin' | 'delete' | 'merge' | 'scope' | 'importance'
export type SaveInput = Pick<
  Memory,
  'text' | 'kind' | 'scope' | 'importance' | 'pinned' | 'plan_status'
> & {
  identity: Identity
  entities: Entity[]
  event_at?: number
  id?: number
  revision?: number
  confirm?: boolean
}
export interface LabInput {
  identity: Identity
  text: string
  budget: number
  mode: Mode
  rerank: boolean
  start?: number
  end?: number
  recent?: string[]
  allow_models: boolean
}

export type Imported = Pick<
  Memory,
  | keyof Identity
  | 'subject'
  | 'subject_name'
  | 'text'
  | 'kind'
  | 'scope'
  | 'importance'
  | 'pinned'
  | 'event_at'
  | 'plan_status'
  | 'state'
>
type Count = { count: number }
export type PurgeKey =
  'platform_id' | 'adapter_id' | 'bot_id' | 'persona_id' | 'user_id' | 'source_session_id'
export interface PersonaEntry {
  slot: string
  name: string
  active: boolean
  version: string
  memories: number
  evidence: number
  pending: number
  profiles: number
  linked: number
  role_facts?: number
  role_targets?: string[]
}
export type PurgeOption = { value: string; identity?: Identity }
export type PurgePreview = Count & { evidence_count: number; profile_count: number; snapshot: string }
type List<T = Memory> = Page<T> & { page: number; size: number }
type Read = Record<string, never>
export type RoleFact = {
  receipt: string
  persona_id: string
  persona_name: string
  caller: string
  source_world: string
  source_id: string
  revision: number
  scope: 'persona' | 'bot'
  platform_id: string | null
  adapter_id: string | null
  bot_id: string | null
  kind: 'event' | 'work' | 'diary'
  visibility: 'character' | 'public'
  occurred_at: number
  start_at: number | null
  end_at: number | null
  timezone: string
  title: string
  summary: string
  location: string
  state: 'active'
  updated_at: number
  subject: 'assistant'
  owner_kind: 'role'
  source_kind: 'partner_role_life'
}
export type Routes = {
  role_facts: [
    { persona_id?: string; caller?: string; kind?: string; q?: string; after?: string; limit?: number },
    { items: RoleFact[]; next_cursor: string | null; sources?: string[] },
  ]
  role_fact_action: [
    {
      receipt: string
      revision: number
      updated_at: number
      action: 'delete' | 'restrict'
      confirm: true
    },
    { message: string },
  ]
  overview: [Read, Overview]
  personas: [Read, { items: PersonaEntry[] }]
  rebind_persona: [
    {
      source: string
      target: string
      source_version: string
      target_version: string
      keep_separate: boolean
      confirm: true
    },
    { message: string },
  ]
  qq_display: [{ targets: Identity[] }, { items: QQLabels[] }]
  memories: [MemoryFilter, List<MemoryRow> & { degraded: string[] }]
  detail: [{ id: number }, Detail]
  save: [Omit<SaveInput, 'entities'> & { entities?: Entity[] }, { memory: Memory }]
  batch: [
    {
      ids: number[]
      revisions?: number[]
      action: BatchAction
      confirm?: boolean
      scope?: Scope
      importance?: number
      text?: string
    },
    Count,
  ]
  purge_options: [
    { field: PurgeKey; filters: Partial<Record<PurgeKey, string>>; q: string; after: string },
    { items: PurgeOption[]; more: boolean },
  ]
  purge: [Partial<Identity & PurgePreview> & { confirm?: boolean }, PurgePreview]
  export: [MemoryFilter, List]
  import: [{ items: Imported[]; confirm: true }, Count]
  people: [{ q?: string; page?: number; size?: number; persona_id?: string }, Page<Person>]
  person: [{ identity: Identity }, Profile]
  profile: [
    {
      identity: Identity
      name: string
      aliases: string[]
      binding: string
      profile_version?: string
      confirm: true
    },
    { person: Person },
  ]
  graph: [
    {
      q?: string
      kind?: NodeKind
      focus?: string
      limit?: number
      persona_id?: string
      user_id?: string
      group_id?: string
    },
    Graph,
  ]
  lab: [LabInput, LabResult]
  lifecycle: [{ days?: number }, Lifecycle]
  usage: [{ start?: number; end?: number; persona_id?: string; model?: string; task?: string }, Usage]
  settings: [Read, Settings]
  preview_prompt: [
    { field: string; values: Values },
    { text: string; estimated_tokens: number; counter: string },
  ]
  configure: [{ values: Values; version: string; confirm: true }, Settings]
  maintenance: [{ action: Maintenance; name?: string; id?: number; confirm?: boolean }, { message: string }]
  diagnostics: [Read, Diagnostics]
}
