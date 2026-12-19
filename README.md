<div align="center">
  <img src="logo.png" alt="云笺记忆" width="112" height="112">
  <h1>云笺记忆 YunJian Memory</h1>
  <p>记住值得留下的细节，在合适的时候想起</p>
  <p>AstrBot >=4.30.0 · Python 3.12+ · AGPL-3.0-only</p>
</div>

「上次聊的课表项目，后来选了哪种数据库？」

把聊天中的经历、偏好与约定整理成记忆，通过全文与向量检索为当前对话提供线索

- **能接着聊上次的事**　把同一段经历里的尝试、转折和结果归纳在一起。对方讲的、别人做的和我的回复分开标注
- **能按群回顾发言**　问「我在摄影群里聊了什么」，再问「读书群呢」。支持按群号查找，QQ 还支持群名和能唯一匹配的简称
- **改口也能记清**　偏好和约定有时间与版本，推荐时优先使用仍有效的说法
- **决定记多久**　固定重要内容，查看哪些记忆正在淡化，也能找回归档或删除整条版本链
- **能查到出处**　在记忆详情看来源和修订，在召回实验室检查入选依据、排除原因和预计用量
- **开箱可用**　SQLite 保存数据，可复用 AstrBot 已配置的模型，无需另装数据库、本地推理引擎或前端环境

![云笺记忆概览，实际运行的演示数据页面](https://github.com/WhiteCloudOL/astrbot_plugin_yunjian_memory/raw/main/docs/images/overview.png)

截图使用虚构数据，更多页面见[操作指南](https://github.com/WhiteCloudOL/astrbot_plugin_yunjian_memory/blob/main/docs/WEBUI.md)

## 安装与试用

支持 QQ、WebChat、Telegram、Discord 等[适配器](https://github.com/WhiteCloudOL/astrbot_plugin_yunjian_memory/blob/main/metadata.yaml)转交的标准私聊和群聊消息。仅处理能确认发言者和来源会话的消息。QQ 昵称和头像适用于 aiocqhttp，编辑与重试对账依赖 WebChat 提供的活动轮次信息

1. 在 AstrBot 插件管理中上传插件 ZIP，或通过 [GitHub 仓库](https://github.com/WhiteCloudOL/astrbot_plugin_yunjian_memory) 安装，Docker 部署请持久化 `data` 目录
2. 打开 **扩展功能 → 云笺记忆 → 设置 → 记忆采集**，先确认采集对象和「候选文本去向」
3. 用 AstrBot 管理员账号私聊发送 `/云笺 记住 我喜欢喝无糖乌龙茶`，在同一人格下新开对话，试试 `/云笺 回忆 乌龙茶` 或直接问「我喜欢喝什么？」

**全量记忆默认开启，未唤醒的群消息也可能被采集**

- 只想采集进入聊天模型的消息，关闭「全量记忆」
- 只想采集指定群聊或私聊，打开「采集白名单」并选择完整会话标识，开启后空名单会停止自动采集
- 只想手动管理，关闭「自动采集」即可，手动记住和回忆仍可使用

三种预设始终遵守宿主启用状态、原有允许与拒绝名单、个人暂停和身份边界

## 哪些话会成为记忆

云笺按人物和事件整理对话。假设云在 12 月 17 日周四提到报告延期，有可靠的消息时间和时区时，可以记成 **云的报告截止日从 12 月 18 日延至 12 月 21 日，云计划 12 月 20 日写完**。计划会标明进度，后续确认完成才算完成

小林提到小周不吃辣时，记忆会注明消息来自小林、当事人是小周，并标为转述。小林平时不喝咖啡，偶尔为提神喝了一杯，长期偏好仍是平时不喝咖啡

「我喜欢玩桌游和 DIY，你喜欢什么」里，前半句是个人偏好，后半句在问对方。「我先看看程序崩溃前的输出」描述排障动作，不能据此推断当事人的情绪

比如小禾在群里发了几段游戏崩溃日志，阿远帮忙分析，中间穿插了几句周末出游的讨论。云笺可以把排障过程记成 **小禾在群里请阿远帮忙排查 Minecraft 服务器崩溃，阿远看过日志后给出了排查建议**。出游安排可以另记

默认按窗口整理。同一群聊对话中不同成员的发言和已送达的自身回复按时间排列，模型通读后按事件改写。单独的偏好与资料仍归本人。私聊、不同群聊、不同人格和不同对话分开处理。模型可能漏记或误判，分数仅供参考

| 预设 | 最多消息 | 最多字符 | 空闲等待 | 每窗最多写入 | 适合 |
| --- | ---: | ---: | ---: | ---: | --- |
| 轻量 | 100 条 | 8,000 | 2 小时 | 6 条 | 合并更多消息，减少请求 |
| 均衡（默认） | 50 条 | 6,000 | 1 小时 | 8 条 | 日常经历与长期资料 |
| 增强 | 30 条 | 4,000 | 30 分钟 | 10 条 | 更快整理进展，按需复核复杂问题 |

- **查看进度**　打开 **概览 → 运行状态 → 待整理窗口**。条数、字数、空闲时长任一达到阈值就安排提取。重启后继续处理。管理员可用 `/云笺 总结` 提前处理待整理消息，再用 `/云笺 总结 进度` 查看实际写入数
- **调整节奏**　在 **设置 → 记忆采集** 单独修改窗口和写入上限。三档默认都关闭「即时 LLM」。手动开启后，新消息逐条排队，可能增加调用次数
- **控制请求量**　在 **模型与资源预算** 调整队列容量、提取并发、请求间隔和每日上限。默认同时提取 1 个窗口，连续请求至少间隔 2 秒。配置向量模型后，三档都会在后台做向量化
- **直接保存**　使用「记住」命令即可原样固定指定内容，不占自动提取名额。模型不可用时已有记忆仍可本地检索

打开 **设置 → 记忆提示词** 可编辑和预览提取、摘要、召回复核、临时注入和四种记忆工具的提示词。设置名旁的 **↺** 恢复该项默认值，撤销可回到上次保存的值，检查并保存后才会生效

## 常用命令

**所有聊天命令仅限 AstrBot 管理员**，包括帮助、状态和别名。可在 **设置 → 记忆范围与隐私 → 管理员聊天命令** 关闭，关闭后所有人发送命令均无回复。普通对话的采集与召回、Agent 工具和管理页仍按各自的设置运行

| 私聊中发送 | 作用 |
| --- | --- |
| `/云笺 帮助`、`/云笺 状态` | 查看分组示例，检查当前会话的采集、入库和召回方式 |
| `/云笺 记住 我周末通常去游泳` | 保存一条明确的个人陈述并固定 |
| `/云笺 我的记忆`、`/云笺 回忆 游泳` | 列出近期记录或主动回忆 |
| `/云笺 忘记 游泳` | 预览当前人格下的匹配数量，确认后删除 |
| `/云笺 暂停`、`/云笺 恢复` | 暂停或恢复本账号的采集和回忆 |
| `/云笺 清空` | 确认后清空本账号在当前机器人下所有人格的记录 |

也可用 `/yj` 或 `/yunjian`，命令前缀跟随宿主设置。完整命令和验证步骤见[快速开始](https://github.com/WhiteCloudOL/astrbot_plugin_yunjian_memory/blob/main/docs/QUICK_START.md)

## 隐私与数据

- **默认检索范围** 可随时切换，立即作用于已有和新增的普通记忆，保留正文、归属与向量。「会话」按 AstrBot 来源会话标识检索，同一群聊或私聊新开对话仍能回忆。「用户」限定当前账号，可以跨群和人格
- **记忆管理 → [人格绑定](https://github.com/WhiteCloudOL/astrbot_plugin_yunjian_memory/raw/main/docs/images/personas.png)** 适合换用其他人格或删除后重建。同一条宿主人格记录改名后，云笺会自动沿用原记忆。手动绑定涉及该人格下全部用户和会话，已有数据分别保留
- **记忆管理 → [清理记忆](https://github.com/WhiteCloudOL/astrbot_plugin_yunjian_memory/raw/main/docs/images/cleanup.png)** 可以按用户、人格或来源会话筛选。请在预览里核对实际标识和数量，再确认永久删除
- **跨用户与跨群查询** 默认受限。要让指定用户共享同一人格的回忆，在 **设置 → 记忆范围与隐私** 保留「同人格跨会话」，把发起查询者的用户 ID 加入共享查询白名单。也可切换黑名单或关闭限制。获准的用户能在群聊中回忆其他用户的私聊内容，详见[范围与权限](https://github.com/WhiteCloudOL/astrbot_plugin_yunjian_memory/blob/main/docs/SCOPE_AND_PRIVACY.md)
- 其他插件可通过 [Python 接口](https://github.com/WhiteCloudOL/astrbot_plugin_yunjian_memory/blob/main/docs/API.md#插件间查询) 按精确来源 ID 查询摘要。该接口独立于聊天工具，只跳过共享查询名单
- 默认采集当前对话中确认发出的自身文字回复，作为独立说话方参与归纳。可关闭「记忆自身回复」。未发出的草稿、语音及无法确认完整发送的片段会跳过
- 自动整理只保存提炼后的记忆和来源信息。处理完成即清空消息正文，待处理或可重试消息默认暂存 7 天。消息标识默认保留 60 天，最多 50,000 条
- aiocqhttp 在管理页优先显示群名片、QQ 昵称和群名，身份始终使用原始 ID。查看头像时浏览器会向 QQ 头像服务发送相应号码
- 数据库保存在插件数据目录，备份默认每 24 小时创建并保留 7 天，另受容量限制。删除不会改写已有备份，插件恢复时会重放当前库的删除记录，详见[备份恢复](https://github.com/WhiteCloudOL/astrbot_plugin_yunjian_memory/blob/main/docs/BACKUP_AND_RESTORE.md)

默认可将清洗后的候选片段交给提取模型或对应会话模型。向量、重排和复核按配置调用，入选记忆随本轮请求交给聊天模型。聊天召回共用 **2 秒** 预算，后台每次模型请求默认最多 **60 秒**，均可在[配置与模型](https://github.com/WhiteCloudOL/astrbot_plugin_yunjian_memory/blob/main/docs/CONFIGURATION.md)中调整

## 常见问题

**刚聊过，为什么还搜不到？**

到 **概览 → 待整理窗口** 查看积累进度，再到 **设置 → 维护与备份** 查看任务和写入结果。「已收集」只表示候选已保存。若持续等待，请检查自动模型处理、提取模型、每日上限及失败任务

**提取失败后怎么重试**

在 **设置 → 模型与资源预算** 调整自动重试次数，默认首次失败后再试 2 次。达到上限后，在 **设置 → 维护与备份 → 后台任务** 查看失败原因，确认设置后可在消息暂存期内单独重试，详见[排障说明](https://github.com/WhiteCloudOL/astrbot_plugin_yunjian_memory/blob/main/docs/TROUBLESHOOTING.md)

**怎么查看日志？**

在 AstrBot 日志中筛选 `YunJian write` 和 `YunJian recall`，INFO 默认显示写入和召回结果。到 **设置 → 记忆采集 → 记忆日志详细程度** 调整详情。在宿主插件管理里把云笺的日志级别调到 DEBUG，可在 **数据与日志 → 日志** 查看排队和跳过原因。筛选 `YunJian model` 查看模型调用，终端和文件还受全局级别限制

**没有向量或重排模型也能用吗？**

可以，先用关键词、时间、人物与结构化事实查找，需要跨措辞检索时再配置向量模型

**每轮会把全部记忆发出去吗？**

每轮按问题分配预算，默认上限为 1,200 个估算 Token，寒暄时可以不注入。重要信息可在记忆管理中核对

**用量页的两个命中率有什么区别？**

用量页只统计云笺自身的模型请求，另外列出记忆注入估算。供应商输入缓存按已报告的命中与未命中 Token 计算，本地检索缓存按插件检查次数计算。主聊天和其他插件不计入用量

[排障](https://github.com/WhiteCloudOL/astrbot_plugin_yunjian_memory/blob/main/docs/TROUBLESHOOTING.md) · [实测与局限](https://github.com/WhiteCloudOL/astrbot_plugin_yunjian_memory/blob/main/docs/BENCHMARKS.md) · [架构](https://github.com/WhiteCloudOL/astrbot_plugin_yunjian_memory/blob/main/docs/ARCHITECTURE.md) · [研究依据](https://github.com/WhiteCloudOL/astrbot_plugin_yunjian_memory/blob/main/docs/RESEARCH.md) · [开发与复现](https://github.com/WhiteCloudOL/astrbot_plugin_yunjian_memory/blob/main/docs/DEVELOPMENT.md)

[GNU AGPL 第 3 版](LICENSE) · [对应源码](https://github.com/WhiteCloudOL/astrbot_plugin_yunjian_memory) · [第三方许可](https://github.com/WhiteCloudOL/astrbot_plugin_yunjian_memory/blob/main/docs/DEPENDENCIES.md)
