# 从研究到云笺记忆

2026 年 12 月 17 日核对公开论文、源码与宿主接口。原论文分数只适用于各自语料和推理环境。云笺的实际测量和失败案例见[评测](BENCHMARKS.md)。

| 要了解的问题 | 进一步阅读 |
| --- | --- |
| 消息如何入库，更正和遗忘怎么处理 | [写入、修订与遗忘](RESEARCH_WRITING.md) |
| 多人事件按什么线索查询，哪些证据会带入对话 | [检索、证据与上下文](RESEARCH_RETRIEVAL.md) |
| 如何在 AstrBot 中复现 | [开发环境](DEVELOPMENT.md) · [中文评测集](EVALUATION_DATA.md) |

## 宿主的边界

最低适配版本为 [AstrBot v4.30.0](https://github.com/AstrBotDevs/AstrBot/releases/tag/v4.30.0)，声明范围 `>=4.30.0`。在 4.30.0 和 4.30.5 隔离宿主中验证事件分发、会话标识、用户临时内容、工具注册、WebChat 撤销与热重载。4.30.0 的重排实例从宿主注册表读取。CI 另检查最新稳定版。

| 依据 | 接入方式 |
| --- | --- |
| [插件入口](https://docs.astrbot.app/dev/star/plugin-new.html)、[StarManager](https://github.com/AstrBotDevs/AstrBot/blob/v4.30.5/astrbot/core/star/star_manager.py)、[StarTools](https://github.com/AstrBotDevs/AstrBot/blob/v4.30.5/astrbot/core/star/star_tools.py) | 采用原生 Star 生命周期和宿主日志。初始化时先打开数据根目录下的独立库，再发布接口。终止时收回任务、连接和注册项。 |
| [消息事件](https://docs.astrbot.app/dev/star/guides/listen-message-event.html)、[主会话](https://github.com/AstrBotDevs/AstrBot/blob/v4.30.5/astrbot/core/astr_agent_runtime/main_session.py)、[人格管理器](https://github.com/AstrBotDevs/AstrBot/blob/v4.30.5/astrbot/core/persona_mgr.py) | 在聊天请求钩子解析当前事件与对话人格。账号、平台实例、机器人配置和可见范围来自宿主。会话窗口用于短时指代，同一人格换窗口仍可找回长期事实。工具只接受本轮授权的身份和引用，模型不能自选账号。 |
| [配置](https://docs.astrbot.app/dev/star/guides/plugin-config.html)、[模型](https://docs.astrbot.app/dev/star/guides/ai/models.html)、[Provider](https://github.com/AstrBotDevs/AstrBot/blob/v4.30.5/astrbot/core/provider/provider.py) | 由原生选择器指定实例。不同任务分别限时、计量和降级。无需分发客户端密钥、重排服务或模型权重。仅对当前请求覆盖受支持 SDK 的超时，保留共享 Provider 的设置。 |
| [原生视图](https://docs.astrbot.app/dev/star/guides/plugin-views/)、[插件页](https://docs.astrbot.app/dev/star/guides/plugin-views/plugin-page.html)、[Web API](https://docs.astrbot.app/dev/star/guides/plugin-views/web-api.html)、[视图实现](https://github.com/AstrBotDevs/AstrBot/blob/v4.30.5/astrbot/dashboard/services/plugin_page_service.py)、[接口路由](https://github.com/AstrBotDevs/AstrBot/blob/v4.30.5/astrbot/dashboard/api/plugins.py) | 页面构建到相对路径，调用宿主 Bridge。管理接口另核对管理员，实验室按模拟主体过滤。仅使用宿主端口。 |
| [插件发布](https://docs.astrbot.app/dev/star/plugin-publish.html) | 独立元数据、许可证和图标。用 Git 导出规则及打包脚本把安装内容与开发材料分开。 |

## 研究选择

轻量、均衡、增强三档共享授权与证据选择逻辑，改变的是候选来源、预算和校验成本。表中列出设计参考。相关论文使用的训练权重、裁判和外部服务不随插件分发。

| 研究 | 云笺采用的思路 | 取舍 |
| --- | --- | --- |
| [MixUA](https://arxiv.org/abs/2611.10439) | 把“谁提供”和“谁可以看”分开。SQL 检索前、生成前、工具读证据时复核访问边界 | 用可撤销的明确授权，避免从昵称或模型预测推断共享许可 |
| [Vernier](https://arxiv.org/abs/2611.40954) | 选择证据时考察已经覆盖的线索、新增信息、重复与渲染成本，允许一条也不选 | 本地贪心选择，未训练集合分类头，也不保证背包全局最优 |
| [DGMA](https://arxiv.org/abs/2612.21999) | 时间、事实与原文互相校验，分歧时追加取证 | 主动缩小候选，不默认生成多份答案或投票 |
| [SwiftMem](https://arxiv.org/abs/2612.15525) | 先判断需求，按风险追加查询和工具调用 | 使用本地上限，跳过无关聊天，无在线整数规划器 |
| [双层记忆](https://arxiv.org/abs/2611.09807) 与 [原文对照](https://arxiv.org/abs/2610.24671) | 结构化事实保留来源标识，时间衰减与真伪分开 | 整理完成后清空暂存正文，自动命中不触发强化 |
| [前缀缓存](https://arxiv.org/abs/2612.11419) | 保持固定系统前缀，在本轮请求尾部放临时资料 | 真实命中还取决于宿主渲染、服务商块大小、模型路由与缓存逐出 |
| [LongMemEval](https://arxiv.org/abs/2410.10813) 与 [评测源码](https://github.com/xiaowu0162/LongMemEval) | 分别测试跨会话、时间定位、更新、拒答和多证据，用相对日期缩小检索范围 | 自建中文集按原文序号评分，未运行原论文榜单 |
| [A-MEM](https://arxiv.org/abs/2502.12110) 与 [HippoRAG](https://arxiv.org/abs/2405.14831) | 用实体连接相关经历，在已授权邻居中扩展 | 保留版本和原始证据，限制扩展范围。没有用生成式批量改写或全图 PageRank |

## 与 LivingMemory 的区别

[LivingMemory 2.18.1](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/tree/886465581db26e709052b68d81b0e7eb0aa079b4) 在回复后安排提取窗口，可并行检索文档、图谱和原子记录，再关联父记忆。

云笺把接收、整理和引用分开。

1. **采集**。可从未唤醒事件中采集本人发言，按身份与来源会话分窗暂存。
2. **写入**。模型按事件汇总，程序核实发言者、来源和归属。事实单独保留时间版本，同一版本可有多份证据。
3. **检索**。先限制受众，按问题补查主题、关系或日期，再按渲染成本选择。

这两种实现对一条“记忆”和可用候选的定义不同。尚未把两者的提取模型、原文保留、授权、候选与注入成本校准到相同条件，未给出速度或准确率排名。实际工程差异可结合 [写入依据](RESEARCH_WRITING.md)、[架构](ARCHITECTURE.md) 和 [检索](RETRIEVAL.md) 复核。
