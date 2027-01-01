<div align="center">
  <img src="README.webp" alt="云笺记忆 · Yunjian — 记住聊过的细节，下次接着聊">
  <h1>云笺记忆 · Yunjian</h1>
  <p>让 AstrBot 里的角色记住聊过的细节，下次接着聊</p>
  <h3 align="center">🐧 QQ 交流群　<code>637174573</code></h3>
  <p>
    <a href="https://github.com/WhiteCloudOL/astrbot_plugin_yunjian_memory/releases/latest">
      <img src="https://img.shields.io/github/v/release/WhiteCloudOL/astrbot_plugin_yunjian_memory?label=Release&color=7c9885&style=flat-square" alt="Release">
    </a>
    <img src="https://img.shields.io/badge/AstrBot-4.30.0%2B-5c7c89?style=flat-square" alt="AstrBot 4.30.0+">
    <img src="https://img.shields.io/badge/Python-3.12%2B-4a6fa5?style=flat-square" alt="Python 3.12+">
    <a href="LICENSE">
      <img src="https://img.shields.io/badge/License-AGPL%203.0-8d7b68?style=flat-square" alt="License AGPL 3.0">
    </a>
  </p>
  <p>
    <a href="https://github.com/WhiteCloudOL/astrbot_plugin_yunjian_memory/releases/latest">下载安装包</a> ·
    <a href="docs/QUICK_START.md">快速开始</a> ·
    <a href="docs/WEBUI.md">浏览界面</a> ·
    <a href="docs/zh/webui.md">控制台指南</a> ·
    <a href="docs/en/webui.md">English</a>
  </p>
</div>

> **你**　下午茶喝点什么好？\
> **小栖**　还是无糖乌龙茶？你上周说下午想少喝点咖啡。\
> **你**　那我明早的拿铁呢？\
> **小栖**　早上那杯拿铁，你可没说要戒呀。

云笺把你和角色聊过的经历、偏好和约定整理成可回看的记忆。下次聊到相关话题时，它会挑出合适的线索交给 AstrBot 的聊天模型，让对话自然衔接。

- **分得清谁说过什么**　区分本人的表达与旁人的转述，偏好变化后也能回看前后记录。
- **找得到共同经历**　按角色、好友、群聊或时间筛选，顺着人物关系定位当时的记忆与来源。
- **记多久由你决定**　支持固定珍贵回忆、按类型设置保留期，提前查看哪些记忆会淡化、休眠或到期清理。

### 设计初衷

<img align="right" src="docs/images/memory-catgirl.webp" width="96" alt="云笺抱着装满纸星星的记忆瓶">

最初做云笺，是希望哪怕隔了很久、换了会话，我和角色也能 **接着上次的话题聊下去**。我尤其在意那些随口提过的小细节——比如「下午少喝咖啡」里的「下午」，要是漏掉了，第二天早上那杯拿铁可就冤枉了。

我也希望云笺能和 [云栖](https://github.com/WhiteCloudOL/astrbot_plugin_yunqi) 一起，记住 **你们共同经历的事**。你推荐了海盐蓝，小栖后来真的用它烧了只碗；过些日子再问「还记得咱们一起挑的釉色吗？」她就能接上——「海盐蓝呀，碗沿还烧出了星斑呢！」

![记忆管理中的按角色筛选、搜索和记忆列表](docs/images/by-role.webp)

[安装](#首次使用) · [预设](#选择记忆策略) · [采集](#哪些消息会被记住) · [按角色](#按角色查看和整理) · [联动插件](#联动插件) · [命令](#常用命令) · [排障](#常见问题) · [参考与致谢](#参考与致谢) · [许可协议](#许可协议)

## 首次使用

运行环境要求 **AstrBot 4.30.0+** 与 **Python 3.12+**。支持 QQ、WebChat、Telegram、Discord 等[常用平台](metadata.yaml)。插件内置控制台，数据保存在本地 SQLite，可直接使用 AstrBot 已配置的模型。

1. 在 AstrBot 的 **插件 → 本地安装** 上传 [ZIP 安装包](https://github.com/WhiteCloudOL/astrbot_plugin_yunjian_memory/releases/latest)。使用 Docker 部署时，记得持久化 `data` 目录。
2. 打开 **扩展功能 → 云笺记忆 → 设置 → 配置向导**，选择预设与提取模型，确认采集对象与检索范围。
3. **联动与用量** 可按需跳过；在最后一步核对 **候选文本去向**，有改动时点击 **检查并保存 → 确认保存**。
4. 用管理员账号私聊发送 `/云笺 记住 我喜欢喝无糖乌龙茶`，再到 **记忆管理** 搜索「乌龙茶」，确认内容和来源。
5. 用同一账号和人格新开对话，试试 `/云笺 回忆 乌龙茶`，或直接问「我平时喜欢喝什么？」

云笺默认开启 **全量记忆**，未唤醒机器人的群消息也会按窗口进入整理队列。如果只想记录特定会话，可以先调整[采集范围](#哪些消息会被记住)。

<details>
<summary>查看向导、设置确认与概览页面</summary>

![策略与模型](docs/images/guide.webp)
![确认设置与候选文本去向](docs/images/guide-review.webp)
![新增、召回趋势与运行状态](docs/images/overview.webp)

向导和参数页共用同一份草稿，随时可以从 **设置 → 配置向导** 重新进入。升级版本时无需重新导入已有记忆。

</details>

## 选择记忆策略

云笺默认把连续对话合并成一个窗口再统一整理。达到消息数、字符数、空闲等待或最长时限中的任一条件，就会排队处理。

| 策略 | 每窗上限 | 空闲等待 | 每窗最多写入 | 每轮注入上限 |
| --- | --- | --- | --- | --- |
| 轻量 | 100 条 / 8,000 字符 | 2 小时 | 6 条 | 1,024 Token |
| 均衡（默认） | 50 条 / 6,000 字符 | 1 小时 | 8 条 | 2,048 Token |
| 增强 | 30 条 / 4,000 字符 | 30 分钟 | 10 条 | 4,096 Token |

- **轻量**：适合消息量大、希望节省模型请求的群聊。
- **均衡**：适合日常聊天；轻量和均衡均支持本地全文、属性与语义向量混合检索。
- **增强**：整理新进展更快，复杂回顾可按需叠加结果重排与模型复核。

应用预设后会自动开启 **全量记忆**，关闭 **即时 LLM** 与 **采集白名单**（原有名单会保留）。只想调整检索方式，可在 **设置 → 召回与上下文 → 检索策略** 中单独修改。

[对照全部参数](docs/CONFIGURATION.md) · [设置向量模型](docs/EMBEDDING.md) · [控制用量](docs/TOKEN_OPTIMIZATION.md)

## 哪些消息会被记住

在 **设置 → 记忆采集** 中决定哪些消息交给云笺处理。采集后的对话会由模型整理，将同一件事的过程与结果尽量归并在一起。

| 记录方式 | 设置方法 |
| --- | --- |
| 只记录进入对话模型的消息 | 关闭 **全量记忆** |
| 只记录指定私聊或群聊 | 开启 **采集白名单** 并填入完整会话标识 |
| 仅手动写入 | 关闭 **自动采集**（仍可用记住和回忆命令） |
| 立即整理当前对话 | 管理员发送 `/云笺 总结`，用 `/云笺 总结 进度` 查看结果 |

### 一段对话会被怎样整理？

> **阿澈**　小满不吃辣。上次那家面馆有清汤的。\
> **小满**　我最近能吃一点点辣了，微辣就行。\
> **阿澈**　那周六去试试？\
> **小满**　我先看看排班。

理想情况下，云笺会区分阿澈的转述与小满本人的新偏好，并且把「周六去面馆」保留为尚未敲定的计划，不会误记成已经去过。

如果发现自动整理有漏记或偏差，打开 **记忆详情 → 来源与会话** 核对发言人和时间，或展开 **历史版本** 查看变动，也可以直接手动编辑。

## 按角色查看和整理

在 **记忆管理** 搜索框下点击 **按角色**，即可筛选小栖或小森等角色，也可以直接输入人格 ID；选择 **全部角色** 恢复完整列表。

这里的筛选只影响页面视图。聊天时角色能想起哪些内容，由 **设置 → 记忆范围与联动 → 默认检索范围** 决定：

| 检索范围 | 适用场景 |
| --- | --- |
| **人格**（默认） | 同一人格可跨用户、群聊与会话回顾经历 |
| **会话** | 每个群或私聊各自独立，新开对话仍能延续上下文 |
| **用户** | 同一人格下，按当前账号跨群和会话查找本人的记忆 |

三种范围均支持本群公共记忆。切换范围会同步作用于已有普通记忆，原文与归属不变。[范围与分享规则](docs/SCOPE_AND_PRIVACY.md)

### 常用功能入口

随时按 `Ctrl+K` 搜索角色、记忆或设置项；手机端点击 **更多** 打开其他页面。

| 想做的事 | 页面入口 |
| --- | --- |
| 查看今天新增了多少记忆、还有多少待整理 | **概览**，展开[待整理窗口](docs/images/windows.webp) |
| 回顾小栖这周记住了什么 | **记忆管理**，选角色和日期后切到时间线 |
| 查看两个人在哪些群一起聊过 | [人物](docs/images/people.webp) 看共同经历，[图谱](docs/images/graph.webp) 点连线看来源 |
| 了解这句话为什么会想起那件事 | [召回实验室](docs/images/lab.webp) 对比检索策略、入选依据与预计用量 |
| 查看哪些记忆快被淡忘 | [生命周期](docs/images/lifecycle-dark.webp) 查看活跃度、固定保护和到期时间 |
| 查看模型调用次数与 Token 消耗 | [用量](docs/images/usage-dark.webp) 查看统计与缓存命中 |
| 修改提示词、管理备份 | **设置** 中预览[记忆提示词](docs/images/prompts.webp)，或前往[维护与备份](docs/BACKUP_AND_RESTORE.md) |

<details>
<summary>查看记忆详情、人物图谱与召回实验室</summary>

![记忆正文、重要度、来源与遗忘曲线](docs/images/detail.webp)
![人物、群聊与共同经历](docs/images/graph.webp)
![对比一条问题的召回结果](docs/images/lab.webp)

</details>

## 联动插件

云笺本身即可独立运行。如果想让角色主动聊起上次的约定，或记住自己做过的日常小事，可以在同一个 AstrBot 中搭配云栖：

| 插件 | 联动效果 | 配置指南 |
| --- | --- | --- |
| [云栖](https://github.com/WhiteCloudOL/astrbot_plugin_yunqi) | 发起聊天时可参考过往经历与约定，也能同步角色完成的活动和作品 | [记忆范围与同步](docs/zh/webui.md#独立使用与云栖联动) |

### 搭配云栖使用

1. **确认连接**　启用两个插件后，打开云栖 **设置 → 云笺记忆** 查看连接状态（默认自动联动）。
2. **同步日常**　按需开启 **同步角色生活事实**，让云笺记下已完成的活动、适合分享的作品与关联活动。日记原文会保留在云栖。
3. **回看经历**　打开云笺 **记忆管理 → [角色生活事实](docs/images/role-facts.webp)**，选中角色即可按关键词查找活动或作品。

如果已配置联动白名单，只需在云笺配置向导的 **联动与用量** 中点击 **加入云栖** 并保存，原有名单会保留。

## 常用命令

聊天命令限 AstrBot 管理员使用（也支持 `/yj` 或 `/yunjian` 前缀）。普通用户的对话采集与召回仍按各自设置运行。

| 在私聊发送 | 作用 |
| --- | --- |
| `/云笺 帮助` / `/云笺 状态` | 查看用法与当前会话状态 |
| `/云笺 记住 我周末通常去游泳` | 保存并固定一条明确的陈述 |
| `/云笺 我的记忆` / `/云笺 回忆 游泳` | 查看近期记录或搜索关键词 |
| `/云笺 忘记 游泳` | 预览当前人格下的匹配数量，确认后删除 |
| `/云笺 暂停` / `/云笺 恢复` | 暂停或恢复本账号的采集与回忆 |

更多命令与验证方式请参阅 [快速开始](docs/QUICK_START.md)。

## 常见问题

<details>
<summary>刚聊过的事，为什么暂时还搜不到？</summary>

可以先看 **概览 → 待整理窗口**，消息可能还在等待窗口合并。如果长时间没有进展，到 **设置 → 维护与备份 → 后台任务** 查看具体原因，确认提取模型、每日额度和自动处理开关均正常。

如果记忆已经入库但聊天时没有提及，可以打开 **召回实验室**，使用相同身份和问题查看候选被过滤的原因。

</details>

<details>
<summary>没有向量模型也能用吗？每次会带上全部记忆吗？</summary>

可以，未配置向量模型时仍可使用本地关键词检索；自动整理则需要聊天模型（提取模型留空时默认跟随会话模型）。

每轮对话只会注入精选后的少量记忆，并与工具输出共享 Token 预算；遇到简单寒暄时也可以不注入。

</details>

<details>
<summary>哪些内容会发给模型？数据保存在哪里？</summary>

提取模型仅接收清洗后的候选消息、发言者 ID、时间、群号及回复/提及关系；向量、重排与复核按配置调用。你可以在设置中随时查看 **候选文本去向**。

所有数据保存在插件本地数据目录。消息处理完成后会清空暂存正文，未处理的暂存消息默认保留 7 天。自动备份默认每 24 小时执行一次、保留 7 天，并受容量上限保护。

[数据保留与恢复](docs/BACKUP_AND_RESTORE.md) · [记忆结构](docs/MEMORY_MODEL.md)

</details>

<details>
<summary>换了人格或改了名字，原来的记忆怎么办？</summary>

如果是同一条 AstrBot 人格记录改名，原有记忆会自动沿用。若更换了其他人格或删除后重建，前往 **记忆管理 → 人格绑定** 核对来源、目标及影响范围后再执行迁移。

</details>

## 参考与致谢

感谢 [AstrBot](https://github.com/AstrBotDevs/AstrBot) 提供人设、会话、模型和插件页面接口，让云笺能在聊天中记下点滴，也让你随时打开控制台，回看和整理这些记忆。

从判断一句话值不值得记住，到分清哪些偏好已经改变，以下开源项目和研究给了我不少启发。

| 项目 | 启发方向 |
| --- | --- |
| [我会牢牢记住你](https://github.com/menglimi/astrbot_plugin_memory_companion) · menglimi | 整理人物档案，判断哪些经历值得长期保留 |
| [Mem0](https://github.com/mem0ai/mem0) | 合并重复信息，保留记忆的修订记录 |
| [Graphiti](https://github.com/getzep/graphiti) | 按事情发生的时间梳理变化，区分过去和现在的偏好 |
| [Hindsight](https://github.com/hindsightai/hindsight) | 记录谁在何时经历了什么，避免中断后重复写入 |
| [SimpleMem](https://github.com/aiming-lab/SimpleMem) | 把多人对话整理成事件，保留便于日后查找的线索 |
| [LongMemEval](https://github.com/xiaowu0162/LongMemEval) | 检验跨会话回忆、时间判断，以及线索不足时能否坦言不确定 |

[设计与研究依据](docs/RESEARCH.md) · [写入、修订与遗忘](docs/RESEARCH_WRITING.md) · [检索与上下文](docs/RESEARCH_RETRIEVAL.md)

## 许可协议

云笺记忆采用 **AGPL 3.0**（GNU Affero General Public License v3.0）开源。

[协议全文](LICENSE) · [项目源码](https://github.com/WhiteCloudOL/astrbot_plugin_yunjian_memory) · [第三方许可](docs/DEPENDENCIES.md)

---

[操作指南](docs/zh/webui.md) · [排障](docs/TROUBLESHOOTING.md) · [更新日志](CHANGELOG.md) · [插件接口](docs/API.md) · [开发说明](docs/DEVELOPMENT.md)
