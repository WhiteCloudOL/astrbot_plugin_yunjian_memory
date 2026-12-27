# 存储、索引与一致性

主库位于 `StarTools.get_data_dir("astrbot_plugin_yunjian_memory") / "memory.sqlite3"`，默认在 `data/plugin_data/astrbot_plugin_yunjian_memory/`。宿主单独管理配置。

## 数据结构

| 表 | 数据与约束 |
| --- | --- |
| `memories` | 记忆正文、来源身份、范围、随机 UID、版本族、属性、计划状态、有效区间、事件时间及活跃度。`subject` 标识陈述关系，`subject_name` 是可留空的当事人称呼。普通记忆按 `default` 保存，检索时应用当前策略 |
| `evidence`、`memory_evidence` | 队列暂存消息、平台 ID、发言时间、时区、角色和处理状态。`clock_known` 标识能否使用发言时间换算日期。完成即清空消息正文，可选的消息引用只关联编号 |
| `window_inputs`、`pending_window` | 分窗键和暂存的发言者称呼、提及标记。处理完成后随消息正文清理 |
| `event_participants` | 多人事件的账号标识，用于成员查询、权限复核和清理，随记忆删除 |
| `event_speakers` | 已核实成员在摘要中的署名位置及该成员最后一条所选发言的时间，随成员关联删除 |
| `memory_topics` | 提取时已核对的短名指纹和来源标识，依赖 `memory_sources`，移除来源即删除关联索引 |
| `memory_targets` | 可核实的待办目标时间精度和时区，配合事件时间使用，随记忆删除。无法确认日期时不填充 |
| `profiles`、`entities`、`connections` | 人物标签、人工绑定、按记忆归属的实体与关系边。昵称和实体不作为授权依据 |
| `jobs`、`job_reports`、`buffers`、`maintenance` | 有界任务、消息与产出计数、窗口起止时间、线程缓冲、租约、重试和维护游标 |
| `turn_links`、`onebot_links`、`memory_sources` | 已核实的 WebChat 轮次、OneBot 消息来源指纹、记忆的来源标识和撤销关系 |
| `failure_counts` | 按受限错误类别累计次数和最近发生时间，不含消息文本 |
| `pauses`、`decisions`、`erasures` | 账号停用、临时确认、删除及撤销共享的标识。删除标识用于防止恢复旧版或同一消息重投，长期保留 |
| `usage`、`activity_days`、`quotas` | 计数、时延、模型名称、人格、日聚合和调用额度。不写入完整对话、向量或提示词到用量表 |
| `recall_*` | 记忆词索引、可选 FTS5、当前及目标向量代、待建队列、归一化向量和分桶索引 |
| `role_life`、`role_life_terms` | 角色独立来源、修订、可见性、时间地点、摘要、撤回及删除标识。独立全文词索引随修订原子更新，归档或撤回即移除。不关联用户证据或参与者 |
| `persona_bindings` | 稳定标识 slot、最近的名称 name、可空且唯一的宿主记录指纹 host_key。业务表继续使用原 persona_id |

精确定义见[基础表](../yun/schema.py)和[检索索引](../yun/recall/schema.py)。

## 初始化与恢复

| 场景 | 行为 |
| --- | --- |
| 升级 | 格式 9（1.7.0–1.7.3）在单个事务内升到 10，新增角色事实表和索引，为同人绑定生成授权修订标识。用户记录、来源、向量、待办和配置保留 |
| 重启 | 恢复未封段窗口，回收未完成租约。群聊按时间线归窗，每条发言按来源去重 |
| 成功处理 | 满足 `processed=0 OR text=''`。消息编号可省略，仍保留来源关联。待整理和可重试消息只在保留期内暂存 |
| 撤回 | 用现有 OneBot 来源指纹补建撤回索引。WebChat 确认撤销后清理相关任务和失效记录，另有独立有效来源的记忆可保留 |
| 换模型 | 模型或向量维度变化时后台限流重建。只改默认检索范围则刷新权限与查询缓存 |
| 恢复 | 接受同一库格式 9 或 10 的兼容快照，重放删除记录。见[恢复步骤](BACKUP_AND_RESTORE.md) |

## 容量与运维

- 默认预算 2,048 MiB。按 SQLite 已用页估算，接近 96% 时留出清理余量。向量提交额外估算本批字节。
- WAL、空闲页、备份、旧索引和暂存副本可能另占磁盘。删除释放的页可复用，文件未必立即变小。
- 只运行一个写入实例。运行中不要删库、WAL 或 SHM，也不要单独复制热库文件。
