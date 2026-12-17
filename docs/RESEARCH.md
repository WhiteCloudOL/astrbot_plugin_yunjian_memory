# 从研究到云笺记忆

2026 年 12 月 17 日核对公开论文、源码与宿主接口。以下说明哪些做法适合聊天插件、落在哪里、怎样验证。原论文中的分数仅适用于各自的语料与推理环境。云笺的测量结果与失败案例见 [评测](BENCHMARKS.md)。

## 宿主的边界

最低适配版本取 [AstrBot v4.30.5](https://github.com/AstrBotDevs/AstrBot/releases/tag/v4.30.5)。在这一版本上同时验证了视图令牌、用户临时内容、动态 Provider、工具注册和热重载。版本范围是 `>=4.30.5,<5`，更早版本没有走过这套集成测试。CI 还会解析最新稳定版，可能与最低版本重合。

| 依据 | 接入方式 |
| --- | --- |
| [插件入口](https://docs.astrbot.app/dev/star/plugin-new.html)、[StarManager](https://github.com/AstrBotDevs/AstrBot/blob/v4.30.5/astrbot/core/star/star_manager.py)、[StarTools](https://github.com/AstrBotDevs/AstrBot/blob/v4.30.5/astrbot/core/star/star_tools.py) | 采用原生 Star 生命周期和宿主日志。初始化时先打开数据根目录下的独立库，再发布接口。终止时收回任务、连接和注册项。 |
| [消息事件](https://docs.astrbot.app/dev/star/guides/listen-message-event.html)、[主会话](https://github.com/AstrBotDevs/AstrBot/blob/v4.30.5/astrbot/core/astr_agent_runtime/main_session.py)、[人格管理器](https://github.com/AstrBotDevs/AstrBot/blob/v4.30.5/astrbot/core/persona_mgr.py) | 在聊天请求钩子解析当前事件与对话人格。账号、平台实例、机器人配置和可见范围来自宿主。会话窗口用于短时指代，同一人格换窗口仍可找回长期事实。工具只接受本轮授权的身份和引用，模型不能自选账号。 |
| [配置](https://docs.astrbot.app/dev/star/guides/plugin-config.html)、[模型](https://docs.astrbot.app/dev/star/guides/ai/models.html)、[Provider](https://github.com/AstrBotDevs/AstrBot/blob/v4.30.5/astrbot/core/provider/provider.py) | 由原生选择器指定实例。不同任务分别限时、计量和降级。无需分发客户端密钥、重排服务或模型权重。仅对当前请求覆盖受支持 SDK 的超时，保留共享 Provider 的设置。 |
| [原生视图](https://docs.astrbot.app/dev/star/guides/plugin-views/)、[插件页](https://docs.astrbot.app/dev/star/guides/plugin-views/plugin-page.html)、[Web API](https://docs.astrbot.app/dev/star/guides/plugin-views/web-api.html)、[视图实现](https://github.com/AstrBotDevs/AstrBot/blob/v4.30.5/astrbot/dashboard/services/plugin_page_service.py)、[接口路由](https://github.com/AstrBotDevs/AstrBot/blob/v4.30.5/astrbot/dashboard/api/plugins.py) | 页面构建到相对路径，调用宿主 Bridge。管理接口另核对管理员，实验室按模拟主体过滤。仅使用宿主端口。 |
| [插件发布](https://docs.astrbot.app/dev/star/plugin-publish.html) | 独立元数据、许可证和图标。用 Git 导出规则及打包脚本把安装内容与开发材料分开。 |

## 研究选择

轻量、均衡、深度三档共享以下授权及证据选择逻辑。它们改变候选来源、预算和校验成本。下表中“参考”表示独立实现的设计借鉴，论文专用的训练权重、裁判和外部服务均未随插件提供。

| 研究 | 云笺采用的思路 | 取舍 |
| --- | --- | --- |
| [MixUA](https://arxiv.org/abs/2611.10439) | 把“谁提供”和“谁可以看”分开。SQL 检索前、生成前、工具读证据时复核访问边界 | 用可撤销的明确授权，避免从昵称或模型预测推断共享许可 |
| [Vernier](https://arxiv.org/abs/2611.40954) | 选择证据时考察已经覆盖的线索、新增信息、重复与渲染成本，允许一条也不选 | 本地贪心选择，未训练集合分类头，也不保证背包全局最优 |
| [DGMA](https://arxiv.org/abs/2612.21999) | 时间、事实与原文互相校验，分歧时追加取证 | 主动缩小候选，不默认生成多份答案或投票 |
| [SwiftMem](https://arxiv.org/abs/2612.15525) | 先判断需求，按风险追加查询和工具调用 | 使用本地上限，跳过无关聊天，无在线整数规划器 |
| [双层记忆](https://arxiv.org/abs/2611.09807) 与 [原文对照](https://arxiv.org/abs/2610.24671) | 结构化事实回指本人原话，摘要能展开证据，时间衰减与真伪分开 | 原文有期限。自动命中不会形成自强化循环 |
| [前缀缓存](https://arxiv.org/abs/2612.11419) | 保持固定系统前缀，在本轮请求尾部放临时资料 | 真实命中还取决于宿主渲染、服务商块大小、模型路由与缓存逐出 |
| [LongMemEval](https://arxiv.org/abs/2410.10813) 与 [评测源码](https://github.com/xiaowu0162/LongMemEval) | 分别测试跨会话、时间定位、更新、拒答和多证据，用相对日期缩小检索范围 | 自建中文集按原文序号评分，未运行原论文榜单 |
| [A-MEM](https://arxiv.org/abs/2502.12110) 与 [HippoRAG](https://arxiv.org/abs/2405.14831) | 用实体连接相关经历，在已授权邻居中扩展 | 保留版本和原始证据，限制扩展范围。没有用生成式批量改写或全图 PageRank |

可追溯至实现与实验设置的细节见 [写入、修订与遗忘研究](RESEARCH_WRITING.md) 和 [检索、上下文与联合选择研究](RESEARCH_RETRIEVAL.md)。其中列出 Vernier 源码、D-ACR、记忆冲突研究、Mem0、Graphiti、Hindsight 和「我会牢牢记住你」等实现的具体位置与边界。

## 与 LivingMemory 的区别

以 [LivingMemory 2.18.1 的源码快照](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/tree/886465581db26e709052b68d81b0e7eb0aa079b4) 为对照。它在回复后安排提取窗口，可并行检索文档、图谱和原子记录，再关联父记忆。原子层有独立到期与维护策略，每日任务能处理漏跑日期。云笺在请求阶段分离本人有效原话，按身份与会话入队。事实独立保留时间版本，多个原文可支持同一版本。淡化按时间直接求值，长期不提会归档，冲突更新另走有效区间。检索时先限制受众，按问题需要补查原文、关系或日期，再按渲染成本选择。

这两种实现对一条“记忆”和可用候选的定义不同。尚未把两者的提取模型、原文保留、授权、候选与注入成本校准到相同条件，未给出速度或准确率排名。实际工程差异可结合 [写入依据](RESEARCH_WRITING.md)、[架构](ARCHITECTURE.md) 和 [检索](RETRIEVAL.md) 复核。
