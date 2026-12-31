# 写入、修订与遗忘的依据

2026-12-17 核对了下列公开源码。链接固定到检查时的提交。各项目只作设计参考，插件没有引入这些项目的代码、服务或模型。许可证指该提交的仓库根文件，不涵盖仓库中所有可选资源。

| 要核对的行为 | 参考方向 |
| --- | --- |
| 窗口何时结束，历史记录怎样维护 | LivingMemory 的提取、空闲与衰减 |
| 人物关系怎样变化 | 我会牢牢记住你的档案和权重 |
| 迟到的旧消息是否覆盖更正 | Mem0 的去重、Graphiti 的时间区间 |
| 已删除或已处理的片段如何处理 | Hindsight 的写入与批次恢复 |

[云笺的记忆模型](MEMORY_MODEL.md) · [遗忘与强化](FORGETTING.md) · [论文与取舍](#论文与取舍)

## 源码核对

### LivingMemory 2.18.1 · `88646558` · [AGPL v3](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/blob/886465581db26e709052b68d81b0e7eb0aa079b4/LICENSE)

- [MemoryReflection](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/blob/886465581db26e709052b68d81b0e7eb0aa079b4/core/event_handler_modules/memory_reflection.py#L198-L241) 在回复后规划提取窗口，结合轮次、空闲、日期边界、游标及并发控制。
- [检索层](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/blob/886465581db26e709052b68d81b0e7eb0aa079b4/core/managers/memory_engine_recall.py#L201-L264) 可与文档和图谱并行查找原子记录，再关联父记忆。
- [作用域](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/blob/886465581db26e709052b68d81b0e7eb0aa079b4/core/memory_scope.py#L243-L314) 将事件人格和用于过滤的人格分开。
- [AtomStore](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/blob/886465581db26e709052b68d81b0e7eb0aa079b4/storage/atom_store.py#L511-L617) 根据类型、重要性、强化等计算过期时间。
- [原子维护](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/blob/886465581db26e709052b68d81b0e7eb0aa079b4/core/managers/atom_lifecycle_manager.py#L65-L82) 分步处理超期、遗忘与清理。
- [每日衰减](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/blob/886465581db26e709052b68d81b0e7eb0aa079b4/core/schedulers/decay_scheduler.py#L140-L244) 另外处理漏跑日期和备份。这里讨论的是原子记录，不应将该清理策略推论到所有父记忆。

**云笺的处理**。每条事实单独保留版本和来源标识。按实际经过时间计算活跃度，停机后无需逐日回放。过期和淡化分别处理，未强化的记忆逐渐淡化，按独立保留期清理。群聊事件可以合并，个人偏好仍归实际发言者。

2026-12-18 复核 [窗口推进与空闲处理](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/blob/886465581db26e709052b68d81b0e7eb0aa079b4/core/event_handler_modules/memory_reflection.py#L397-L529)。云笺采用按来源分窗的思路，在被动和模型两个入口共用 SQLite 队列。模型每窗一次选择来源并归纳简述，旧任务通过票据校验。即时 LLM 也使用同一队列，避免另开无界请求。

### 我会牢牢记住你 2.6.16 · `dd2e075d` · [MIT](https://github.com/menglimi/astrbot_plugin_memory_companion/blob/dd2e075de9fd8283215c6da80981c92ec80120b8/LICENSE)

- [人物卡片](https://github.com/menglimi/astrbot_plugin_memory_companion/blob/dd2e075de9fd8283215c6da80981c92ec80120b8/core/person_card.py#L174-L282) 汇总档案与重点记忆。
- [人物权重](https://github.com/menglimi/astrbot_plugin_memory_companion/blob/dd2e075de9fd8283215c6da80981c92ec80120b8/core/person_weight.py#L137-L223) 综合跨日互动、重要经历、关系证据及人工修正并设上限。
- [写入判定](https://github.com/menglimi/astrbot_plugin_memory_companion/blob/dd2e075de9fd8283215c6da80981c92ec80120b8/core/write_gates.py#L815-L929) 可委托决策模型评估长期价值。
- [衰减候选](https://github.com/menglimi/astrbot_plugin_memory_companion/blob/dd2e075de9fd8283215c6da80981c92ec80120b8/core/service.py#L20892-L20971) 分开记录主动访问和被动注入，保护明确要求记住的内容。

**云笺的处理**。采用有上限的强化，人物关系需要可核实的来源。单次检索命中、模型自行生成的好感度和管理页浏览都不能成为关系变化的依据。

本地拦截拒存、可识别的敏感凭据及无效载荷。模型负责判断是否值得记住，转述与个人事实分开标注。

### Mem0 OSS · `01e71093` · [Apache-2.0](https://github.com/mem0ai/mem0/blob/01e71093f862b7a76d83384433f7be3a955da06e/LICENSE)

[Memory._add_to_vector_store](https://github.com/mem0ai/mem0/blob/01e71093f862b7a76d83384433f7be3a955da06e/mem0/memory/main.py#L920-L1096) 在启用推断时取近期消息和向量近邻，将标识映射为临时编号，一次生成候选，再比对已有候选和批内哈希，批量写入并记历史。近邻未命中时，这一步的哈希集合不覆盖全部旧事实。

**云笺的处理**。提取模型只通过当前批次的消息编号选择证据。模型没有访问或修改任意旧记录的入口。确定性去重和同一主体属性的版本比较可在没有 Embedding 的环境执行。相似度只用于发现关联，不能独立构成覆盖依据。

### Graphiti · `946db6bd` · [Apache-2.0](https://github.com/getzep/graphiti/blob/946db6bd543ae45aa657bf855afd8d8a64ef1e16/LICENSE)

[add_episode](https://github.com/getzep/graphiti/blob/946db6bd543ae45aa657bf855afd8d8a64ef1e16/graphiti_core/graphiti.py#L1500-L1624) 区分事件参考时间与处理时间，提取并解析实体及边。[apply_temporal_invalidation](https://github.com/getzep/graphiti/blob/946db6bd543ae45aa657bf855afd8d8a64ef1e16/graphiti_core/utils/maintenance/edge_operations.py#L771-L842) 处理已经结束和迟到的边，并判断有效区间是否重叠。

**云笺的处理**。比较同一权限、主体和属性下的事实版本。既保留事件发生时间，也保留陈述生效时间。旧批次晚完成、复述一段历史、并存两项爱好，均不能单凭插入顺序撤销现有偏好。SQLite 行与关系表足以表示这类变化，节省部署图数据库的负担。

### Hindsight · `066c5111` · [MIT](https://github.com/hindsightai/hindsight/blob/066c51110e2b244de91401a874546c6b0118f2d1/LICENSE)

原 [vectorize-io/hindsight](https://github.com/vectorize-io/hindsight) 链接现指向 hindsightai/hindsight。

- [结构化事实](https://github.com/hindsightai/hindsight/blob/066c51110e2b244de91401a874546c6b0118f2d1/hindsight-api-slim/hindsight_api/engine/retain/fact_extraction.py#L179-L226) 带有视角、实体和发生时间。
- [写入编排](https://github.com/hindsightai/hindsight/blob/066c51110e2b244de91401a874546c6b0118f2d1/hindsight-api-slim/hindsight_api/engine/retain/orchestrator.py#L1501-L1568) 在生成向量前审查事实，避免被拒内容进入派生层。
- [批次恢复](https://github.com/hindsightai/hindsight/blob/066c51110e2b244de91401a874546c6b0118f2d1/hindsight-api-slim/hindsight_api/engine/retain/orchestrator.py#L906-L954) 可排除已提交片段。

**云笺的处理**。云笺在持久化与送模前执行凭据筛查，处理返回值时再次检查内容与证据。若后台任务等待时被用户删除，应以写入时仍存在的、权限匹配的证据为准。模型返回的归属、权限、外部记录号都不可信。

## 论文与取舍

| 研究 | 验证了什么 | 云笺的取舍 |
| --- | --- | --- |
| [Edogun 等，双层记忆，§3、§5.6 和限制](https://arxiv.org/html/2611.09807v1) | 在 LoCoMo 的十段对话上使用相同生成器和裁判作配对比较。短事实问答与需要原文措辞的问题表现有别，纳入对抗题后总体优势未达显著。论文按轮数衰减、检索即强化，且直接将衰减权重加入排序有负面结果 | 云笺采用经过的真实时间，仅以有效用户行为强化，保留事件摘要和来源标识。阈值及半衰期是工程参数，并非从该论文拟合。 |
| [MemConflict](https://arxiv.org/abs/2605.20926) | 合成受控历史区分动态变化、静态纠错与条件适用性，检索命中和答案正确率可能分离 | 云笺按主体、属性、否定和时间分别判断，不能把“也喜欢”解释为“改为”。 |
| [Supersede](https://arxiv.org/abs/2606.27472) | 在 LongMemEval 知识更新子集比较全上下文和有限记忆。增加容量并不自动解决旧值干扰 | 云笺显式保留替代链，历史查询与当前查询遵循不同可见性。 |
| [MRMS](https://arxiv.org/abs/2607.04617) | 受控样例主要衡量生成前的选择 | 云笺将权限、版本和状态放在结构化记录，索引命中仍需复核。 |
| [Accept Changes, Reject Attacks](https://arxiv.org/abs/2610.41056) | 训练实验同时检验接受事实变更与排斥投毒 | 云笺不依赖额外微调，采用来源过滤、原句绑定、有限字段和权限复检。规则无法承诺识别所有间接指令。 |
| [Schema-Mem](https://arxiv.org/abs/2612.03541) | 在 LoCoMo 与 LongMemEval 上研究事实图与模型核验 | 云笺以批次替代逐轮提取，减少额外模型开销。歧义修订允许保留独立证据。 |
| [MemCtrl](https://arxiv.org/abs/2612.16892) | 分析不存储、删除、暂不使用三种不同控制需求 | 插件能控制自身的证据、索引和缓存，无法替用户擦除宿主已有的完整对话或第三方 Provider 留存。明确的暂停与删除入口应与执行结果一致。 |

以上研究不能替代本插件的中文评测，尤其不能推出跨群隔离率、真实模型抽取准确率或缓存命中率。具体语义见[记忆模型](MEMORY_MODEL.md)和[遗忘与强化](FORGETTING.md)。
