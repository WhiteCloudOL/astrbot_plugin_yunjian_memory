# 云笺记忆接口

| 调用方 | 从这里开始 |
| --- | --- |
| 同一 AstrBot 进程中的插件 | [能力探测](#能力探测) · [查询与续页](#查询与续页) · [引用复核](#批量复核与失效通知) |
| 云栖等陪伴插件 | [补充召回](#同一轮对话的补充召回) · [角色生活事实](#角色生活事实) · [私聊跟进](#单次私聊跟进) |
| 控制台 | [管理页接口](#管理页接口) · [记忆写入](#保存记忆) · [图谱与实验](#人物图谱与实验) · [设置与维护](#设置与维护) |

## 插件间查询

**设置 → 记忆范围与联动** 默认允许同进程已启用插件。联动名单为空时全部允许，填写后仅允许所列注册名。每次传 `caller=self`，由宿主核对实际实例、启用状态和当前会话。不要直接暴露给模型、HTTP 客户端或用户脚本。

### 能力探测

示例按调用方插件的实例方法编写。带顶层 `await` 的片段放入异步事件处理函数。调用方应在实例重载、引用失效或查询不可用时停止本次操作。

```python
def memory_api(self):
    entry = self.context.get_registered_star("astrbot_plugin_yunjian_memory")
    api = entry.star_cls if entry and entry.activated else None
    if not api or not hasattr(api, "capabilities"):
        return None
    try:
        caps = api.capabilities(caller=self)
    except PermissionError:
        return None
    return api if caps["contract_version"] == 1 else None
```

- `capabilities` 同步返回，其他接口用 `await`。重载后重新取得实例，核对契约版本、功能版本、`enabled` 和方法可调用性。
- `offline_recheck=true` 允许在没有新消息时复核已授权跟进。宿主和云笺都要在线，仍检查本地库、会话与人格。
- 查询、复核和角色事实写入不会调用模型、自动发送或强化聊天记录。无权限抛 `PermissionError`，参数无效抛 `ValueError`。

### 同一轮对话的补充召回

| 事件标记 | 调用约定 |
| --- | --- |
| `yunjian.skip_fallback.v1=True` | 指定群友、指代或来源群不明、拒绝查询、仅写入、更正、深度校验已有结论时，跳过本轮自动补查。校验明确不选任何记忆也应遵守。没有标记时先检查本轮已注入内容 |
| `yunjian.delivery.v1=True` | 云笺允许采集本轮文字回复 |
| `yunqi.delivery.v1=(id(event.get_result()), text)` | 宿主发送首段后，云栖传完整提交的文字。部分提交、失败、工具前言均传空串 |

标记仅在当前事件有效。云笺在 `after_message_sent`（优先级 10）读取并清除回执，另核对智能体最终答复。流式预览、独立推送和无法确认完整提交的多段消息跳过。

### 契约 1 增量能力

从 v1.8.0 起支持以下扩展，保留契约 1 现有参数及返回字段。最低宿主 4.30.0，回归环境 4.30.5。SQLite 格式 9 自动迁移至 10。

<details>
<summary>展开 capabilities 返回示例（默认人格范围，调用方已获准）</summary>

```json
{
  "contract_version": 1,
  "features": {
    "role_life_memory": {
      "version": 1,
      "enabled": true,
      "methods": ["write_role_life_fact", "revoke_role_life_fact"],
      "owner": "role",
      "kinds": ["event", "work", "diary"],
      "visibility": ["character", "public"],
      "idempotent": true,
      "max_summary": 2000,
      "time_unit": "unix_seconds"
    },
    "same_user_cross_session": {
      "version": 1,
      "enabled": true,
      "parameter": "same_user_sessions",
      "default": true
    }
  },
  "methods": ["query_memories", "resolve_refs", "bind_followup", "resolve_followup", "cancel_followup", "poll_invalidations", "write_role_life_fact", "revoke_role_life_fact"],
  "source": ["user_id", "group_id", "source_session_id", "conversation_id"],
  "filters": ["query", "kinds", "subjects", "plan_status", "event_at", "ids", "include_dormant", "include_participation", "include_timing"],
  "kinds": ["working", "status", "emotion", "episode", "preference", "relation", "important", "core", "fact", "profile", "plan", "summary"],
  "subjects": ["self", "context", "interaction", "image", "reported", "assistant", "dialogue"],
  "plan_status": ["", "pending", "completed", "cancelled", "unknown"],
  "purposes": ["recall", "followup"],
  "offline_recheck": true,
  "limits": {"page": 20, "refs": 20, "reference_seconds": 3600, "followup_seconds": 604800, "confirmation_seconds": 300},
  "time_unit": "unix_seconds",
  "lifetime": "activation",
  "followup": {"audience": "private", "phases": ["generate", "send"], "max_sends": 1, "max_refs": 1}
}
```

</details>

### 角色生活事实

写入和撤回受 `privacy.plugin_api_enabled` 与 `privacy.trusted_plugins` 控制。只同步角色自己已完成、可披露的活动、作品和日记事实。不要提交面向指定用户的材料、原始聊天、凭据、提示词或二进制。

```python
async def write_role_life_fact(
    *, caller: Any, role: Mapping[str, Any], fact: Mapping[str, Any]
) -> dict[str, Any]: ...

async def revoke_role_life_fact(
    *, caller: Any, role: Mapping[str, Any], source_id: str, revision: int
) -> dict[str, Any]: ...
```

<details>
<summary>Python 示例 · 计算稳定来源、写入与撤回</summary>

```python
import hashlib
import json

def digest(*parts):
    raw = json.dumps(parts, ensure_ascii=False, separators=(",", ":"),
                     sort_keys=True, allow_nan=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()

# record is the unique current host persona record
if getattr(record, "stable_id", None):
    persona_key = "stable:" + digest(str(record.stable_id))
else:
    persona_key = "row:" + digest(str(record.id), record.created_at.isoformat())

role = {
    "persona_name": record.persona_id,
    "persona_key": persona_key,
    "source_world": world_id,
    "scope": "persona",
}
fact = {
    "source_id": digest(world_id, "work", local_record_id),
    "revision": 1,
    "kind": "work",
    "visibility": "character",
    "occurred_at": completed_at,
    "start_at": started_at,
    "end_at": completed_at,
    "timezone": "Asia/Shanghai",
    "title": "完成玻璃杯的打磨",
    "summary": "我整理了边缘并把成品放进展示柜",
    "location": "工作室",
}
receipt = await api.write_role_life_fact(caller=self, role=role, fact=fact)
# The source record must advance its own revision before a withdrawal.
withdrawal = await api.revoke_role_life_fact(
    caller=self, role=role, source_id=fact["source_id"], revision=2
)
```

</details>

#### 字段

| 输入 | 规则 |
| --- | --- |
| `role.persona_name`、`source_world`、账号标识 | 各 1–256 个可打印字符。拒绝未知字段 |
| `persona_key` | 稳定 ID 或唯一行号与创建时间的摘要。仅真实宿主保留 default 且缺少可靠行标识时用 `reserved:default`。云笺核对名称、唯一 key 和稳定 slot |
| `scope=persona` | 省略 `platform_id`、`adapter_id`、`bot_id`，同人格下按授权跨账号使用 |
| `scope=bot` | 必填上述三个标识。`bot_id` 用 `event.get_self_id()` 等原始账号，不拼配置后缀。无法独立核实登录时拒绝，含 aiocqhttp 多账号、无连接和无法核实的 WebChat |
| `fact.source_id`、`revision` | 64 位小写十六进制，版本为 1–9007199254740991 的整数 |
| `kind`、`visibility` | `event`、`work`、`diary`。可见性 `character` 限同人格获准私聊，`public` 也允许获准群聊 |
| 时间 | 已发生的 Unix 整数秒，`start_at ≤ occurred_at ≤ end_at ≤ now`。起止可省略或为 null，缺失端点不参与比较。`event` 必须有 `end_at`。`timezone` 为 IANA 时区 |
| `title`、`summary`、`location` | 分别为 1–120、1–2,000、0–120 字符 |

#### 写入结果

唯一键由调用插件注册名、人格 slot、`source_world`、`source_id` 组成。重新绑定到不同宿主不能转移历史来源。

| status | 结果 |
| --- | --- |
| `ok` | 核对 `disposition`、不透明 `receipt` 和 `revision`。结果为 `created`、`duplicate`、`updated` 或 `revoked`。同版本同规范内容返回原凭据，高版本原子更新 |
| `stale` | `reason=stale_revision`，版本过低 |
| `conflict` | `reason=revision_conflict`，同版本异内容或账号范围不一致 |
| `unavailable` | `reason` 为 `role_changed`、`authorization_changed`、`role_or_capacity_changed`、`withdrawn` 或 `unknown_source` |

- 改名或删除角色后，已知来源仍能用原 `persona_key`、`scope`、`source_world` 和 `source_id` 撤回。撤回或管理员删除会清空正文和词索引，保留版本及来源标识。该来源永久停止写入。恢复备份保留当前版本和撤回记录。
- 后续同步保留私聊限制。重载后先重新探测，持久凭据可核对重试结果。[控制台管理](#角色事实管理)
- 角色事实按记录本地时区和指定范围查询。仅问日记时引用日记。具体习惯从最近 14 个当地自然日每天最多取一条相关活动，预算不足跳过整条。提议、采纳、习惯和心情各需依据。
- 角色事实有独立词索引，遵守账号、暂停、会话、隔离和联动限制。不会进入人物画像、聊天证据、图谱、用户来源查询或待办跟进。

### 默认同用户跨会话

```python
async def recall_for_sender(self, event):
    api = self.memory_api()
    if api is None:
        return []
    page = await api.query_memories(
        event, caller=self, source={"user_id": str(event.get_sender_id())},
        filters={"query": "关键词"}, purpose="recall",
        same_user_sessions=True, limit=8,
    )
    if page["status"] != "ok" or not page["items"]:
        return []
    fresh = await api.resolve_refs(
        event, caller=self, refs=[item["ref"] for item in page["items"]],
        purpose="recall",
    )
    return fresh["items"]
```

`query_memories(..., same_user_sessions: bool | None = None)` 控制本人来源的 `recall` 查询。

| 值 | 范围 |
| --- | --- |
| `None` | 跟随默认范围。「人格」「用户」可查本人跨会话记忆，「会话」仅查当前来源。能力探测中的跨会话标记随之变化 |
| `False` | 限当前来源会话 |
| `True` | 从真实事件推导本人 ID，显式 `user_id` 必须一致，其他来源条件取交集 |

同一账号要求平台、适配器、Bot、配置和人格一致。跨账号私聊限管理员已绑定的同人身份。获准在当前群披露的本人记录，查询和复核项带 `"disclosure":{"group_id":"当前真实群号","allowed":true}`。私人内容不会因此直接进入群聊。

### 查询与续页

```python
async def pending_page(self, event, cursor=None):
    api = self.memory_api()
    if api is None:
        return None
    source = {
        "user_id": str(event.get_sender_id()),
        "source_session_id": str(event.unified_msg_origin),
    }
    filters = {
        "plan_status": "pending",
        "include_participation": True,
        "include_timing": True,
    }
    return await api.query_memories(
        event, caller=self, source=source, filters=filters,
        limit=5, purpose="followup", cursor=cursor,
    )

page = await self.pending_page(event)
if page and page["status"] == "ok" and page["next_cursor"]:
    following = await self.pending_page(event, cursor=page["next_cursor"])
```

- `source` 必填，至少指定一个精确标识。`user_id` 匹配来源账号，`group_id` 匹配来源群，`source_session_id` 匹配完整 UMO，`conversation_id` 匹配对话窗口。多项取交集，昵称、被转述的人和通配符都不能代替来源标识
- 既有精确共享来源查询可按指定来源检索。人格、平台、适配器、Bot 配置、默认检索范围、单条授权、暂停、允许与拒绝名单、强制隔离、私聊披露仍生效。`purpose` 取 `recall`（默认）或 `followup`，引用不能跨用途使用
- 授权、有效期、休眠判断和筛选先于分页。按事件时间和记录 ID 降序，每页 1–20 条，默认 5 条。游标绑定调用方、请求身份、目标、用途和过滤条件，有效期 15 分钟。后续新增的记录不会插进当前序列
- 没有可见结果时 `items` 为空，版本持续变化无法稳定读取时 `status` 为 `unavailable`

| `filters` 字段 | 含义 |
| --- | --- |
| `query` | 摘要正文包含指定字面文本，最多 256 字 |
| `kinds`、`subjects` | 记忆类型和内容主体类型的非空列表，可用值见能力探测 |
| `plan_status` | 字符串或列表，支持 `pending`、`completed`、`cancelled`、`unknown` 和未设状态的空字符串 |
| `event_at` | `{"start": 1800000000, "end": 1800086400}`，起点包含，终点不包含，允许单边范围。时间统一使用 Unix 秒 |
| `ids` | 1–100 个正整数记录 ID，仍需提供精确来源 |
| `include_dormant` | 默认关闭，开启时可包含授权范围内的休眠记录。到期、失效和被替换的版本始终排除 |
| `include_participation` | 返回请求者自己的 `participation`，含 `is_owner`、`is_participant` 和可核实的发言时间 `said_at` |
| `include_timing` | 返回 `time_precision` 和 `target_time`。可确认的计划给出 `{at, precision, timezone}`。`day` 只代表那一天，`minute` 表示具体时刻。缺少可靠时间时为 `unknown` 和 `null`，不要拿事件索引时间当提醒时间 |

每条包含 `id`、`revision`、`ref`、`text`、`kind`、`subject`、`subject_name`、`plan_status`、四个来源标识、`scope`、`event_at`、`valid_from` 和 `valid_to`。返回值仅包含已授权摘要和元数据

查询待办时请用 `plan_status="pending"`。个人计划也可能出现在事件摘要中，限定 `kinds=["plan"]` 会遗漏这些记录。只说“下周末”时，按周末检索会覆盖周六和周日，`target_time` 为 `null`。即使提到“下周末下午三点”，仍需确认具体哪一天

### 批量复核与失效通知

```python
api = self.memory_api()
if api and page and page["status"] == "ok" and page["items"]:
    refs = [item["ref"] for item in page["items"]]
    fresh = await api.resolve_refs(event, caller=self, refs=refs, purpose="followup")
    usable = fresh["items"]
    changes = await api.poll_invalidations(None, caller=self, binding=page["binding"])
    cursor = changes["next_cursor"]
```

| 操作 | 约束 |
| --- | --- |
| `resolve_refs` | 每次 1–20 条，保留 `ref={id, revision, binding}`。只给 ID 和版本时，同一插件须已为同一请求者和用途取得该引用。缺项即不可用，不能自动改用新版本 |
| `poll_invalidations` | 每个非空页一个 `binding`。首次传 `None`，之后用该绑定自己的 `next_cursor`。仅返回失效引用，不含正文和原因。`reset=true` 时清空该绑定的派生数据 |
| 有效期 | 普通引用和轮询绑定保留 1 小时，每插件最多 256 页，超限淘汰最早页。轮询后发送前仍需复核 |

引用和游标保留实际查询模式与精确来源。设置变更、解绑、修订或删除会使受影响的引用失效。权限恢复后也需重新申请。

### 单次私聊跟进

只接受本人在当前真实私聊里可见的一条记录，查询时使用 `purpose="followup"`。群聊、跨会话、其他账号、转述、图片和已完成或取消的计划不适用。

OneBot 申请或确认消息被撤回后，原跟进凭据失效。生成及发送前还会核对插件实例、原适配器和登录账号。反向连接必须能确认唯一登录的原账号，换号、离线或同时登录多个账号时停止这次跟进。不要在另一个账号上重试。

```python
async def request_followup(self, event, ref, starts_at, ends_at):
    api = self.memory_api()
    if api is None:
        return None
    request = {
        "refs": [ref], "purpose": "followup", "audience": "private",
        "due_window": {"start": starts_at, "end": ends_at},
    }
    result = await api.bind_followup(event, caller=self, **request)
    if result["status"] == "consent_required":
        return request, result["prompt"], result["expires_at"]
    return None

async def confirm_followup(self, confirmation_event, request):
    api = self.memory_api()
    if api is None:
        return None
    result = await api.bind_followup(confirmation_event, caller=self, **request)
    if result["status"] == "ok":
        return result["handle"], result["expires_at"]
    return None

async def prepare_followup(self, handle, job_id, prepare, still_active):
    api = self.memory_api()
    if api is None:
        return None
    before = await api.resolve_followup(
        handle, caller=self, phase="generate", job_id=job_id,
    )
    if before["status"] != "ok":
        return None
    message = await prepare(before["item"])
    if not message or not still_active(job_id):
        return None
    permit = await api.resolve_followup(
        handle, caller=self, phase="send", job_id=job_id,
    )
    if permit["status"] != "ok" or not permit["send"]:
        return None
    return permit["audience"], message
```

示例中的 `ref` 必须来自已复核的当前记录。`prepare` 是调用方的异步文案生成函数，`still_active` 是本地任务状态检查。`prepare_followup` 取得一次发送许可后返回目标 UMO 和文案，调用方应立即按原目标发送一次。

1. **申请**。`due_window` 必须在未来 7 天内结束。收到 `consent_required` 时在原私聊完整展示 `prompt`，保留插件名、事项、字段、时段和一次性确认语。
2. **确认**。用户须在 5 分钟内单独发送确认语，用新的真实 `confirmation_event` 再调一次。转发、引用、旧事件或布尔标记无效。保存 `handle` 和 `expires_at`，每个凭据只绑定一个 `job_id`。
3. **生成与发送**。`generate` 仅返回摘要、计划状态和事件时间。`send` 复核同意、身份、来源、权限、版本和任务。首次许可返回 `send=true` 和原私聊 UMO，同任务重试返回 `send=false`。调用方负责防重和实际送达。
4. **取消**。调用 `await api.cancel_followup(handle, caller=self)` 并取消本方排程。暂停、改约、撤权、删除、身份不符或 `unavailable` 时停止。场次不明确时须先询问，再重新取得同意。

每调用方上限为 128 项待确认请求和 128 个限时任务。引用、游标、跟进凭据只在本次运行有效。重载、重启、恢复备份或更改联动开关与名单后，重新取得引用和同意。不要把确认语和任务凭据写入日志或提示词。

## 管理页接口

管理员通过宿主 Bridge 调用 `apiPost(endpoint, payload)`。成功直接返回对象，失败使用 AstrBot `error_response`。每次请求重新核验面板管理员。危险操作需先显示范围并确认，再提交 `confirm:true`。

以下为请求、响应字段简写。时间用 Unix 秒，比例 0–1，记录 ID 是 1–9,007,199,254,740,991 的整数，身份标识是字符串，无群聊时用空串。[前端类型定义](https://github.com/WhiteCloudOL/astrbot_plugin_yunjian_memory/blob/main/frontend/src/types.ts)

### 控制台精简响应

`overview`、`memories`、`detail`、`people`、`person`、`graph`、`lifecycle`、`usage`、`settings`、`diagnostics` 支持可选的 `snapshot`。不传时返回下文的完整对象。首次传空串可请求精简视图，之后同一端点、同一组条件传回响应中的 64 位十六进制标签。

- 每次请求都重新核验管理员权限。收到 `unchanged: true` 后，仅可复用同一标签的数据，并以本次返回的实时字段覆盖它。概览始终下发计数、时间窗、趋势和最近 5 个任务，详情始终下发完整的 `memory`。
- 详情的历史与关联、人物时间线、生命周期及概览中的记忆链接只传显示字段，正文预览至多 160 字符。记忆管理保留批量操作所需的身份和完整正文。导出、修改、清理确认及模型实验不使用此机制。
- 图谱使用 `links` 替代 `edges`。每条连线是 `[起点序号, 终点序号, 标签, 类型或 null, 数量?, 记忆 ID 数组?, 共同参与者序号数组?]`。序号从 0 开始，仅在当前响应的 `nodes` 内有效。打开详情使用记忆 ID，展开节点使用节点的 `id`。

## 公共对象

| 类型 | 字段与约定 |
| --- | --- |
| `Identity` | 必填 `platform_id`、`adapter_id`、`bot_id`、`persona_id`、`user_id`。另有 `group_id`、`conversation_id`、`source_session_id`。每项最多 256 字 |
| `Memory` | Identity 和 id、text、kind、scope、visibility、state、attribute、value、subject、subject_name、plan_status、source、event_at、created_at、updated_at、valid_from、valid_to（可 null）、reinforced_at、stability、reinforcements、importance、confidence、pinned（boolean）、activity、half_life（天，固定为 null）、revision |
| `kind` | working、status、emotion、episode、preference、relation、important、core、fact、profile、plan、summary |
| `state` | active、fading、dormant、superseded、expired。筛选值 `deleting` 返回未来 30 天到期的记录，条目保留实际状态 |
| `scope` | default、persona_user、session、user、group、persona、bot、custom |
| `visibility` | default、private、group、public、custom。由来源和范围派生 |
| `plan_status` | 空串、pending、completed、cancelled、unknown |
| `Model` | id、model、type，类型为 llm、embedding 或 rerank |
| `Index` | state、total、indexed、pending、dimension、fingerprint、error、bytes。状态为 off、ready、building、failed |

- `user_id` 是来源账号，`subject_name` 是正文中可核实的当事人称呼，最长 24 个字符，未知时为空串。`reported` 表示发言者转述他人的情况。导入和合并保留归属，称呼不能授予权限
- `subject` 区分 self、assistant、dialogue、reported、interaction 等。`default` 表示普通记忆，按当前检索范围读取。`persona_user`、`session`、`user` 分别代表人格、会话、用户。会话使用 `source_session_id`，对话 ID 仅作来源信息

### Filters

- 全文与身份。`q`（最多 500 字）、`semantic`（默认 false，开启可能请求模型）及 Identity 各字段，空值省略。
- 记录。`kind`、`scope`、`visibility`、`state`、`min_importance`、`pinned`、`ids`（最多 100 个正整数）。
- 分页。`page` 从 1 开始，最多 1,000,000。`size` 默认为 24，可设 1–100，`sort` 选 updated_at、created_at、event_at、importance，`order` 选 desc、asc。
- `start` 和 `end` 是 Unix 秒，取值 0–32503680000，同时提供时须满足 `start < end`。检索按 `[start, end)` 筛选事件时间。页面选取的是浏览器本地的自然日，包含结束当天，提交时用下一天的起点作为 `end`，并裁到有效时间范围。

### Job

| 内容 | 字段 |
| --- | --- |
| 基本信息 | id、kind、state、created_at、updated_at、error、attempts |
| 状态 | pending、running、done、failed |
| 进度 | total、processed、submitted、selected、filtered、covered、invalid、limited、remaining、failed |
| 写入 | added、revised、merged、summaries |
| 时间 | first_at、last_at |

任务报告按需返回，无报告或尚未产生的值可为 null。选中来源数和写入数分别统计。汇总调度结束后还应检查剩余数量与失败数。

- `review_counts` 含被跳过候选的原因和数量，每个候选最多计一次。原因包括 `source` 来源、`identity` 人物、`number` 数字或标识、`time` 时间、`state` 状态、`topic` 主题、`overlap` 引用冲突、`format` 格式、`content` 事实依据。
- `covered` 单独统计因来源重叠而省略的候选。`invalid` 中未分类的历史数值不能解释为丢失的记忆条数。
- 任务列表按 `updated_at` 和 `id` 降序，含最近更新的 24 项、运行中最多 16 项和最近一次总结。诊断另列最多 128 个失败任务。手动重试沿用原编号并重置本轮尝试次数，历史失败累计数保留。

## 概览与记忆

### 运行概览

**`overview`** `{}`

```text
{total, active, fading, dormant, deleting, fading_30d, dormant_30d, people, today_new, today_hits, avg_tokens, max_tokens, retrieval_mode, rerank_enabled,
  default_scope, commands_enabled, window_sources:Identity[],
  latency_ms, cache_rate,
  db_bytes, index:Index, queue,
  jobs:Job[],
  models:Model[],
  providers:{extract_provider, embedding_provider, rerank_provider, deep_provider},
  recent:Memory[],
  trend:[{day:"YYYY-MM-DD", new, recalls, hits, tokens}],
  warnings:string[],
  identities:Identity[], personas:string[]}
```

- 提供最近 100 条以内的 `identities`，可手填其他身份。`max_tokens` 是注入和工具的总上限。趋势有召回时附 `latency_ms`。
- 另含 `default_scope`、`window_counts`、`window_sources: Identity[]`。后者与抽样窗口按相同顺序排列，仅提供给已认证的管理概览
- `personas` 列出记忆标识，`persona_labels` 将标识映射为显示名。筛选、写入、清理、导入导出及自定义授权均使用稳定的 `persona_id`。显示名可变化、可重复

### 人格与记录

| 接口 | 请求 | 响应 |
| --- | --- | --- |
| `personas` | `{}` | `{items:[{slot,name,active,version,memories,evidence,pending,profiles,linked,role_facts,role_targets}]}` |
| `rebind_persona` | `{source,target,source_version,target_version,keep_separate?,confirm:true}` | `{message}` |
| `memories` | [Filters](#filters) | `{items:Memory[],total,page,size,degraded:string[]}` |

- **人格列表**。`slot` 是稳定标识，`name` 是最近的宿主名称。只有 `active=true` 可作目标。用 `version` 核对预览。
- **生活事实**。`role_facts` 统计有效的角色生活事实。`role_targets` 列出当前可接续其中同一宿主来源的目标 `slot`。仅有生活事实的来源只能选列表内的其他人格。不同宿主之间绑定普通记忆时，生活事实仍归原宿主。
- **绑定**。`source` 与 `target` 使用不同的 `slot`。若目标已有数据，包括只有角色生活事实的情况，传 `keep_separate=true`，目标旧数据保留为「未绑定」。权限、记忆和来源仍按原标识保存。预览失效需重新查询，确认仅生效一次。
- **语义搜索**。先限定授权和筛选条件，再取最多 32 个向量近邻，合并相同条件下的本地精确命中，去重后分页。

**`detail`** `{id}`

```text
{memory:Memory, participants:string[], speakers:[{user_id, label, said_at}], entities:[{name, kind, relation}], versions:Memory[], related:Memory[], reason:string}
```

`memory` 含来源会话、首位用户和群聊。`participants` 为关联成员 ID，`speakers` 仅含核验过的署名、账号和该成员最后一次入选发言的时间。无法定位具体发言时可能只有成员信息。

### 保存记忆

**`save`** 接受 `{identity:Identity, text, kind?, scope?, importance?, pinned?, event_at?, plan_status?, entities?, confirm?}`，返回 `{memory:Memory}`。

- 正文 1–2,000 字。修订另传 `id`、当前 `revision` 和原身份。冲突时先刷新详情。
- 省略 `scope` 时新建跟随默认范围，编辑沿用原范围。强制隔离来源只允许 `session`。变更旧范围或选择 `default`、`session` 之外的范围需 `confirm:true`。
- `event_at` 用 Unix 秒。`0` 是有效时间。省略或传 `null` 会使用保存时间，编辑时要保留原时刻请原样传回。`kind`、`importance`、`pinned` 省略时分别取 `fact`、`0.6`、`false`，修订也一样。
- `plan_status` 在 `kind=plan` 时默认为 `unknown`。记录为 `interaction` 且类型为 `episode` 或 `summary` 时可保留计划状态，其他类型会清空。
- 自身回复、他人转述和对话经过不能改为个人档案、偏好、关系或计划。若修订后正文不再含原当事人称呼，`subject_name` 会清空。

| entities | 新建 | 修订 |
| --- | --- | --- |
| 省略 | 采用本地识别结果，可能为空 | 完整保留原关联，含合并后超过 24 项的记录 |
| `[]` | 跳过自动识别 | 清空新版本的实体关联 |
| 1–24 项 | 按提交列表写入 | 整体替换 |
| `null` 或超过 24 项 | 拒绝 | 拒绝 |

单项格式为 `{name, kind, relation?}`。名称非空，名称与关系各限 120 字。类型取 person、event、place、project、topic 或 relation。历史版本和已核验的发言者依据单独保存。

### 批处理与迁移

| 接口 | 请求 | 响应 |
| --- | --- | --- |
| `batch` | `{ids:number[],revisions?:number[],action,confirm?,scope?,importance?,text?}` | `{count}` |
| `export` | [Filters](#filters) | `{items:Memory[],total,page,size}` |
| `import` | `{items:Memory[],confirm:true}` | `{count}` |

**批处理** 每次传 1–100 个 ID，重复项按首次出现顺序去重。控制台会按 `ids` 的原始顺序附上每条记录的 `revision`，包括重复 ID。提供 `revisions` 时，长度或任何版本不一致就会拒绝整批操作。

| action | 参数与条件 |
| --- | --- |
| `pin`、`unpin` | 固定、解除固定 |
| `importance` | 传入 0–1 的 `importance` |
| `scope` | 传入 `scope` 和 `confirm:true` |
| `delete` | 传入 `confirm:true`，彻底删除不可撤回 |
| `merge` | 至少两条当前记录，传合并正文 `text` 和 `confirm:true`，首个 ID 为目标 |

合并需匹配来源身份、来源会话、说话方、参与者集合和受众。转述还要匹配当事人称呼。保留目标的类型、事件时间和计划状态，重要性取最高值，有任一固定即固定。合并所有实体时可能超过 24 项，后续只改正文请省略 `entities`。

修订后的 `source` 保留原始归属。已核实的事件摘要为 `admin_summary`，仅能关联整窗的记录为 `admin_window`。两者保留来源撤回关系，不继承原文引用位置，也不扩大访问范围。

**导出与导入**。前端按页下载并生成本地 JSON 或 JSONL。导入每次 1–100 条，请求不超过 1 MiB。只接收明确归属的当前记录，状态限 active、fading、dormant。按新记录写入，不还原原 ID、版本、证据和授权表。

### 清理范围

- `purge_options` 接受 `{field,filters?,q?,after?}`。字段限定为 platform_id、adapter_id、bot_id、persona_id、user_id、source_session_id。其他字段按精确 ID 联动，返回 `{items:[{value,identity?}],more}`，每页最多 60 条。前端可搜索已加载的名称，后端仅查 ID
- `qq_display` 接受 `{targets:Identity[]}`，每次 1–4 个，按输入顺序返回 `{items:[{user?,group?}]}`。仅核对库内已有 aiocqhttp 身份，不接受头像 URL 或自定义适配器动作

- `purge` 用 Identity 可选字段筛选。至少指定用户、人格或来源会话中的一项。
- 首次省略 `confirm`，返回 `{count,evidence_count,profile_count,snapshot}`。计入历史版本、派生摘要、暂存来源消息和无剩余记忆的档案。
- 带回这四项及原筛选条件，增加 `confirm:true` 执行。返回同形。范围变化后需再次预览。

### 角色事实管理

| 接口 | 请求 | 响应 |
| --- | --- | --- |
| `role_facts` | `{persona_id?,caller?,kind?,q?,after?,limit?}` | `{items,next_cursor,sources}` |
| `role_fact_action` | `{receipt,revision,updated_at,action,confirm:true}` | `{message}` |

- **查询**。只列活跃记录，按发生时间和回执倒序。`kind` 选 event、work、diary，`q` 匹配标题、摘要或地点。`sources` 列出来源插件。
- **续页**。`limit` 默认 20，可设 1–100。保持筛选条件，把 `next_cursor` 作为 `after` 传回，值为 `null` 时结束。
- **变更**。从当前行原样取 `receipt`、`revision`、`updated_at`，冲突时刷新后重试。`action` 可选 `restrict` 限私聊、`delete` 删除。
- **后续同步**。再次同步保留私聊限制。删除会清空正文，保留阻止同一来源重新写入所需的标识。[角色生活事实](#角色生活事实)

## 人物、图谱与实验

### 人物

| 接口 | 请求 | 响应 |
| --- | --- | --- |
| `people` | `{q?,page?,size?,persona_id?}` | `{items:Person[],total}` |
| `person` | `{identity:Identity}` | `{person:Person,graph_focus:string,memories:Memory[],relations:Relation[],history:[{day,count}]}` |
| `profile` | `{identity:Identity,profile_version?,name?,aliases?:string[],binding?,confirm:true}` | `{person:Person}` |

- `Person` 含 Identity 和 `{name,aliases:string[],count,last_at,familiarity,binding:string,profile_version:string}`。编辑时随请求传回打开表单时的 `profile_version`。若资料或账号绑定已被其他窗口更新，保存会失败，请刷新后重新核对。
- `Relation` 为 `{name,kind,relation,memory_id,identity?:Identity}`。共同事件按账号及人格计入，事件保留首位来源用户，参与者身份随关系返回。`graph_focus` 可直接用作图谱的 `focus`。
- `name`、`binding` 和每个别名最多 80 字，别名最多 20 个。`binding` 是管理员指定的跨平台同人标识，默认空，变更会影响访问权限。

### 图谱

**`graph`** `{q?,kind?,focus?:string,limit?:number,persona_id?,user_id?,group_id?}`

```text
{nodes:[{id:string, label, kind, memory_id:number|null, detail:string, identity?:Identity}],
  edges:[{source:string, target:string, label:string, kind?:string, count?:number, memory_ids?:number[], via?:string[]}], truncated:boolean}
```

`kind` 选 person、group、event、place、project、topic、relation 或 memory。`limit` 范围 10–250，接口默认 90，控制台初始请求 80，`focus` 用节点 ID。`user_id` 也匹配核实的参与者，`group_id` 限定来源群。只传群节点 focus 可展开跨群关联。

- `participant` 和 `origin` 分别连接来源账号、群聊与记忆。实体和记录间的原有关联可只有 label
- `coevent`、`appearance` 和 `shared` 分别表示共同事件、群内记录和两群共同参与者。count 为局部图的事件数、记录数或账号数。前两类最多返回 3 个 memory_ids
- `shared` 的 via 最多返回 3 个人物节点 ID。第 i 位共同参与者的两个 memory_ids 位于 2i 和 2i+1，依次对应 source 群与 target 群，i 从 0 开始。所有编号均可回查当前图中的记忆节点

### 实验室

**`lab`** `{identity:Identity,text,budget?:number,mode?,rerank?,start?,end?,recent?:string[],allow_models?:boolean}`

```text
{mode, intent, query, keywords:string[],
  paths:Record<string, {id, text, score}[]>,
  stages:Record<string, number>,
  candidates:Candidate[], selected:Candidate[], text, tokens, estimated, budget,
  cache:Record<string, boolean>, elapsed_ms, degraded:string[]}
```

- `text` 为 1–768 字。`recent` 最多 4 条，每条不超过 256 字。起止时间同 [Filters](#filters)。
- `Candidate` 为 `{id,text,score,keywords:string[],similarity:number|null,paths:string[],reason,kind,event_at}`。主题词路径表示命中有来源依据的短名称。
- 预算 0–8,000，默认沿用 `max_tokens`，只能收紧。默认 `keyword` 且关闭重排。启用重排或选择 auto、dense、hybrid、deep 时显式传 `allow_models:true`。
- `overview.retrieval_mode` 为当前聊天检索策略，`rerank_enabled` 表示已开启重排且选择了重排实例。`lab.mode` 返回实际执行策略，纯时间线回顾可能只需 `keyword`。`lab` 可额外返回 `group_filter: true` 表示已限定来源群聊。未命中时可返回 `miss_reason`，取值与[召回日志](TROUBLESHOOTING.md#召回为零)一致。实验使用输入身份的实际读取权限
- 聊天工具 `yunjian_search_memory` 的可选参数 `group_id` 只缩小可读来源，不使用插件间查询权限。可与 `current_speaker`、`other_sessions`、`start`、`end`、`exclude_seen` 同时使用。按群回顾时 `query` 可留空，有话题时只填写内容关键词

### 生命周期与用量

**`lifecycle`** `{days?:number}`

```text
{curves:[{kind, half_life, fading_days, dormant_days, retention_days}],
  upcoming:Memory[],
  protected:Memory[],
  jobs:Job[],
  historical:number, forecast:{active, fading, dormant, deleting}}
```

默认 30 天，接口可传 0–3,650 天。活跃度为 `2^(-天数/半衰期)`，使用动态半衰期或本地模拟倍率。阈值为 0.5 和 0.125。

`retention_days` 是该类型的普通保留天数，长期保护类型返回 null。条目字段 `deadline` 是实际删除期限的 Unix 秒数，受保护的记忆为 null。`historical` 为预测时仍保留的失效或已替代版本数，与 `forecast` 中四项合计为当前总数。`forecast.deleting` 是所选区间内到期的条数，`upcoming` 按截止时间列出前 12 条。概览里的 `deleting` 单列未来 30 天到期数量，`fading_30d` 和 `dormant_30d` 为第 30 天的状态预测。配置 `half_<kind>` 单位为天。

**`usage`** `{start?,end?,persona_id?,model?,task?}`

```text
{input, output, estimated_input, estimated_output, injected, embedding, rerank, extract, deep,
  cache_read:number|null, cache_miss:number|null, cache_rate, p50, p95, p99, queue,
  db_bytes, index_bytes,
  failures, degraded, calls,
  trend:[{day, input, output, estimated_input, estimated_output, injected, embedding, rerank, extract, deep}],
  tasks:string[],
  models:string[]}
```

- `task` 可选 recall、extract、embedding、rerank、deep、tool。只聚合插件任务，未知供应商缓存为 null，旧聊天用量排除。
- `hits`、`checks`、`cache_rate` 表示本地检索缓存。`cache_write` 是可空的供应商缓存创建量。`provider_cache_rate` 只用报告的命中与未命中输入 Token 计算。
- `sources` 分任务返回 task、input、output、cache_read、cache_miss、cache_write、reported、samples、provider_cache_rate。`estimate_source` 标明估算器。

## 设置与维护

### 设置

**`settings`** `{}`

```text
{schema, values, version:string,
  models:Model[], sessions:string[], plugins:[{value, label, hint}], presets, groups, bounds}
```

- `schema` 是扁平字段，含 description、hint、type、options、labels、_special、default。`groups` 是 `{key,title,keys,advanced}` 数组，`bounds` 为数值范围。
- `sessions` 最多 500 个群聊与私聊 UMO。插件列表提供其他已启用插件的注册名与显示名。
- `presets` 中 light、balanced、deep 为局部补丁。模型、名单内容、共享规则、保留期和日志档位不变。三档都会关闭采集白名单开关。逐项含义与限制见[配置参考](CONFIGURATION.md)。

| 接口 | 请求 | 响应 |
| --- | --- | --- |
| `preview_prompt` | `{field,values}` | `{text,estimated_tokens,counter}` |
| `configure` | `{values,version,confirm:true}` | 与 `settings` 相同 |

- **提示词预览**。接受提示词和提取相关的 `auto_summary`、`capture_replies`、`extract_detail`、`extract_limit`、`model_min_confidence`。使用虚构示例，优先用 AstrBot 估算。不读取真实聊天、不保存、不调用模型。
- **保存**。配置向导、预设与参数设置共用草稿。传完整草稿及版本号，版本冲突后刷新。七项 `prompt_*` 留空使用默认值。启动时自动更新完全匹配已知旧默认值的文案，保留自定义内容。

<details>
<summary>展开 settings.values 的常用字段和任务状态</summary>

接口使用扁平字段，原生配置的分组路径见[配置参考](CONFIGURATION.md)。

| 字段 | 用途 |
| --- | --- |
| `auto_capture`、`full_capture`、`capture_replies` | 自动采集总开关、全量观察、记录已发出的回复 |
| `capture_whitelist_enabled`、`capture_sessions` | 开关与完整会话标识列表分开，名单留空且开关打开会暂停所有自动采集 |
| `use_llm`、`instant_llm`、`model_min_confidence` | 自动提取、逐条排队、最低采信分 |
| `extract_detail`、`extract_limit` | 提取侧重、每窗写入上限 |
| `max_window_seconds` | 限制首条等待时间，0 跟随 `idle_seconds` |
| `default_scope`、`commands_enabled` | 已有普通记忆也跟随默认检索范围。管理员命令默认开启，关闭时静默，预设保留当前值 |
| `vector_batch`、`vector_concurrency`、`model_concurrency` | 每批文档数、索引批次并发、插件总并发。索引 `dimension` 取实际返回维度，未知为 0 |
| `extract_timeout`、`extract_retries` | 默认 180 秒，首次失败后默认再试 2 次，可设 0–8。`ReviewTimeout` 保留完整窗口 |
| `extract_max_tokens` | 单次提取输出上限，`ReviewTruncated` 表示模型报告输出截断 |

任务错误 `ReviewContext` 表示提取输入超限，或完整窗口和预留输出超出模型上下文。任务转为失败，保留期内可手动重试，不自动删减证据重发。

</details>

### 维护

**`maintenance`** 接受 `{action,name?:string,id?:number,confirm?}`，返回 `{message:string}`。

| action | 用法 |
| --- | --- |
| backup、maintain、summarize、check | 备份、维护、整理、检查 |
| restore、remove_backup | 传列表中的 `name` 并确认。恢复前先备份现状并执行删除保护 |
| reindex | 重建索引，需确认 |
| retry | 指定失败任务 ID。受容量、来源、策略和保留期限制，开始新一轮有限尝试 |
| retry_failed | 批量重试，需确认 |
| ignore_failed | 指定 ID 忽略单项，省略忽略全部，均需确认 |

**`diagnostics`** `{}`

```text
{index:Index,
  jobs:Job[],
  backups:[{name, bytes, created_at}],
  db_bytes, queue, fts:boolean, schema_version:number, integrity:string,
  warnings:string[], pending_evidence:number,
  activity:[{at, state}], failure_counts:[{category, total, last_at}]}
```

- `activity` 倒序最多 32 项，不含正文。状态含 collected、waiting、instant、automatic、filtered、full、failed、miss、online_wait、online_timeout、local_fallback。`unselected` 表示模型未选中，`provider_wait` 表示等待限流恢复。
- `pending_evidence` 含可重试消息。任务类型 `instant`、`extract` 分别为即时和批量。尝试次数包含首次，`ready_at` 是最早执行时间。
- `window_counts` 含 open、pending、running、failed、active、limit、paused、quota_exhausted、messages、chars、max_writes 和 windows。抽样最多 8 窗，每窗含 size、speakers、chars、first_at、last_at、ready_at。自身回复按一位发言者计算。
- `counter` 返回进程内计数器的 source、hits、checks。

## 输入边界

管理页请求为 `POST application/json`，单次请求体最多 1 MiB。请传正确的 JSON 类型，数值必须有限。请求对象默认拒绝未知字段。导入记录会忽略不支持的附加字段。

| 状态码 | 处理建议 |
| --- | --- |
| 400 / 422 | 检查业务约束、字段、类型与长度 |
| 403 / 404 | 核对管理员身份与端点名 |
| 409 | 读取期间数据或权限已变化，刷新后重试 |
| 413 / 415 | 缩小请求体，检查内容类型 |
| 500 / 503 | 检查插件是否就绪、模型与磁盘状态。重复提交前先核对上次结果 |

各端点的具体类型与必填字段以[请求模型](../yun/admin/forms.py)为准。完整配置的默认值和范围见[原生配置定义](../_conf_schema.json)。
