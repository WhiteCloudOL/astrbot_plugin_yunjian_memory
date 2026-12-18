<div align="center">
  <img src="logo.png" alt="云笺记忆" width="112" height="112">
  <h1>云笺记忆 · YunJian Memory</h1>
  <p>记住值得留下的细节，在合适的时候想起。</p>
  <p>AstrBot 4.30.5 至 5.0 之前 · Python 3.12+ · AGPL-3.0-only</p>
</div>

「之前说的课表项目，后来用的什么数据库？」即使新开了对话，云笺也能在同一人格、同一账号的授权范围内查找线索。它把相关资料临时交给这一轮对话，保留事实的出处和修订记录。没有合适线索时可以不注入。

- **随时纠正**　偏好、姓名、计划都有时间信息。改口前的记录可追溯，已失效的偏好默认不参与当前推荐。
- **适时淡忘**　按类别和间隔调整活跃度。可固定重要内容、找回归档，也可删除整条版本链。
- **看得见的依据**　在管理页检查原文、人物和关系。用召回实验室查看哪些证据入选、哪些被排除、预计占用多少 Token。
- **可离线使用**　SQLite 保存数据。无需额外数据库、端口、前端构建或本地模型引擎。可选用 AstrBot 已配置的模型。

![云笺记忆概览，实际运行的演示数据页面](https://github.com/WhiteCloudOL/astrbot_plugin_yunjian_memory/raw/main/docs/images/overview.png)

截图来自运行中的页面，内容为虚构示例。更多页面见 [操作指南](https://github.com/WhiteCloudOL/astrbot_plugin_yunjian_memory/blob/main/docs/WEBUI.md)。

## 安装与试用

1. 在 AstrBot 管理面板打开插件管理，通过仓库地址安装 [astrbot_plugin_yunjian_memory](https://github.com/WhiteCloudOL/astrbot_plugin_yunjian_memory)，也可上传插件 ZIP。若为 Docker，请持久化 AstrBot 的 `data` 目录。
2. 使用管理员账号打开 **扩展功能 → 云笺记忆**。先保留均衡预设。想要语义检索时，在设置中选择 AstrBot 的 Embedding 实例，保存后等待索引就绪。
3. 在私聊发送 `/云笺 记住 我喜欢喝无糖乌龙茶`。新开同一人格的对话，发送 `/云笺 回忆 乌龙茶` 或直接问「我喜欢喝什么？」。前者直接显示检索结果，后者由聊天模型组织回答。

**模型与费用**　未选向量模型时使用本地检索。批量提取默认允许复用本轮聊天模型，关闭「批量使用提取模型」对应的 `use_llm` 可只用规则。重排和额外模型校验默认关闭。每次模型请求默认等待最多 **60 秒**，可调整为 **30–300 秒**。预设不会覆盖这个值。详见 [配置与模型](https://github.com/WhiteCloudOL/astrbot_plugin_yunjian_memory/blob/main/docs/CONFIGURATION.md)。

## 常用命令

| 私聊中发送 | 作用 |
| --- | --- |
| `/云笺 帮助`、`/云笺 状态` | 看用法、检查账号是否启用 |
| `/云笺 记住 我周末通常去游泳` | 保存一条明确的个人陈述并固定 |
| `/云笺 我的记忆`、`/云笺 回忆 游泳` | 列出近期记录或主动回忆 |
| `/云笺 忘记 游泳` | 预览当前人格下的匹配数量，确认后删除 |
| `/云笺 暂停`、`/云笺 恢复` | 暂停或恢复本账号的采集和回忆 |
| `/云笺 清空` | 确认后清空本账号在当前机器人下所有人格的记录 |

也可以使用 `/yj` 或 `/yunjian`。命令前缀随宿主设置。管理员命令和验证步骤见 [快速开始](https://github.com/WhiteCloudOL/astrbot_plugin_yunjian_memory/blob/main/docs/QUICK_START.md)。

## 隐私与数据

默认隔离平台、适配器、机器人及其配置、用户、人格和群。私聊内容默认不会进入群聊。管理员可管理全库，慎开跨账号共享。原文默认保存 60 天、上限 50,000 条，备份默认每 24 小时创建并保留 7 天，另有容量上限。删除不会改写已有备份，使用本插件恢复时会重放当前库的删除记录。

数据库位于宿主插件数据目录。选择在线模型后，相应文本会发送到该服务。即使只用规则检索，入选证据也会随聊天请求交给当前聊天模型。请先了解 [权限边界](https://github.com/WhiteCloudOL/astrbot_plugin_yunjian_memory/blob/main/docs/SCOPE_AND_PRIVACY.md) 和 [备份恢复](https://github.com/WhiteCloudOL/astrbot_plugin_yunjian_memory/blob/main/docs/BACKUP_AND_RESTORE.md)。

## 常见问题

**为什么刚聊过却搜不到？** 云笺从触发聊天模型请求的本人发言中提取证据。明确的状态、情绪和重要变化可提前交给后台。均衡预设中，普通陈述累计 8 条、1,800 字符或空闲 15 分钟后处理。单纯问候、提问和转述会被过滤。想立即固定一条内容可以说「请记住……」。

**怎么查看记忆日志？** 在 AstrBot 日志中筛选 `YunJian write` 或 `YunJian recall`。默认 INFO 显示写入及召回结果。到 **设置 → 记忆采集 → 记忆日志详细程度** 调整。在 AstrBot 插件管理里把云笺的日志级别调到 DEBUG，即可在 **数据与日志 → 日志** 查看排队进度和跳过原因。筛选 `YunJian model` 可查看模型调用，终端和文件还受全局级别限制。

**没有重排或向量模型能用吗？** 可以。先试关键词、时间、人物与结构化事实。需要跨措辞查找时再配置向量模型。

**为什么不把所有记忆都交给聊天模型？** 每轮按问题分配预算。默认上限为 1,200 个估算 Token，寒暄可以是零。最终回答仍可能有误，重要信息请查原文。

[排障](https://github.com/WhiteCloudOL/astrbot_plugin_yunjian_memory/blob/main/docs/TROUBLESHOOTING.md) · [实测与局限](https://github.com/WhiteCloudOL/astrbot_plugin_yunjian_memory/blob/main/docs/BENCHMARKS.md) · [架构](https://github.com/WhiteCloudOL/astrbot_plugin_yunjian_memory/blob/main/docs/ARCHITECTURE.md) · [研究依据](https://github.com/WhiteCloudOL/astrbot_plugin_yunjian_memory/blob/main/docs/RESEARCH.md) · [开发与复现](https://github.com/WhiteCloudOL/astrbot_plugin_yunjian_memory/blob/main/docs/DEVELOPMENT.md)

清蒸云鸭 · [GNU AGPL 第 3 版，仅此版本](LICENSE) · [对应源码](https://github.com/WhiteCloudOL/astrbot_plugin_yunjian_memory) · [第三方许可](https://github.com/WhiteCloudOL/astrbot_plugin_yunjian_memory/blob/main/docs/DEPENDENCIES.md)
