# 云笺记忆接口

## 插件间查询

在同一 AstrBot 进程中，通过已启用的云笺实例调用 `query_memories`。传入当前真实消息事件，插件会解析发起者、人格和平台。这个方法只供 Python 插件直接调用，不注册为 Agent 工具、聊天命令或 Web 路由

```python
plugin = self.context.get_registered_star("astrbot_plugin_yunjian_memory")
if plugin and plugin.activated and plugin.star_cls:
    records = await plugin.star_cls.query_memories(
        event,
        user_id="1001",
        group_id="2002",
        query="报告",
        limit=5,
    )
```

- 至少传入一个非空字符串标识。`user_id` 精确匹配记忆的来源账号，`group_id` 匹配来源群，`source_session_id` 匹配完整 UMO，`conversation_id` 匹配对话窗口。多项同时满足。昵称、转述中的当事人和自由文本都不能代替这些标识
- `query` 可省略，按摘要正文做字面包含匹配，最多 256 字。`limit` 为 1–20 的整数，默认 5。按生效时间倒序返回。缺少标识、格式无效或事件身份无法核实时抛出 `ValueError`
- 返回字典列表，各项包含 `id`、`revision`、`text`、`kind`、`subject`、`subject_name`、`plan_status`、四个来源标识、`scope`、`event_at`、`valid_from` 和 `valid_to`。时间为 Unix 秒。无匹配或无权访问时返回空列表
- 本接口只跳过**共享查询名单**，调用者仍受默认检索范围、固定授权、暂停、准入和强制隔离约束。结果必须来自同一平台、适配器、Bot 配置和人格。示例中，若范围为「用户」，其他账号不能借此读取 1001 的个人记录
- 仅读取有效摘要，不调用模型，不注入聊天，不强化记忆。只将可信业务逻辑确认的 ID 用作参数，避免把接口直接转发给聊天模型

## 管理页接口

管理页通过宿主 Bridge 的 `apiPost(endpoint, payload)` 发送 JSON。所有端点只对经宿主身份核验的 Dashboard 管理员开放。成功直接返回下列对象，错误采用 AstrBot 的 error_response。时间均为 Unix 秒，记录 id 为整数，身份标识为字符串，无群聊等情况用空串。比例为 0–1。危险操作需要明确显示影响范围并二次确认后提交 `confirm: true`。

## 公共对象

- Identity 含 platform_id、adapter_id、bot_id、persona_id、user_id、group_id、conversation_id、source_session_id。前五个必填。新建记录需显式指定，实验室可以从已有身份中选择并覆盖字段。
- Memory 包含 Identity 和 id、text、kind、scope、visibility、state、attribute、value、subject、subject_name、plan_status、source、event_at、created_at、updated_at、valid_from、valid_to（可 null）、reinforced_at、stability、reinforcements、importance、confidence、pinned（boolean）、activity、half_life（天，固定为 null）、revision
  `user_id` 是来源账号，`subject_name` 是正文中可核实的当事人称呼，最长 24 个字符，未知时为空串。`reported` 表示发言者转述他人的情况。导入和合并保留归属，称呼不能授予权限
  `subject` 区分 self、assistant、dialogue、reported、interaction 等。`default` 表示普通记忆，按当前检索范围读取。`persona_user`、`session`、`user` 分别代表同人格跨会话、会话、用户。会话使用 `source_session_id`，对话 ID 仅作来源信息
- kind 可为 working/status/emotion/episode/preference/relation/important/core/fact/profile/plan/summary。state 可为 active/fading/dormant/archived/superseded/expired。scope 可为 default/persona_user/session/user/group/persona/bot/custom。visibility 为 default/private/group/public/custom，由 scope 与来源派生。自定义规则通过设置指定授权对象。
- Filters 可有 q、semantic（bool，默认 false，使用模型）、persona_id、user_id、platform_id、bot_id、conversation_id、source_session_id、group_id、kind、scope、visibility、state、min_importance、start、end、pinned、ids（整数数组），空值省略。分页 page 从 1 开始，size 1–100，sort 为 updated_at/created_at/event_at/importance，order 为 desc/asc。
- Index 为 {state: off|ready|building|failed, total, indexed, pending, dimension, fingerprint, error, bytes}。
- Job 含 id、kind、state、created_at、updated_at、error、attempts，状态 pending/running/done/failed。任务报告按需提供 total、processed、submitted、selected、filtered、invalid、added、revised、merged、summaries、limited、first_at、last_at、remaining、failed。无报告或尚未产生的值可为 null。汇总调度结束后仍需检查剩余数量及失败数，选中来源数与写入数分别统计
  任务列表按 updated_at 与 id 降序，包含最近更新的 24 项、最多 16 个运行中任务和最近一次总结。诊断还会列出最多 128 个失败任务。手动重试沿用原编号，重置本轮尝试次数。历史失败累计数独立保留
- Model 为 {id, model, type}，type 为 llm/embedding/rerank。

## 概览与记忆

- `overview` {} → {total, active, fading, dormant, archived, people, today_new, today_hits, avg_tokens, latency_ms, cache_rate, db_bytes, index:Index, queue, jobs:Job[], models:Model[], providers:{extract_provider,embedding_provider,rerank_provider,deep_provider}, recent:Memory[], trend:[{day:"YYYY-MM-DD",new,recalls,hits,tokens}], warnings:string[], identities:Identity[], personas:string[]}。identities 最多返回近期 100 条来源身份，可手输其他身份。
  另含 `default_scope`、`window_counts`、`window_sources: Identity[]`。后者与抽样窗口按相同顺序排列，仅提供给已认证的管理概览
  `personas` 列出记忆标识，`persona_labels` 将标识映射为显示名。筛选、写入、清理、导入导出及自定义授权均使用稳定的 `persona_id`。显示名可变化、可重复
- `personas` {} → {items:[{slot,name,active,version,memories,evidence,pending,profiles,linked}]}。slot 为稳定标识，name 为最近的宿主名称。只有 active 为真的记录可作目标。version 用于绑定时核对预览
- `rebind_persona` {source,target,source_version,target_version,keep_separate,confirm:true} → {message}。source 和 target 使用不同的 slot。目标已有数据时需 keep_separate=true，目标旧数据保留为未绑定。权限、记忆和来源仍按原标识保存。预览失效需重新查询，确认只生效一次
- `memories` Filters → {items:Memory[],total,page,size,degraded:string[]}。
- `detail` {id} → {memory:Memory, participants:string[], entities:[{name,kind,relation}], versions:Memory[], related:Memory[], reason:string}。来源会话、首位来源用户和群聊位于 memory 的身份字段。participants 为关联成员 ID 数组，省略编号的多人概述关联整个窗口
- `save` {identity:Identity,text,kind,scope?,importance,pinned,event_at?,plan_status?,entities?:[{name,kind,relation}],confirm?} 新建，编辑时再传 id、revision，禁止修改来源身份。省略 scope 时新建采用当前默认值，编辑保留原记录的范围。跨人格或共享及更改旧范围需要 confirm，强制隔离来源只能选 session。返回 {memory:Memory}
- `batch` {ids:number[], action: pin|unpin|archive|restore|delete|merge|scope|importance, confirm?, scope?, importance?, text?} → {count}。每批最多 100 条。delete/merge/scope 需确认，merge 限同归属同范围，首个 id 作为目标，需提供合并后的 text。restore 用于归档恢复，彻底删除不可撤回。
- `purge_options` 接受 `{field,filters?,q?,after?}`。字段限定为 platform_id、adapter_id、bot_id、persona_id、user_id、source_session_id。其他字段按精确 ID 联动，返回 `{items:[{value,identity?}],more}`，每页最多 60 条。前端可搜索已加载的名称，后端仅查 ID
- `qq_display` 接受 `{targets:Identity[]}`，每次 1–4 个，按输入顺序返回 `{items:[{user?,group?}]}`。仅核对库内已有 aiocqhttp 身份，不接受头像 URL 或自定义适配器动作
- `purge` 接受 Identity 的可选筛选字段，至少指定用户 ID、人格或来源会话一个。先不传 confirm 预览 {count,evidence_count,profile_count,snapshot}，再原样带回这四项及原筛选条件，增加 confirm=true 确认。返回与预览相同的四项。件数包含历史版本、派生摘要、暂存的来源消息和无剩余记忆的档案。摘要值随待删除对象变化，过时须重新预览。
- `export` Filters → {items:Memory[],total,page,size}，与 memories 同形，前端按页拉取并生成本地 JSON/JSONL。
- `import` {items:Memory[],confirm:true} → {count}，限 100 条、1 MiB，按新记录导入，只接收导出的当前事实和明确的身份，不接受数据库路径、可执行内容或权限凭据。

## 人物、图谱与实验

`lab` 可额外返回 `group_filter: true` 表示已限定来源群聊。未命中时可返回 `miss_reason`，取值与[召回日志](TROUBLESHOOTING.md#召回为零)一致。实验使用输入身份的实际读取权限

聊天工具 `yunjian_search_memory` 的可选参数 `group_id` 只缩小可读来源，不使用插件间查询权限。可与 `current_speaker`、`other_sessions`、`start`、`end`、`exclude_seen` 同时使用。按群回顾时 `query` 可留空，有话题时只填写内容关键词

- `people` {q?,page?,size?,persona_id?} → {items:Person[],total}。Person = Identity + {name,aliases:string[],count,last_at,familiarity,binding:string}。binding 为管理员指定的跨平台同人标识，默认空。
- `person` {identity:Identity} → {person:Person,memories:Memory[],relations:[{name,kind,relation,memory_id}],history:[{day,count}]}。
- `profile` {identity:Identity,name,aliases:string[],binding,confirm:true} → {person:Person}，绑定变更影响权限。
- `graph` {q?,kind?,focus?:string,limit?:number,persona_id?,user_id?} → {nodes:[{id:string,label,kind,memory_id:number|null,detail:string}],edges:[{source:string,target:string,label:string}],truncated:boolean}。kind 取 person/event/place/project/topic/relation/memory，focus 为节点 id。前端做邻接与路径查找。
- `lab` {identity:Identity,text,budget,mode,rerank,start?,end?,recent?:string[],allow_models?:boolean} → {intent,query,keywords:string[],paths:Record<string,{id,text,score}[]>,stages:Record<string,number>,candidates:Candidate[],selected:Candidate[],text,tokens,estimated,budget,cache:Record<string,boolean>,elapsed_ms,degraded:string[]}。Candidate = {id,text,score,keywords:string[],similarity:number|null,paths:string[],reason,kind,event_at}。mode 取 auto/keyword/dense/hybrid/deep。默认 keyword 且关闭 rerank，完全本地。其余模式要求明确传 allow_models:true。
- `lifecycle` {days?:number} → {curves:[{kind,half_life,fading_days,dormant_days,archive_days}],upcoming:Memory[],protected:Memory[],jobs:Job[],forecast:{active,fading,dormant,archived}}。默认 30 天。公式为 2^(-天数/半衰期)，强化后用实际动态半衰期或本地模拟倍率，阈值 0.5/0.125/0.03125。
- `usage` {start?,end?,persona_id?,model?,task?} → {input,output,estimated_input,estimated_output,injected,embedding,rerank,extract,deep,cache_read:number|null,cache_miss:number|null,cache_rate,p50,p95,p99,queue,db_bytes,index_bytes,failures,degraded,calls,trend:[{day,input,output,estimated_input,estimated_output,injected,embedding,rerank,extract,deep}],tasks:string[],models:string[]}。task 可选 recall/extract/embedding/rerank/deep/tool。只聚合插件任务，未知的供应商缓存统计为 null，旧聊天用量不进入聚合、筛选或趋势
  `hits`、`checks`、`cache_rate` 表示本地检索缓存。`cache_write` 是可空的供应商缓存创建量。`provider_cache_rate` 只用报告的命中与未命中输入 Token 计算。`sources` 分任务返回 task、input、output、cache_read、cache_miss、cache_write、reported、samples、provider_cache_rate。`estimate_source` 标明估算器

## 设置与维护

- `vector_batch` 控制单批文档数，`vector_concurrency` 控制后台批次并发，`model_concurrency` 限制所有插件模型请求。索引的 `dimension` 来自实际返回向量。未确认维度时显示 0
- `max_window_seconds` 限制首条消息等待时间，0 跟随 `idle_seconds`。`extract_max_tokens` 限制单次提取输出，`ReviewTruncated` 表示模型报告输出截断。`extract_retries` 是首次失败后的自动重试次数，默认 2，范围 0–8。任务 `attempts` 包含首次尝试，`ready_at` 是任务最早可执行的时间戳

- 设置接口中的 `commands_enabled` 是布尔值，默认 `true`。仅 AstrBot 管理员可以使用聊天命令及别名，关闭后云笺对命令保持静默。切换预设时保留当前值
- `settings` {} → {schema,values,version:string,models:Model[],sessions:string[],presets,groups,bounds}。light、balanced、deep 是可预览的局部配置补丁。模型选择、共享规则、名单内容、保留策略和日志档位保持不变。`sessions` 提供最多 500 个群聊与私聊 UMO。schema 为扁平字段，含 description、hint、type、options、labels、_special、default 等。groups 为 {key,title,keys,advanced} 数组，bounds 给出数值范围
- `auto_capture` 控制两条自动路径。`full_capture`、`capture_whitelist_enabled`、`capture_sessions`、`capture_replies`、`instant_llm` 分别控制全量采集、白名单启用、会话标识、已送达回复与即时提取。`extract_detail` 和 `extract_limit` 控制提取侧重和每窗写入上限。`default_scope` 决定普通记忆的当前检索范围，切换后对已入库的普通记忆生效
- `shared_recall_restricted` 默认开启，`shared_recall_mode` 为 `whitelist` 或 `blacklist`，默认前者。`shared_recall_whitelist` 和 `shared_recall_blacklist` 各存一份发起查询的用户 ID 列表。白名单为空时所有人受限，黑名单为空时所有人可按原权限查询
- `preview_prompt` {field,values} → {text,estimated_tokens,counter}。仅管理员可用。接受提示词及提取相关的 `auto_summary`、`capture_replies`、`extract_detail`、`extract_limit`、`model_min_confidence`。使用虚构示例，优先用 AstrBot 估算。不读取真实聊天、不保存、不调用模型
- `configure` {values,version,confirm:true} → 同 settings。版本不一致需刷新。`use_llm` 控制自动提取，`instant_llm` 控制新消息是否独立处理，`model_min_confidence` 控制最低分。八项 `prompt_*` 为纯文本，留空使用默认值。导入导出经过本地草稿及预览，保存前仍由服务端复核
- `maintenance` {action: backup|restore|remove_backup|reindex|maintain|summarize|check|retry, name?:string,id?:number,confirm?} → {message:string}。restore/remove_backup/reindex 需确认，备份名只能取下面的列表，retry 需失败任务 id。恢复会先备份现状并执行删除保护。 retry 在活跃容量、来源、现行策略及保留期均允许时开启新一轮有限尝试。`instant` 和 `extract` 分别表示即时和批量任务。
- `diagnostics` {} → {index:Index,jobs:Job[],backups:[{name,bytes,created_at}],db_bytes,queue,fts:boolean,schema_version:number,integrity:string,warnings:string[],pending_evidence:number,activity:[{at,state}],failure_counts:[{category,total,last_at}]}。`activity` 按时间倒序最多 32 个状态，包含 collected、waiting、instant、automatic、filtered、full、failed、miss、online_wait、online_timeout、local_fallback 等，不含正文。`pending_evidence` 含仍可重试的消息。
  `window_counts` 包括 open、pending、running、failed、active、limit、paused、quota_exhausted、messages、chars、max_writes 和 `windows`。窗口抽样最多 8 个，每个包含 size、speakers、chars、first_at、last_at、ready_at。speakers 为不同发言者数量，自身回复按一位计算。`counter` 返回进程内计数器的 source、hits、checks。`unselected` 表示模型没有选中，`provider_wait` 表示等待限流恢复

## 输入边界

settings 返回的 schema、groups、bounds、values、version、models、sessions、presets 均位于顶层。每个身份字段不超过 256 字，正文 1–2000 字。实体 kind 取 person/event/place/project/topic/relation，plan_status 取空串/pending/completed/cancelled/unknown。half_<kind> 为天数。实验预算 0–8000，仍受全局上限约束。图谱 limit 为 10–250。
