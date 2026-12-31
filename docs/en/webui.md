# YunJian Memory dashboard

[Page gallery](../WEBUI.md) · [中文指南](../zh/webui.md) · [API reference](../API.md)

Sign in to AstrBot as an administrator. Open **Extensions → 云笺记忆**. Expand the plugin name first if the sidebar groups extensions. The interface ships with the plugin. Click the logo to return home. The top right controls refresh data, switch between light and dark themes, or follow the host theme (**跟随宿主**).

On a [phone](../images/mobile.webp), **概览**, **记忆管理** and **设置** stay visible. Find the other pages under **更多**. After you choose one, its name replaces **更多**.

Use the arrow keys to navigate a dropdown, Enter to accept and Esc to close it. Long menus support search. Overview, Memories and Maintenance refresh as needed while visible. A graph refresh preserves the selected node, path and zoom when the data is unchanged.

[Quick search](#quick-search--快速查找) · [Memories](#memories--记忆管理) · [People](#people--人物) · [Graph](#graph--图谱) · [Recall lab](#recall-lab--召回实验室) · [Setup](#setup-assistant--配置向导) · [Yunqi](#standalone-use-and-yunqi-integration)

## First use and upgrades

- **First memory.** The [welcome card](../images/welcome.webp) points to model, capture or quota settings while the library is empty. Click **新建记忆**. When chat commands are enabled, you can also send `/云笺 记住 我喜欢喝无糖乌龙茶` in an administrator’s private chat. Search for 乌龙茶 to verify the record.
- **Automatic capture.** Choose an AstrBot chat model and open **概览 → 配置向导**. In the final step or in **设置 → 记忆采集**, check **候选文本去向** to see which models receive candidate text. Full capture includes eligible group messages even when nobody addresses the bot. Enable the capture allowlist and add complete session IDs to restrict it. An empty enabled list stops automatic capture.
- **Upgrade.** Use **设置 → 维护与备份 → 立即备份** to back up the database, then **参数设置 → 导出配置** to export the settings. An in-place upgrade reuses the library and valid settings. You can skip imports and preset selection. Prompts matching known earlier defaults follow the new wording. Custom text stays intact.

## Quick search · 快速查找

Click the magnifying glass or press `Ctrl+K` (`⌘K` on macOS). Use the arrow keys, Enter and Esc.

| Find | Select |
| --- | --- |
| A persona by name or storage ID | **按角色查看记忆** or **角色** with the ID |
| An event by keyword | **搜索记忆** for local search |
| A setting | The result with its category name |
| Setup assistant | Search for **向导** and select **配置向导** |
| Jobs and backups | **维护与备份** |

Shortcuts start a fresh query. To combine a persona with a keyword, set both in **记忆管理**.

## Overview · 概览

Check **待整理窗口** for pending messages, participants and the next trigger. Open the status ring for all records or select a state to filter the list. Choose 7 or 14 days to inspect the trend. Overview totals use server dates. Details use browser time.

Use **测试召回** to open the lab and test what the bot could recall for a given identity.

With episode summaries enabled, messages from the same group conversation may share a capture window. Separate source sessions and conversation IDs create separate windows. When new memories arrive, local lists can refresh automatically. Existing selections and semantic results stay in place.

Expand **模型与任务 → 模型状态** to inspect extraction, embedding, reranking and verification providers. A configured provider can still fail due to network issues or quota limits. Local keyword search remains available while an index rebuilds.

## Memories · 记忆管理

1. Select a persona in [**按角色**](../images/by-role.webp) below the search bar. The arrow offers more personas and accepts an ID. **全部角色** clears the filter. New records and role facts start with the selected persona.
2. Enter a keyword. Use **筛选** to refine by user, group, session, type, state or date. Click **应用筛选**. Dates include both local endpoints. Local lists support sorting by update time, creation time, event time or importance. **时间线** groups local results by event date. Choose 10, 20, 50 or 100 entries per page.
3. Open [details](../images/detail.webp). Check the speaker, subject and plan status. Expand **来源与会话** for sources and participants or **历史版本** for revisions.

**Semantic search** (语义搜索) requires **搜索** and confirmation. Pending filters keep the previous results visible. Search and pagination may incur embedding charges. Results use relevance order. Editing or pressing **停止等待** returns to local search. Submitted requests may still be billed.

### Read the evidence

- **Reported facts.** If Xiaolin says that Xiaozhou avoids spicy food, Xiaolin is the speaker (**发言者**) and Xiaozhou is the subject (**当事人**). Check whether Xiaozhou confirmed this before treating it as a personal preference.
- **Plans.** Compare the current status, message time, event date and deadline. A planned date alone cannot establish that an event took place.
- **Shared events.** Use **来源与会话** to check each participant, the name used at the time and the timestamp. The drawer also shows validity, confidence, a decay estimate and the most recent recall reason.
- **Edited events.** A revised event summary keeps verified speaker links. A window note marked **窗口记忆 · 已修订** only identifies the conversation window. It cannot establish who said a particular line.

### Create, edit and remove

| Action | Check before saving |
| --- | --- |
| **新建记忆** | New memories follow the current default scope. Select a recent conversation or enter stable IDs. Groups need a group ID. Session scope requires the source session ID. The conversation ID is optional |
| **编辑** | Up to 2,000 characters. Ownership stays fixed. Confirm scope changes. Reopen the record if the version has changed |
| **实体与关系** | A text edit preserves all links, even if a merge created more than 24. An edited link list can contain up to 24 entries. **恢复原关联** restores the original oversized list |
| **固定** | Pin records to prevent decay and scheduled deletion. Relevance and token budgets still apply |
| **执行** | Select rows on one page for batch actions. Merge requires matching ownership, attribution and scope. The first record is the target |
| **彻底删除** | Deleting any revision permanently removes the entire version chain. For 10 or more selected items, enter **删除** |

**Before merging**, verify that the source identity, source session, speaker, participants and audience match. For reported facts the subject name must also match. Check the proposed text. Changing pages or filters clears the selection.

### Persona binding, cleanup and transfers

**按角色** filters the list. To change what the bot can recall, use **设置 → 记忆范围与联动 → 默认检索范围**.

| Scope | Ordinary memories available in chat |
| --- | --- |
| 人格 · Persona | Across users, groups and private chats under the same persona |
| 会话 · Session | Within the same AstrBot source session, including new conversations |
| 用户 · User | The same user across sessions and groups under this persona |

Group-public records remain available in their own group. Explicit restrictions still apply.

- [**人格绑定**](../images/personas.webp). A rename follows the same AstrBot record. For a recreated persona, choose the original memory source and current target. Review the versions, pending messages, profiles and role facts for all users and conversations.
  - Confirm that the target's old history will remain separate as **未绑定**, even if it contains only role facts.
  - Only the original host persona can resume its role facts. Moving chat memories to another persona keeps the original character's experiences separate.

If another window changes a selected memory or profile, refresh and review the new values before saving. A version conflict cancels the entire batch.
- [**清理记忆**](../images/cleanup.webp). Choose at least a user, persona or source session. You can narrow the selection by platform, adapter and bot. Click **预览清理范围** and verify IDs, memories, pending messages and profile counts. Preview again after changing filters. Enter **清理** to delete permanently.
- **导出** downloads a JSON or JSONL selection or filtered results up to 64 MiB. Select semantic results explicitly. **导入** accepts 1–100 records up to 1 MiB as new entries. Preview skips invalid or superseded rows and rows with no state. Check the identity and scope. Use database backups to restore original IDs, versions and evidence.

## People · 人物

Choose a persona and search by name, alias or user ID. Switch between cards (**卡片**) and list (**列表**). Open **详细资料** to verify the account. QQ names and avatars help identify rows. The browser requests avatars from QQ.

Use **相关记忆** to browse the timeline, preferences, shared experiences or relationships. Each category starts with up to 24 matches. **再显示** expands the list. **全部** opens older results. **模拟召回** and **为此人添加记忆** reuse the identity. Use **编辑档案** to correct names and aliases. Only link private accounts after verifying they belong to the same person.

Multiple verified participants can open the same shared event from their profiles. To trace one, use **关联记忆 → 查看关系图谱** from a current memory.

## Graph · 图谱

Search by person, group ID, project or memory. Use **范围与数量** to set scope and node limits, then click **应用**. The graph starts at 80 nodes and supports limits from 30 to 250. **只看人物与群聊** hides other node types.

Select a starting point in **节点索引**, then use **展开关联** to load nearby records or **查看路径** to choose a destination. Inspect the evidence in **直接关联**.

| Edge | Evidence |
| --- | --- |
| Solid blue · 共同事件 | Two people contributed to the same event |
| Solid green · 群内记录 | A record connects a person to a group |
| Dashed green · 跨群参与 | The same account has records in two groups. Clear the group filter before exploring both |

Counts and shortest paths cover the loaded graph. **关联依据** lists up to three sources or shared participants. Expand the scope if a path seems to be missing.

Drag a node to move it or the background to pan. Zoom with the wheel, pinch gestures or the plus and minus controls. With focus on the graph, use the arrow keys, plus, minus or Home.

## Recall lab · 召回实验室

1. Choose a conversation and enter a simulated question. **时间范围与近期对话** accepts dates and the last four messages, up to 256 characters per line.
2. The default is local keyword search. In **检索与用量**, use **使用聊天策略** to copy the active strategy or **对比策略** to compare two. On mobile, expand **召回策略** first.
3. Select **运行实验** or **运行对比**. Inspect the injection preview, retrieval paths, scores and exclusions. Rerun after changing the inputs.

**Try a follow-up.** Keep a private chat identity and ask `我在 123456 群里说了什么` (“What did I say in group 123456?”). The **按来源群筛选** badge means that the source group filter applied. Add that question to the recent context and try `读书群呢` (“And the reading group?”). Supply the group ID if its name is ambiguous.

- Switching between group and private chat clears the group, conversation and source session IDs. Rerun the experiment after changing them.
- The experiment’s token budget cannot exceed your current injection limit. **使用聊天策略** copies settings without calling a model.
- Experiments leave memory strength and normal recall statistics unchanged. Semantic search, reranking and verification can incur charges. **停止等待** prevents a pending comparison request. Submitted requests may still be billed.

## Lifecycle · 生命周期

Forecast the next 7, 30, 90, 180 or 365 days. Memories fade after one half-life and go dormant after three. A strong match or explicit recall can still surface a dormant record. **预计删除** counts records reaching their retention limit in the selected period. Percentages use the current total. Expired and superseded versions that will still be retained are counted separately. The slider changes the example curve. **调整半衰期** opens decay settings.

The overview shows the current distribution and a 30-day forecast. **30 天内删除** opens a list of records due within 30 days. Open a record to check its next transition or pin it. Under **设置 → 数据保留与备份**, adjust the limits for transient entries (30 days), summaries (180), experiences and closed plans (365), or knowledge (3,650). Summaries age from creation. Other timers start at creation or the most recent qualifying reinforcement, whichever is later. Pins, core facts, profiles and open commitments have no scheduled deletion. Due records leave searches immediately and the next maintenance pass removes their contents and indexes.

## Usage · 用量

Filter by date, persona, model or task. The page separates reported usage (**实际**), estimates (**估算**) and injected context (**注入**). Only YunJian requests count.

Provider cache rates are weighted by reported input tokens. Samples with missing reporting stay out of that denominator. Local retrieval cache rates count reused candidates or results. **当前资源** always shows current storage and queues.

## Settings · 设置

### Setup assistant · 配置向导

Choose **设置 → 配置向导**, or **概览 → 配置向导** while the library is empty. You can keep existing values and move between steps using the left menu or the short tabs across the top on a phone. Invalid values bring the relevant field into view.

| Step | Main decision | Optional controls |
| --- | --- | --- |
| [1 策略与模型](../images/guide.webp) · Models | Start with Balanced for everyday chat. A blank extraction provider follows the chat model. Embeddings are optional | Reranking and verification providers |
| 2 记忆采集 · Capture | Choose whether to collect messages, include unaddressed group conversations and process them in batches | Sent replies, existing image descriptions, extraction detail and window limits |
| 3 范围与召回 · Recall | Choose who can recall ordinary memories, retrieval strategy and token cap | Reranking, verification and chat tools |
| 4 联动与用量 · Integration | Review active plugins, administrator commands and daily model calls. A limit of 0 means unlimited | Concurrency and automatic backups |
| [5 确认设置](../images/guide-review.webp) · Review | Check the four summary cards and **候选文本去向**. Click a card to revisit a step | Use **检查并保存 → 确认保存** to apply edits, or **完成** if nothing changed |

**Only capture one group.** Select your preset first, enable **启用采集白名单**, then add the group’s full source session ID. To keep ordinary memories within that session, choose **会话** in step 3. With the allowlist enabled and empty, automatic capture stops everywhere.

**Explore without changing live settings.** In step 3, **跳过选配** keeps the current integration and usage values. The assistant’s undo arrow restores the draft you entered with, including earlier unsaved edits. Return to **参数设置** to keep editing the same draft. Conversations use the existing configuration until you confirm the save.

### Choose a strategy

| Preset | Window closes after any limit | Writes per window | Context cap |
| --- | --- | ---: | ---: |
| 轻量 · Light | 100 messages, 8,000 characters or 2 idle hours | 6 | 1,024 tokens |
| 均衡 · Balanced | 50 messages, 6,000 characters or 1 idle hour | 8 | 2,048 tokens |
| 增强 · Enhanced | 30 messages, 4,000 characters or 30 idle minutes | 10 | 4,096 tokens |

**Presets enable full capture, disable immediate model processing and turn off the capture allowlist switch.** List entries stay intact. Re-enable the switch before saving if collection must stay restricted. Presets preserve selected models, prompts, access rules and retention periods.

### Common adjustments · 参数设置

| Goal | Where to look |
| --- | --- |
| Collect only messages that reach the chat model | Turn off **全量记忆** in **记忆采集**. Turn off **自动采集** to manage records manually |
| Include the bot’s own replies | **记忆自身回复** accepts verified sent text. Split Yunqi replies need all parts confirmed. Voice-only replies and incomplete sets are skipped |
| Reduce the wait before a chat response | In **召回与上下文**, check **首回复召回总预算（毫秒）**. Balanced allows 2,000 ms across queuing, retrieval, models and injection |
| Adjust what the model keeps | Open **记忆提示词**, change extraction or summary wording and select **预览**. The preview uses synthetic examples with no model calls |
| Allow explicit memory edits in chat | In **Agent 工具**, active search starts on. Explicit writes and revisions start off. Editing a prompt leaves its tool switch unchanged |

<details>
<summary>How does a conversation reach memory?</summary>

1. **Incoming message.** With automatic and full capture enabled, the passive filter checks the source session and speaker without waking the bot. With full capture off, only messages entering a chat request can qualify.
2. **Before a reply.** The `on_llm_request` hook looks up evidence for the current identity and adds it temporarily to the current chat request. Independent requests marked as coming from a plugin are skipped. An ambiguous reference to a group member can also prevent that person lookup.
3. **After a reply.** `on_agent_done` marks the final answer and `after_message_sent` checks the sending result. A confirmed reply records what the character said. For example, “I can help you choose a glaze next time” is an offer. The choice of glaze remains unconfirmed.

[Messages and sources](../MEMORY_MODEL.md) · [Session and group scope](../SCOPE_AND_PRIVACY.md)

</details>

### Review or restore changes

Choose a category on the left or **设置分组** on a phone. **查找设置** also finds advanced options. Pink dots mark unsaved edits. Choose a shortcut, drag a slider or type a number. Lists support individual additions and removals.

Use [**检查并保存**](../images/settings-review.webp) to compare the old and new values. Click a field name to adjust it. Only **确认保存** applies changes.

| Goal | Control |
| --- | --- |
| Revert one edit | Undo arrow beside the field |
| Restore one factory value | **重置为默认值** beside the field |
| Discard all edits | **撤销** on the floating bar |
| Reset the full draft, including models and sharing | **恢复默认** |
| Reuse a saved configuration | **导出配置** exports active values. **导入配置** loads a draft |

A reset or import replaces your draft. Export active settings before experimenting. If another browser saved first, refresh the data before editing again.

### Maintenance · 维护与备份

Save pending edits before opening [maintenance](../images/maintenance.webp). Check integrity, inspect job reports or retry failed tasks. Rebuilding indexes, processing pending chats and retries may call paid models.

- **刷新诊断** shows the extraction queue, failed messages and capacity. **最近处理** keeps the last 32 events in memory and clears on reload. Search for `YunJian model` in AstrBot logs when diagnosing provider calls.
- **后台任务** lists recent jobs by update time. Open a job for selected, new, merged, failed and skipped candidates. A successful retry leaves historical failure counts intact.
- **提取上下文超限** stops automatic retries and keeps the full window until its sources expire. Shorten the extraction prompt or choose a model with a larger context, then retry the job manually.

**立即备份** creates a server-side backup. To restore, select a backup and enter **恢复**. Backups may contain deleted text. Keep administrator access, exports and backups private.

### Standalone use and Yunqi integration

Both plugins can run independently. To share context, enable both in the same AstrBot instance.

1. YunJian’s **记忆范围与联动 → 启用插件联动** is on by default. An empty integration allowlist accepts active plugins. If you use a list, add `astrbot_plugin_yunqi` or choose **加入云栖** from step 4 of the assistant. Review and save your changes.
2. In Yunqi, check the connection, global integration and persona memory switches. Choose same-persona recall or the current conversation. YunJian’s own scope still applies.
3. Optionally enable **同步角色生活事实**. In YunJian, open **记忆管理 → [角色生活事实](../images/role-facts.webp)** to review the character’s activities, works and diary facts separately from user profiles.

Turning integration off pauses future synchronization. Existing facts can be exported, deleted or restricted to private chats. Restrictions persist across updates. Deletion blocks future writes from the same source.
