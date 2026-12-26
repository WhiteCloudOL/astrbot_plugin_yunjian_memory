# 云笺记忆接口

## 插件间查询

默认允许同一 AstrBot 进程内已启用的其他插件调用。可在 **设置 → 记忆范围与联动** 关闭 **启用插件联动**，或配置 **联动插件白名单**。白名单留空允许全部，填入注册名后仅允许名单内的插件。每次传入 `caller=self`，云笺核对注册表中的对象身份、启用状态和当前会话的插件开关。字符串插件名没有调用权。同进程 Python 缺乏强隔离，请审核接入插件，避免将这些方法直接转交聊天模型、HTTP 客户端或用户脚本

### 同一轮对话的补充召回

云笺在 `on_llm_request` 中会为指定群友、指代不清、拒绝查询、仅写入或更正等情况设置 `event.set_extra("yunjian.skip_fallback.v1", True)`。后续插件看到这个标记时应跳过本轮自动补查，避免把发言者的资料当作群友的记忆，或在刚更正时引用旧内容。标记只在当前事件内生效，不包含消息或账号。没有标记时也应先检查本轮临时资料，已有相关记忆或角色生活事实就无需重复查询。

### 能力探测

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

`capabilities` 是同步方法，返回 `methods`、`source`、`filters`、`kinds`、`subjects`、`plan_status`、`purposes`、`limits`、`offline_recheck` 和 `followup`。其他接口均使用 `await`。热重载后重新从宿主获取实例并探测，无法核实时停止依赖记忆的动作

`offline_recheck=true` 表示已授权跟进可以在没有新消息时复核。云笺和宿主必须正在运行，复核仍会读本地数据库、会话和当前人格。查询、复核与角色事实写入均不调用模型、不自动发送消息、不强化聊天记录

### 契约 1 增量能力

从云笺记忆 v1.8.0 起提供以下增量能力。最小宿主版本仍为 AstrBot 4.30.0，实际宿主回归使用 4.30.5。新实现的 SQLite 格式为 10，格式 9 自动迁移，无需清空记忆库。调用方应探测特性版本及 enabled，并确认方法可调用。已有契约 1 调用的参数及返回字段继续保留

在默认「人格」模式且调用插件获准时，`capabilities(caller=self)` 返回如下 JSON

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

获准调用的插件可使用角色生活事实接口；同用户跨会话能力随默认检索范围，选择「会话」时为 false。关闭联动或调用方不在允许名单时 capabilities 抛出 PermissionError

### 角色生活事实

仅供真实注册且启用的同进程插件使用。角色事实写入和撤回由统一的 `privacy.plugin_api_enabled` 与 `privacy.trusted_plugins` 控制，联动默认开启，名单留空允许全部已启用插件。角色事实独立归属

```python
async def write_role_life_fact(
    *, caller: Any, role: Mapping[str, Any], fact: Mapping[str, Any]
) -> dict[str, Any]: ...

async def revoke_role_life_fact(
    *, caller: Any, role: Mapping[str, Any], source_id: str, revision: int
) -> dict[str, Any]: ...
```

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

- role 的所有字段均严格校验，persona_name、source_world 及账号标识为 1–256 字符的非空可打印字符串。persona_key 取稳定 ID 或唯一记录编号及创建时间摘要，真实宿主保留 default 且无可靠行标识时才支持 reserved:default。云笺核对当前宿主名称、唯一 key 与自身的稳定 slot，不把调用方名称直接作为数据库归属
- scope=persona 省略 platform_id、adapter_id、bot_id，允许同一人格在符合权限的各账号召回。scope=bot 必填三个真实标识，其中 bot_id 是适配器当前登录的原始账号 ID（如 event.get_self_id()），无需拼接云笺内部的配置文件后缀（云笺从真实会话身份中还原该账号再比较）。无法独立确认登录时拒绝，当前已支持从适配器现有登录状态核对；aiocqhttp 多账号或无活跃连接、WebChat 等无法确认的情况拒绝
- fact.source_id 为 64 位小写十六进制，revision 为 1 至 9007199254740991 的整数。kind 取 event/work/diary，visibility 取 character/public。occurred_at 为已发生的 Unix 整数秒，start_at/end_at 可缺失或 null；event 必须提供非未来的 end_at，已知时间满足 start_at ≤ occurred_at ≤ end_at ≤ now（缺失端点不参与比较）。timezone 是有效 IANA 时区
- title 1–120 字，summary 1–2000 字，location 0–120 字。只接受调用方确认的角色自身生活事实，不上传私密或面向指定真实用户的材料、原始聊天、凭据、提示词或二进制。未知字段拒绝；调用方根据原记录的状态及披露权限选择同步内容
- character 仅可在同人格获准私聊作为角色自身背景召回，public 也允许该人格获准群聊使用。账号范围、暂停、宿主会话禁用、隔离开关和联动设置优先。角色事实保存在独立表中，搜索使用角色专用词索引和时间约束，普通全文与向量检索维持现有路径。角色事实不进入用户画像、聊天证据、关系图谱或跟进候选，Python 用户来源查询不返回角色事实
- 询问角色的经历时，云笺按各条记录的当地时区解释日期，并保留调用方指定的时间范围。只有问到日记时才引用日记摘录。询问具体习惯时，云笺从最近 14 个当地自然日的相关活动中每天最多选一条，泛问作息时不罗列无关活动。上下文只放得下部分内容时会跳过不完整的记录。具体建议由谁提出、角色是否采纳、是否形成习惯以及心情变化，都需要独立依据
- 唯一键为 caller 注册名 + persona slot + source_world + source_id，保存经过核对的宿主 key。成功返回 {"status":"ok","disposition":"created|duplicate|updated|revoked","receipt":"不透明凭据","revision":1}。重复相同版本及规范化 payload 返回原 receipt。高版本合法修订原子更新同一条。重新绑定到不同宿主不得转移历史来源。归档保留修订但停止召回，限制私聊后后续同步仍维持该限制
- 低版本返回 {"status":"stale","reason":"stale_revision"}，同版本异内容或不一致的来源账号范围返回 {"status":"conflict","reason":"revision_conflict"}。角色变化、授权变化、容量不足、已撤回或未知来源返回 status=unavailable，reason 取 role_changed、authorization_changed、role_or_capacity_changed、withdrawn、unknown_source；无效参数抛出 ValueError，未授权抛出 PermissionError。调用方仅在核对 status=ok、disposition、receipt 和 revision 后确认同步
- 对已知原始来源，角色改名或删除后仍可按原 persona_key、scope、source_world 和 source_id 撤回。撤回与管理员删除保留版本和来源标识，清空正文字段并同步移除词索引；同一已撤回来源永久停止写入，新的独立事实需使用新 source_id。恢复备份保留当前角色来源版本及撤回记录。重载后重新探测能力，持久 receipt 可用于核对重试结果
- 管理后台「记忆管理 → 角色生活事实」按人格、来源插件、类型及关键词分页查询，并可导出 JSON、归档、恢复、限制私聊和删除

### 默认同用户跨会话

```python
page = await api.query_memories(
    event, caller=self, source={"user_id": str(event.get_sender_id())},
    filters={"query": "关键词"}, purpose="recall",
    same_user_sessions=True, limit=8,
)
fresh = await api.resolve_refs(
    event, caller=self, refs=[item["ref"] for item in page["items"]],
    purpose="recall",
)
```

query_memories 的可选关键字参数 `same_user_sessions: bool | None = None` 在精确本人来源 recall 查询时遵循当前默认检索范围。「人格」「用户」允许本人跨会话、跨群取回普通记忆；「会话」限定当前来源会话。False 限定当前来源会话。True 从真实 event 推导本人 user_id，提供 user_id 时必须与本人一致。其他精确来源条件继续取交集

同一账号指当前平台、适配器、Bot 与配置组合及人格。私聊的跨账号只使用管理员已绑定的同人身份；如果指定了精确来源会话等条件，则继续匹配该条件。同群本人且具有群披露范围的记录会在查询项及 resolve_refs 对应项中包含 `"disclosure":{"group_id":"当前真实群号","allowed":true}`，普通私聊数据不能通过该模式进入群聊。群范围关闭、强制隔离、源或目标拒绝、暂停和时效均优先。其他用户与群级共享走原有授权规则，普通私人内容不可通过精确来源查询越权读取

引用与游标保留实际模式和精确来源，每次重新核对可见性。设置变更、解绑、来源修订或删除会撤销受影响引用；原跟进仍使用 purpose=followup 及原私聊单次确认。角色生活事实不会进入这些用户引用或待办。

### 查询与续页

```python
api = self.memory_api()
if api is None:
    return
source = {"user_id": event.get_sender_id(), "source_session_id": str(event.unified_msg_origin)}
filters = {
    "plan_status": "pending",
    "include_participation": True,
    "include_timing": True,
}
page = await api.query_memories(
    event, caller=self, source=source, filters=filters, limit=5, purpose="followup"
)
if page["status"] != "ok":
    return
refs = [item["ref"] for item in page["items"]]
if page["next_cursor"]:
    following = await api.query_memories(
        event, caller=self, source=source, filters=filters, cursor=page["next_cursor"],
        limit=5, purpose="followup",
    )
```

- `source` 必填，至少指定一个精确标识。`user_id` 匹配来源账号，`group_id` 匹配来源群，`source_session_id` 匹配完整 UMO，`conversation_id` 匹配对话窗口。多项取交集，昵称、被转述的人和通配符都不能代替来源标识
- 既有精确共享来源查询可按指定来源检索。人格、平台、适配器、Bot 配置、默认检索范围、单条授权、暂停、允许与拒绝名单、强制隔离、私聊披露仍生效。`purpose` 取 `recall`（默认）或 `followup`，引用不能跨用途使用
- 授权、有效期、休眠判断和筛选先于分页。按事件时间和记录 ID 降序，每页 1–20 条，默认 5 条。游标绑定调用方、请求身份、目标、用途和过滤条件，有效期 15 分钟。后续新增的记录不会插进当前序列
- 参数错误抛出 `ValueError`，插件未授权抛出 `PermissionError`。没有可见结果时 `items` 为空，版本持续变化无法稳定读取时 `status` 为 `unavailable`

| `filters` 字段 | 含义 |
| --- | --- |
| `query` | 摘要正文包含指定字面文本，最多 256 字 |
| `kinds`、`subjects` | 记忆类型和内容主体类型的非空列表，可用值见能力探测 |
| `plan_status` | 字符串或列表，支持 `pending`、`completed`、`cancelled`、`unknown` 和未设状态的空字符串 |
| `event_at` | `{"start": 1800000000, "end": 1800086400}`，起点包含，终点不包含，允许单边范围。时间统一使用 Unix 秒 |
| `ids` | 1–100 个正整数记录 ID，仍需提供精确来源 |
| `include_dormant` | 默认关闭，开启时可包含授权范围内的休眠记录。过期、归档和被替换的版本始终排除 |
| `include_participation` | 返回请求者自己的 `participation`，含 `is_owner`、`is_participant` 和可核实的发言时间 `said_at` |
| `include_timing` | 返回 `time_precision` 和 `target_time`。可确认的计划给出 `{at, precision, timezone}`。`day` 只代表那一天，`minute` 表示具体时刻。缺少可靠时间时为 `unknown` 和 `null`，不要拿事件索引时间当提醒时间 |

每条包含 `id`、`revision`、`ref`、`text`、`kind`、`subject`、`subject_name`、`plan_status`、四个来源标识、`scope`、`event_at`、`valid_from` 和 `valid_to`。返回值仅包含已授权摘要和元数据

查询待办时请用 `plan_status="pending"`。个人计划也可能出现在事件摘要中，限定 `kinds=["plan"]` 会遗漏这些记录。只说“下周末”时，按周末检索会覆盖周六和周日，`target_time` 为 `null`。即使提到“下周末下午三点”，仍需确认具体哪一天

### 批量复核与失效通知

```python
if refs:
    fresh = await api.resolve_refs(event, caller=self, refs=refs, purpose="followup")
    usable = fresh["items"]
    changes = await api.poll_invalidations(None, caller=self, binding=page["binding"])
    cursor = changes["next_cursor"]
```

`resolve_refs` 每次核对 1–20 条，建议保留完整 `ref={id, revision, binding}`。只给 ID 和版本时也必须由同一插件在当前请求者、同一用途下实际取得过。返回的 `items` 仅包括依然可见且来源与版本一致的记录，缺项应视为不可用，不能自动换成修改后的约定

每个非空页面对应一个 `binding`。首次轮询传 `None`，之后传该绑定自己的 `next_cursor`。`items` 只含失效的引用，没有正文、失效原因或全库变更。`reset=true` 时清空该绑定的派生数据。轮询按需检查，无法替代临发复核。普通引用和轮询绑定保留 1 小时，每个插件最多保留 256 个页面，超出时淘汰最早页面

### 单次私聊跟进

明确改约、完成或取消后，旧版本的引用和跟进许可失效。若同一事项有多个场次且无法唯一定位，云笺会保留这些安排并使相关旧引用失效。请在原私聊中问清场次，重新查询并取得同意

变更允许名单、拒绝名单或检索范围导致授权撤销时，已发出的相关引用和待确认请求随即失效。恢复访问后需重新申请，期间是否轮询不影响结果

```python
request = {
    "refs": [refs[0]], "purpose": "followup", "audience": "private",
    "due_window": {"start": starts_at, "end": ends_at},
}
result = await api.bind_followup(event, caller=self, **request)
# Display result["prompt"] only in the originating private chat.
# On the new confirmation event, supply exactly the same request.
confirmed = await api.bind_followup(confirmation_event, caller=self, **request)
if confirmed["status"] != "ok":
    return
handle = confirmed["handle"]

# At job execution, obtain the active API instance again.
before = await api.resolve_followup(handle, caller=self, phase="generate", job_id=job_id)
if before["status"] != "ok":
    return
# Prepare the message from before["item"] and check the job is still active.
permit = await api.resolve_followup(handle, caller=self, phase="send", job_id=job_id)
if permit["status"] != "ok" or not permit["send"]:
    return
# Deliver once to permit["audience"] using the host transport.
```

1. 只为本人在当前真实私聊中的一条可见记录申请。群聊、跨会话、其他账号、转述、图片及已完成或取消的计划不开放。`due_window` 由业务方和用户约定，必须在未来 7 天内结束
2. 首次返回 `consent_required` 时，调用方需在该私聊完整展示 `prompt`，其中包含插件名、事项、允许字段、时段与一次性确认语。用户在 5 分钟内单独发送确认语后，将这条新的真实消息作为 `confirmation_event` 再次调用。转发、引用、旧事件、布尔标记无法代替同意
3. 成功后返回不透明 `handle` 和 `expires_at`。有效期内仅可绑定一个 `job_id`。`generate` 只返回摘要、计划状态、事件时间，`send` 再次检查同意、来源、当前身份、权限、版本和任务状态。首次许可返回 `send=true` 和原私聊 UMO，同任务重试返回 `send=false`。调用方须保证发送幂等，处理实际投递失败
4. 用户取消时调用 `await api.cancel_followup(handle, caller=self)`，同时取消本方排程。账号暂停、改约、撤权、删除或身份不符时停止执行。任何 `unavailable` 都应停止本次跟进。每个调用方最多持有 128 项待确认请求和 128 个限时任务

引用、游标和跟进凭据保存在本次运行的内存里。插件重载、进程重启、恢复备份或联动开关、白名单变更后，需要重新获取引用并取得同意。不要记录确认语或任务凭据，也不要把它们放进提示词

## 管理页接口

管理页通过宿主 Bridge 的 `apiPost(endpoint, payload)` 发送 JSON。所有端点只对经宿主身份核验的 Dashboard 管理员开放。成功直接返回下列对象，错误采用 AstrBot 的 error_response。时间均为 Unix 秒，记录 id 为整数，身份标识为字符串，无群聊等情况用空串。比例为 0–1。危险操作需要明确显示影响范围并二次确认后提交 `confirm: true`。

### 控制台精简响应

`overview`、`memories`、`detail`、`people`、`person`、`graph`、`lifecycle`、`usage`、`settings`、`diagnostics` 支持可选的 `snapshot`。不传时返回下文的完整对象。首次传空串可请求精简视图，之后同一端点、同一组条件传回响应中的 64 位十六进制标签

- 每次请求都重新核验管理员权限。收到 `unchanged: true` 后，仅可复用同一标签的数据，并以本次返回的实时字段覆盖它。概览始终下发计数、时间窗、趋势和最近 5 个任务，详情始终下发完整的 `memory`
- 详情的历史与关联、人物时间线、生命周期及概览中的记忆链接只传显示字段，正文预览至多 160 字符。记忆管理保留批量操作所需的身份和完整正文。导出、修改、清理确认及模型实验不使用此机制
- 图谱使用 `links` 替代 `edges`。每条连线是 `[起点序号, 终点序号, 标签, 类型或 null, 数量?, 记忆 ID 数组?, 共同参与者序号数组?]`。序号从 0 开始，仅在当前响应的 `nodes` 内有效。打开详情使用记忆 ID，展开节点使用节点的 `id`

## 公共对象

- Identity 含 platform_id、adapter_id、bot_id、persona_id、user_id、group_id、conversation_id、source_session_id。前五个必填。新建记录需显式指定，实验室可以从已有身份中选择并覆盖字段。
- Memory 包含 Identity 和 id、text、kind、scope、visibility、state、attribute、value、subject、subject_name、plan_status、source、event_at、created_at、updated_at、valid_from、valid_to（可 null）、reinforced_at、stability、reinforcements、importance、confidence、pinned（boolean）、activity、half_life（天，固定为 null）、revision
  `user_id` 是来源账号，`subject_name` 是正文中可核实的当事人称呼，最长 24 个字符，未知时为空串。`reported` 表示发言者转述他人的情况。导入和合并保留归属，称呼不能授予权限
  `subject` 区分 self、assistant、dialogue、reported、interaction 等。`default` 表示普通记忆，按当前检索范围读取。`persona_user`、`session`、`user` 分别代表人格、会话、用户。会话使用 `source_session_id`，对话 ID 仅作来源信息
- kind 可为 working/status/emotion/episode/preference/relation/important/core/fact/profile/plan/summary。state 可为 active/fading/dormant/archived/superseded/expired。scope 可为 default/persona_user/session/user/group/persona/bot/custom。visibility 为 default/private/group/public/custom，由 scope 与来源派生。自定义规则通过设置指定授权对象。
- Filters 可有 q、semantic（bool，默认 false，使用模型）、persona_id、user_id、platform_id、bot_id、conversation_id、source_session_id、group_id、kind、scope、visibility、state、min_importance、start、end、pinned、ids（整数数组），空值省略。分页 page 从 1 开始，size 1–100，sort 为 updated_at/created_at/event_at/importance，order 为 desc/asc。
- Index 为 {state: off|ready|building|failed, total, indexed, pending, dimension, fingerprint, error, bytes}。
- Job 含 id、kind、state、created_at、updated_at、error、attempts，状态 pending/running/done/failed。任务报告按需提供 total、processed、submitted、selected、filtered、covered、invalid、added、revised、merged、summaries、limited、first_at、last_at、remaining、failed。无报告或尚未产生的值可为 null。汇总调度结束后仍需检查剩余数量及失败数，选中来源数与写入数分别统计
- `review_counts` 在有候选被跳过时返回原因及数量。`source` 来源、`identity` 人物、`number` 数字或标识、`time` 时间、`state` 状态、`topic` 主题、`overlap` 引用冲突、`format` 格式、`content` 事实依据。每个候选最多计一次。`covered` 单独统计因来源重叠而省略的候选，`invalid` 中缺少分类的历史数值不代表丢失的记忆条数
  任务列表按 updated_at 与 id 降序，包含最近更新的 24 项、最多 16 个运行中任务和最近一次总结。诊断还会列出最多 128 个失败任务。手动重试沿用原编号，重置本轮尝试次数。历史失败累计数独立保留
- Model 为 {id, model, type}，type 为 llm/embedding/rerank。

## 概览与记忆

- `overview` {} → {total, active, fading, dormant, archived, people, today_new, today_hits, avg_tokens, max_tokens, retrieval_mode, rerank_enabled, latency_ms, cache_rate, db_bytes, index:Index, queue, jobs:Job[], models:Model[], providers:{extract_provider,embedding_provider,rerank_provider,deep_provider}, recent:Memory[], trend:[{day:"YYYY-MM-DD",new,recalls,hits,tokens}], warnings:string[], identities:Identity[], personas:string[]}。identities 最多返回近期 100 条来源身份，可手输其他身份。max_tokens 为本轮记忆注入与工具输出的总上限
  另含 `default_scope`、`window_counts`、`window_sources: Identity[]`。后者与抽样窗口按相同顺序排列，仅提供给已认证的管理概览
  `personas` 列出记忆标识，`persona_labels` 将标识映射为显示名。筛选、写入、清理、导入导出及自定义授权均使用稳定的 `persona_id`。显示名可变化、可重复
- `personas` {} → {items:[{slot,name,active,version,memories,evidence,pending,profiles,linked}]}。slot 为稳定标识，name 为最近的宿主名称。只有 active 为真的记录可作目标。version 用于绑定时核对预览
- `rebind_persona` {source,target,source_version,target_version,keep_separate,confirm:true} → {message}。source 和 target 使用不同的 slot。目标已有数据时需 keep_separate=true，目标旧数据保留为未绑定。权限、记忆和来源仍按原标识保存。预览失效需重新查询，确认只生效一次
- `memories` Filters → {items:Memory[],total,page,size,degraded:string[]}。语义搜索先限定授权与筛选条件，再取最多 32 个向量近邻，合并符合相同条件的本地精确命中，去重后分页
- `detail` {id} → {memory:Memory, participants:string[], speakers:[{user_id,label,said_at}], entities:[{name,kind,relation}], versions:Memory[], related:Memory[], reason:string}。来源会话、首位来源用户和群聊位于 memory 的身份字段。participants 为关联成员 ID 数组。speakers 仅列多人事件中核验过的署名、对应账号和该成员最后一条所选发言的 Unix 时间。未定位到具体发言时可以只有关联成员。两个数组仅在管理权限下返回数据
- `save` {identity:Identity,text,kind,scope?,importance,pinned,event_at?,plan_status?,entities?:[{name,kind,relation}],confirm?} 新建，编辑时再传 id、revision，禁止修改来源身份。省略 scope 时新建采用当前默认值，编辑保留原记录的范围。跨人格或共享及更改旧范围需要 confirm，强制隔离来源只能选 session。返回 {memory:Memory}
- `batch` {ids:number[], action: pin|unpin|archive|restore|delete|merge|scope|importance, confirm?, scope?, importance?, text?} → {count}。每批最多 100 条。delete/merge/scope 需确认，merge 限同归属同范围，首个 id 作为目标，需提供合并后的 text。restore 用于归档恢复，彻底删除不可撤回。
- `purge_options` 接受 `{field,filters?,q?,after?}`。字段限定为 platform_id、adapter_id、bot_id、persona_id、user_id、source_session_id。其他字段按精确 ID 联动，返回 `{items:[{value,identity?}],more}`，每页最多 60 条。前端可搜索已加载的名称，后端仅查 ID
- `qq_display` 接受 `{targets:Identity[]}`，每次 1–4 个，按输入顺序返回 `{items:[{user?,group?}]}`。仅核对库内已有 aiocqhttp 身份，不接受头像 URL 或自定义适配器动作
- `purge` 接受 Identity 的可选筛选字段，至少指定用户 ID、人格或来源会话一个。先不传 confirm 预览 {count,evidence_count,profile_count,snapshot}，再原样带回这四项及原筛选条件，增加 confirm=true 确认。返回与预览相同的四项。件数包含历史版本、派生摘要、暂存的来源消息和无剩余记忆的档案。摘要值随待删除对象变化，过时须重新预览。
- `export` Filters → {items:Memory[],total,page,size}，与 memories 同形，前端按页拉取并生成本地 JSON/JSONL。
- `import` {items:Memory[],confirm:true} → {count}，限 100 条、1 MiB，按新记录导入，只接收导出的当前事实和明确的身份，不接受数据库路径、可执行内容或权限凭据。

## 人物、图谱与实验

`overview.retrieval_mode` 为当前聊天检索策略，`rerank_enabled` 表示已开启重排且选择了重排实例。`lab.mode` 返回实际执行策略，纯时间线回顾可能只需 `keyword`。`lab` 可额外返回 `group_filter: true` 表示已限定来源群聊。未命中时可返回 `miss_reason`，取值与[召回日志](TROUBLESHOOTING.md#召回为零)一致。实验使用输入身份的实际读取权限

聊天工具 `yunjian_search_memory` 的可选参数 `group_id` 只缩小可读来源，不使用插件间查询权限。可与 `current_speaker`、`other_sessions`、`start`、`end`、`exclude_seen` 同时使用。按群回顾时 `query` 可留空，有话题时只填写内容关键词

- `people` {q?,page?,size?,persona_id?} → {items:Person[],total}。Person = Identity + {name,aliases:string[],count,last_at,familiarity,binding:string}。binding 为管理员指定的跨平台同人标识，默认空。
- `person` {identity:Identity} → {person:Person,graph_focus:string,memories:Memory[],relations:[{name,kind,relation,memory_id,identity?:Identity}],history:[{day,count}]}。按账号及人格计入可核实的共同事件。事件保留首位来源用户，参与者身份随关系返回。graph_focus 可直接用作 graph 的 focus
- `profile` {identity:Identity,name,aliases:string[],binding,confirm:true} → {person:Person}，绑定变更影响权限。
- `graph` {q?,kind?,focus?:string,limit?:number,persona_id?,user_id?,group_id?} → {nodes:[{id:string,label,kind,memory_id:number|null,detail:string,identity?:Identity}],edges:[{source:string,target:string,label:string,kind?:string,count?:number,memory_ids?:number[],via?:string[]}],truncated:boolean}。kind 取 person/group/event/place/project/topic/relation/memory，focus 原样传入节点 ID。user_id 也匹配已核实参与者，group_id 精确限定来源群。只传群节点 focus 时可展开其他群的关联记录
  - `participant` 和 `origin` 分别连接来源账号、群聊与记忆。实体和记录间的原有关联可只有 label
  - `coevent`、`appearance` 和 `shared` 分别表示共同事件、群内记录和两群共同参与者。count 为局部图的事件数、记录数或账号数。前两类最多返回 3 个 memory_ids
  - `shared` 的 via 最多返回 3 个人物节点 ID。第 i 位共同参与者的两个 memory_ids 位于 2i 和 2i+1，依次对应 source 群与 target 群，i 从 0 开始。所有编号均可回查当前图中的记忆节点
- `lab` {identity:Identity,text,budget?:number,mode,rerank,start?,end?,recent?:string[],allow_models?:boolean} → {mode,intent,query,keywords:string[],paths:Record<string,{id,text,score}[]>,stages:Record<string,number>,candidates:Candidate[],selected:Candidate[],text,tokens,estimated,budget,cache:Record<string,boolean>,elapsed_ms,degraded:string[]}。Candidate = {id,text,score,keywords:string[],similarity:number|null,paths:string[],reason,kind,event_at}。未传 budget 时沿用当前 max_tokens，显式预算只能收紧上限。主题词路径表示已命中来源核准的短名称。mode 取 auto/keyword/dense/hybrid/deep。默认 keyword 且关闭 rerank，完全本地。其余模式要求明确传 allow_models:true。
- `lifecycle` {days?:number} → {curves:[{kind,half_life,fading_days,dormant_days,archive_days}],upcoming:Memory[],protected:Memory[],jobs:Job[],forecast:{active,fading,dormant,archived}}。默认 30 天。公式为 2^(-天数/半衰期)，强化后用实际动态半衰期或本地模拟倍率，阈值 0.5/0.125/0.03125。
- `usage` {start?,end?,persona_id?,model?,task?} → {input,output,estimated_input,estimated_output,injected,embedding,rerank,extract,deep,cache_read:number|null,cache_miss:number|null,cache_rate,p50,p95,p99,queue,db_bytes,index_bytes,failures,degraded,calls,trend:[{day,input,output,estimated_input,estimated_output,injected,embedding,rerank,extract,deep}],tasks:string[],models:string[]}。task 可选 recall/extract/embedding/rerank/deep/tool。只聚合插件任务，未知的供应商缓存统计为 null，旧聊天用量不进入聚合、筛选或趋势
  `hits`、`checks`、`cache_rate` 表示本地检索缓存。`cache_write` 是可空的供应商缓存创建量。`provider_cache_rate` 只用报告的命中与未命中输入 Token 计算。`sources` 分任务返回 task、input、output、cache_read、cache_miss、cache_write、reported、samples、provider_cache_rate。`estimate_source` 标明估算器

## 设置与维护

- `vector_batch` 控制单批文档数，`vector_concurrency` 控制后台批次并发，`model_concurrency` 限制所有插件模型请求。索引的 `dimension` 来自实际返回向量。未确认维度时显示 0
- `max_window_seconds` 限制首条消息等待时间，0 跟随 `idle_seconds`。`extract_timeout` 为记忆提取独立请求时限，默认 180 秒。`extract_max_tokens` 限制单次提取输出，`ReviewTruncated` 表示模型报告输出截断。`extract_retries` 是首次失败后的自动重试次数，默认 2，范围 0–8。`ReviewTimeout` 保留完整窗口内容并按原计划重试。任务 `attempts` 包含首次尝试，`ready_at` 是任务最早可执行的时间戳

- 设置接口中的 `commands_enabled` 是布尔值，默认 `true`。仅 AstrBot 管理员可以使用聊天命令及别名，关闭后云笺对命令保持静默。切换预设时保留当前值
- `settings` {} → {schema,values,version:string,models:Model[],sessions:string[],plugins:[{value,label,hint}],presets,groups,bounds}。light、balanced、deep 是可预览的局部配置补丁。轻量和均衡使用 `hybrid`，增强使用 `deep`。模型选择、共享规则、名单内容、保留策略和日志档位保持不变。`sessions` 提供最多 500 个群聊与私聊 UMO。plugins 提供其他已启用插件的注册名和显示名。schema 为扁平字段，含 description、hint、type、options、labels、_special、default 等。groups 为 {key,title,keys,advanced} 数组，bounds 给出数值范围
- `auto_capture` 控制两条自动路径。`full_capture`、`capture_whitelist_enabled`、`capture_sessions`、`capture_replies`、`instant_llm` 分别控制全量采集、白名单启用、会话标识、已送达回复与即时提取。`extract_detail` 和 `extract_limit` 控制提取侧重和每窗写入上限。`default_scope` 决定普通记忆的当前检索范围，切换后对已入库的普通记忆生效
- `preview_prompt` {field,values} → {text,estimated_tokens,counter}。仅管理员可用。接受提示词及提取相关的 `auto_summary`、`capture_replies`、`extract_detail`、`extract_limit`、`model_min_confidence`。使用虚构示例，优先用 AstrBot 估算。不读取真实聊天、不保存、不调用模型
- `configure` {values,version,confirm:true} → 同 settings。版本不一致需刷新。`use_llm` 控制自动提取，`instant_llm` 控制新消息是否独立处理，`model_min_confidence` 控制最低分。八项 `prompt_*` 为纯文本，留空使用默认值。导入导出经过本地草稿及预览，保存前仍由服务端复核
- `maintenance` {action: backup|restore|remove_backup|reindex|maintain|summarize|check|retry|retry_failed|ignore_failed, name?:string,id?:number,confirm?} → {message:string}。restore/remove_backup/reindex/retry_failed/ignore_failed 需确认，备份名只能取下面的列表，retry 需失败任务 id，retry_failed 批量重试，ignore_failed 指定 id 忽略单项或省略 id 忽略全部。恢复会先备份现状并执行删除保护。 retry 在活跃容量、来源、现行策略及保留期均允许时开启新一轮有限尝试。`instant` 和 `extract` 分别表示即时和批量任务。
- `diagnostics` {} → {index:Index,jobs:Job[],backups:[{name,bytes,created_at}],db_bytes,queue,fts:boolean,schema_version:number,integrity:string,warnings:string[],pending_evidence:number,activity:[{at,state}],failure_counts:[{category,total,last_at}]}。`activity` 按时间倒序最多 32 个状态，包含 collected、waiting、instant、automatic、filtered、full、failed、miss、online_wait、online_timeout、local_fallback 等，不含正文。`pending_evidence` 含仍可重试的消息。
  `window_counts` 包括 open、pending、running、failed、active、limit、paused、quota_exhausted、messages、chars、max_writes 和 `windows`。窗口抽样最多 8 个，每个包含 size、speakers、chars、first_at、last_at、ready_at。speakers 为不同发言者数量，自身回复按一位计算。`counter` 返回进程内计数器的 source、hits、checks。`unselected` 表示模型没有选中，`provider_wait` 表示等待限流恢复

## 输入边界

settings 返回的 schema、groups、bounds、values、version、models、sessions、presets 均位于顶层。每个身份字段不超过 256 字，正文 1–2000 字。实体 kind 取 person/event/place/project/topic/relation，plan_status 取空串/pending/completed/cancelled/unknown。half_<kind> 为天数。实验预算 0–8000，仍受全局上限约束。图谱 limit 为 10–250。
