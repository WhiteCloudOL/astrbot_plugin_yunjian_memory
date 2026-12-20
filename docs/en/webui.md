# Using the YunJian Memory dashboard

[Dashboard and screenshots](../WEBUI.md) · [中文指南](../zh/webui.md)

Sign in as the AstrBot dashboard administrator. Expand **Extensions** and open **云笺记忆**. If your sidebar groups views by plugin, expand the plugin first. On narrow screens, tap the current page name in the header to switch views. The theme control offers host, light and dark modes. The dashboard currently uses Chinese labels. This guide includes those labels to help you locate each control.

Use arrow keys to navigate a dropdown, Enter to select and Esc to close. Long lists offer search. On aiocqhttp, members appear with their group card or QQ nickname and groups with their current name. Check the underlying IDs for duplicate names. The browser requests visible avatars from QQ using those numbers. See [privacy details](../SCOPE_AND_PRIVACY.md)

The plugin includes the compiled interface. Opening the page through AstrBot requires no separate server, port, Node.js installation or local inference engine. All screenshots linked from this guide show the production interface with fictional demonstration data.

**Protect administrator access.** The dashboard shows memories and session identifiers for multiple people. Keep credentials, exports and backups private

Overview, Memories and Maintenance poll while visible. The refresh control updates the current view in place. If the graph has not changed, it keeps the selection, path and zoom. Switching pages cancels queued reads for the previous view. Scroll to see more options in long menus or search the full list.

## Overview · 概览

The visible dashboard refreshes even while messages are waiting for a window to close. Local memory lists follow background writes without resetting selected rows or repeating a paid semantic search. With event summaries enabled, messages in the same group conversation share one chronological window. Private chats and different conversation IDs remain separate.

The trend panel shows new memories, successful retrievals, average injected tokens and retrieval latency for the current server day. Choose 7 or 14 days. Hover, tap or focus a chart and use the arrow keys to read individual points. Record details use the browser's local time zone.

Expand **待整理窗口** to check speaker counts, message counts, character counts, timestamps and pending triggers. In the memory drawer, expand **来源与会话** to check group participants, the names used in the summary and verified speaking times. Task reports show selected messages and actual writes separately. A summary can cover several messages without citing individual numbers

The status ring opens the full list. Select a state to filter the list. The “other” segment covers expired and superseded records. Expand **模型状态** to check which services are selected for extraction, embeddings, reranking and deep recall. A registered service may still fail because of connectivity or quota limits. The running task list and index progress refresh periodically while the page is visible and work is pending.

## Memories · 记忆管理

### Persona binding and scoped deletion

- Open [**人格绑定**](../images/personas.png). Select the memory source and the current AstrBot persona. The plugin follows a rename when the host retains the same record ID and creation time. Use this dialog for a recreated persona or a rename that predates the upgrade
- Verify the storage ID, revisions, pending work and associated profiles. The binding applies to every conversation under that persona
- Open [**清理记忆**](../images/cleanup.png) to select a user, persona or source session. Six linked selectors show matching records. Search a long list by ID or a loaded display name. Choose **不限** to clear a filter
- Click **预览清理范围** to check IDs, memories, queued items and profiles. Type **清理** to confirm permanent deletion

### Search and inspect

For a reported fact, the drawer shows the speaker (发言者) and the person described (当事人) separately. The account ID belongs to the speaker. The label next to the subject indicates that the person has not independently confirmed the report. Reports about different people must remain separate.

Check the progress label before treating a plan as complete. The event date, the date of the message, a deadline and a planned action can all differ. Relative dates use the time zone of the original message when reliable.

1. Use the default local keyword search. Open **筛选** to restrict results by persona, user, conversation, source session, platform, adapter instance, bot, group, type, state, scope, visibility, importance, event date or pin status. Dates include both endpoints. Apply with **应用筛选**.
2. Sort by update time, creation time, event time or importance. **时间线** groups records by event date. Page sizes range from 10 to 100 records. Changing the page or query clears the selection.
3. To run semantic search, enter a query, check **语义搜索** and confirm. Both search and pagination can incur embedding charges. The dashboard ranks vector neighbors within your filters and includes exact local matches while indexing catches up. Results use relevance order. The timeline and other sort options are unavailable in this mode. Watch for fallback notices. After edits the list switches to local search to avoid an automatic paid request. Press **停止等待** to stop waiting and run the same query locally. An already submitted model request may still be billed.
4. Open a record to review its owner, validity, confidence, activity and recall details. Expand **来源与会话** for the verified session and participant IDs or **历史版本** to inspect revisions

### Create, update or remove

New records follow the [default retrieval scope](../images/scope.png). You may also assign a fixed scope. Confirm any scope changes when editing a record

- Select **新建记忆** and choose a recent conversation, or enter stable platform IDs manually. Platform, adapter instance, bot, persona and user are required. Group chats also need a group ID. Session-scoped records require both the conversation and source session IDs. Changing between group and private chat clears the previous group and conversation identifiers.
- **编辑** keeps the original identity. Check the event time, scope and entities before saving. Text is limited to 2,000 characters. If a revision conflicts, reopen the latest record and reapply the change.
- **固定** protects against natural decay. Relevance and token limits still apply. Use **归档** to archive a record and **恢复** to restore an archived record. Permanently deleting any revision removes the entire version chain, associated references and derived summaries.
- Select records on the same page, choose a batch action and press **执行**. Available actions include pinning, unpinning, archiving, restoring, changing scope or importance, merging and deleting. A merge requires matching ownership and access boundaries. The first selection is the target. Check the merged text before confirming. Deleting ten or more selected records requires typing **删除**.

### Export and import

**导出** creates a UTF-8 JSON or JSONL download from selected records or all filtered results. Semantic search requires an explicit selection. Exports are limited to 64 MiB. Filter large exports by time or owner. If the records change during the operation, refresh and retry.

**导入** accepts 1–100 records and files up to 1 MiB. Use trusted exports from this version. The preview excludes superseded, expired, archived and missing-state rows. Review the identity and sharing scope of each remaining item. A confirmed import creates new records. It does not recreate source IDs, evidence, revision chains or grants. For a database restore, use the backup controls.

## People · 人物

Profile cards fill complete rows except on the final page. Resizing the window or sidebar keeps the first profile from the previous layout on the current page

Search by name, alias or user ID and filter by persona. A joint event appears once in storage and can be opened from each verified participant's profile. Use **共同参与者与关联实体** to inspect a shared event or **查看关系图谱** to focus on this account. The timeline covers the latest 160 records by event time. Use **全部** for the full list. Familiarity is an estimate.

Use **编辑档案** to correct names and aliases. Set a matching cross-platform binding only after verifying that the private accounts belong to the same person. It may allow sharing within the same persona. To unlink, clear the binding and save. **清理此人物的记忆** includes private and group conversations for that identity and persona. Review the preview before confirming.

The profile timeline shows 24 records at a time. Select **再显示** to see more. In the detail panel for a current memory, use **关联记忆 → 查看关系图谱** to explore the event and its participants.

## Graph · 图谱

On a narrow screen, the graph adapts its orientation to the available space. Open a preview to read the complete memory.

Search people, group IDs, projects and memories or toggle a category. **范围与数量** filters by persona, user ID and source group ID. It starts at 80 nodes and supports 30–250. The user ID filter also finds verified participants in a shared event.

Use **只看人物与群聊** to hide event and memory nodes. Select a person or group, then click the book next to a neighbor in **直接关联** or choose that neighbor in **查看路径**. The **关联依据** panel shows the supporting records.

| Link | Meaning |
| --- | --- |
| Solid blue | Both accounts contributed to the same recorded event |
| Solid green | A record connects that account to the source group |
| Dashed green | A verified account appears in both groups. The graph highlights the shared account and lists a supporting summary from each group |

Counts cover only the displayed graph. Each link shows up to three records or three shared accounts. Large events connect participants through the event node. Use **定位节点** to locate a node and **展开关联** to explore its neighborhood. Clear the group ID filter before expanding a group to see other groups.

Drag a node to move it or the background to pan. Zoom with the wheel, pinch or plus and minus controls. With the map focused, use the arrow keys, plus, minus and Home. Choose a destination in **查看路径** for the shortest connected path in the loaded graph. A missing path only describes the current subset.

## Recall lab · 召回实验室

1. Enter a simulated message and select a recent conversation. Direct chats hide the group ID. Group chats fill it in automatically. Switching the type manually clears the group, conversation and source session IDs. Run the experiment again after changing identity. Optionally add a date range and up to four recent context lines of 256 characters each. The lab starts with the active memory budget. The light, balanced and enhanced presets allow 1,024, 2,048 and 4,096 tokens per turn. A custom value from 0 to 8,000 can only lower the active cap. The 主题词 path matches source-verified topic names that the summary omitted.
2. The default **本地关键词** strategy runs locally with reranking off. Check the chat strategy and vector index status above the selector. Choose **使用聊天策略** to copy the current chat mode, reranking setting and token limit without contacting a model. Enable **对比策略** to compare two strategies. Automatic, dense, hybrid and deep retrieval or reranking may use paid services. Confirm before running. Press **停止等待** or leave the page to prevent the next comparison request. Completed results remain visible while you stay in the lab. An in-flight request may still finish and incur charges.
3. Review intent, expanded query, retrieval paths and results. Expand candidates for fusion scores, keyword matches, vector similarity and filtering reasons. The output includes selected evidence, the injection preview, token usage, timings and cache status. These experiments leave reinforcement, access popularity and normal recall statistics unchanged.
4. To replay a question from a direct chat about a group, keep the direct chat identity and enter “我在 123456 群里说了什么”. The **按来源群筛选** badge indicates a group filter. An empty preview explains why no memory was selected. To try a follow-up, move the first question to recent context and enter “读书群呢” as the new message.

## Lifecycle · 生命周期

Choose a memory type and forecast 7, 30, 90, 180 or 365 days ahead. The multiplier changes only the illustrated reinforcement curve. Database forecasts use current settings and show upcoming archives, protected records and maintenance jobs. The base transitions to fading, dormant and archived occur at 1, 3 and 5 half-lives. **调整半衰期** opens the corresponding setting. A simulation never saves configuration changes.

## Usage · 用量

Filter by date, persona, model and task. Switch between **实际**, **估算**, **注入** and **模型** to compare reported, estimated, injected and model usage. Storage and queues show current state. **供应商输入缓存** weights reported cache hits by input tokens. Unreported rows are excluded. Usage covers only this plugin. Host chat is excluded even for older data. Extraction and verification appear separately. **本地检索缓存** measures local reuse per check. The maintenance page shows the separate cache for AstrBot token estimates

## Settings · 设置

### Parameters · 参数设置

**窗口最长等待（秒）** starts with the oldest message in the window. A value of 0 uses the idle interval. **提取失败自动重试次数** allows 0–8 retries after the initial attempt and defaults to 2. Background tasks show failure categories and scheduled retry times. You can retry an individual failed job while its evidence is available.

Under **模型与资源预算**, **向量索引并发上限** limits concurrent indexing batches and defaults to 1. **每批向量条数** sets the number of documents per request. An observed change in vector dimensions triggers a background rebuild. The page shows the effective limits for extraction and indexing under the shared request cap. **提取输出上限（Token）** defaults to 8,192. For truncated responses, check both this setting and the provider's output limit.

**记忆范围与隐私 → 管理员聊天命令** is on by default. Only AstrBot administrators can use chat commands and their aliases. Turning it off suppresses command replies and the default chat model fallback for those commands. The dashboard and regular conversation remain available.

Automatic extraction and summaries need an AstrBot chat provider. Blank extraction settings follow the conversation. Verification can reuse the extraction or chat model. Embeddings and reranking are optional. Manual notes and local retrieval work without a model runtime

**首回复召回总预算（毫秒）** gives the entire chat memory hook 2,000 ms by default. Queueing, lookup, online work, final authorization and temporary insertion share this deadline. The hook can fall back to verified local results or skip injection. **本地检索预算（毫秒）** applies to local preparation. Tools share **每轮工具累计用时（毫秒）**, initially 6,000 ms per turn. Background jobs and lab requests retain **单次模型超时（秒）** at 60 seconds per call, adjustable from 30 to 300 seconds.

Under **记忆采集**, all presets enable **全量记忆**. Unaddressed group messages may be collected. Turn it off for LLM-request-only capture. Enable **采集白名单** to restrict collection to exact session IDs. Pick a group or direct conversation and click **加入**. An enabled empty list blocks automatic collection. Switching presets disables this filter but preserves the entries, grants and retention settings. Review the draft before saving and re-enable the filter if needed.

Review **候选文本去向** for each provider. Applying a preset turns off **即时 LLM**. Enable it after choosing a preset to queue new messages individually. In busy groups, use windows to limit request volume. Turning off **启用自动模型处理** pauses extraction while retention limits still apply. Turning off **自动采集** stops both automatic paths. Wide screens use the category sidebar. Narrow screens use a single dropdown.

Under **记忆范围与隐私 → 默认检索范围**, **同人格跨会话** shares memories across users, groups and private chats with the same persona. **会话** follows the AstrBot unified message origin. Opening a new conversation in that session keeps earlier memories available. **用户** follows the current account across groups and personas. Saving the setting changes retrieval for all ordinary memories without rewriting them

**限制跨用户与跨群查询** limits who can use that sharing scope. It starts enabled with an empty allowlist. In groups, restricted users can recall their own records and events they participated in there. In private chats, they can recall their own private memories. Under **白名单**, add the requesters who may share. Under **黑名单**, add the requesters to restrict. Search recent users and choose **加入**, or enter one platform user ID per line. Switching modes preserves both lists. Turning off this restriction lets everyone use the configured scope

**启用插件联动** allows other active plugins in this AstrBot instance to call the Python API by default. Leave **联动插件白名单** empty to allow all active plugins. Select registered IDs and save to restrict calls to those plugins. An exact source query can bypass the shared requester list. Changing either setting invalidates existing references. Private follow-ups require explicit consent from the recipient. See the [Python contract](../API.md#插件间查询)

The extraction model receives speaker IDs, the group ID, timestamps and the messages in the window. The plugin checks the speaker references against the source and uses IDs to distinguish duplicate names. The extraction model reads the full window and retells each event through the actions of its participants. It distinguishes a suggestion from a confirmed outcome. Separate topics can produce separate memories. The queue clears message text when processing finishes. Adjust the window size, time limits, extraction detail, memory cap and inclusion of your own replies. Immediate extraction increases request volume

In **记忆提示词**, edit extraction, summary, recall review, conversation guidance or any of the three tool descriptions. **预览** renders the draft with fictional examples and makes no model call. Keep credentials out of prompts. A blank field uses the built-in guidance.

The ↺ icon appears beside each non-default setting, including saved overrides. It resets only that field. Undo restores its last saved value. The footer action **恢复默认** replaces the whole draft. Review and confirm before changes take effect.

| Preset | Typical use | Effect |
| --- | --- | --- |
| Light · 轻量 | Fewer extraction calls and a smaller context budget | 100 messages, 8,000 characters or 2 idle hours. Up to 6 writes. Hybrid local and semantic retrieval within 2,000 ms |
| Balanced · 均衡 | Everyday use | 50 messages, 6,000 characters or 1 idle hour. Up to 8 writes. Hybrid semantic, full-text and attribute lookup within 2,000 ms |
| Enhanced · 增强 | More detail | 30 messages, 4,000 characters or 30 idle minutes. Up to 10 writes. Hybrid lookup with optional reranking and verification within 3,200 ms |

When an embedding provider is configured, all presets build vectors in the background. Automatic summaries count toward the window cap. Manual notes are independent.

All three share the same identity isolation and joint evidence selection. Presets preserve provider choices, sharing permissions and tool access. They only update the draft. Use **查找设置**, the group selector or **高级参数** to refine it. Press **检查并保存**, review the changes and warnings, then press **确认保存**. Imported settings and restored defaults also require confirmation. Configuration exports contain the active settings and can include private identifiers and sharing rules. On a version conflict, refresh and reapply the intended edits.

Under **记忆采集 → 记忆日志详细程度**, choose Off (关闭), Standard (标准, default) or Detailed (详细). INFO shows committed writes and recall outcomes, including estimated tokens attached to a chat. Detailed adds write categories, candidate counts, budget and retrieval latency. Set the plugin’s log level in AstrBot to DEBUG. Under **数据与日志 → 日志**, search for `YunJian` to see queue progress and retrieval stages or `YunJian model` to isolate model requests. Console and file output also depend on the global log level. Presets leave this choice unchanged.

### Maintenance and backups · 维护与备份

Check database integrity and index status, retry failed jobs or process pending conversations. Rebuilding the index, processing conversations and retrying jobs can call paid providers. Filter AstrBot logs by the plugin name for further diagnostics. Remove private information before sharing logs.

Click **刷新诊断** for open, queued, running and failed fragments, capacity and token estimate reuse. **最近处理** shows up to 32 status events in memory, including intake, model rejection, rate limiting, writes, errors, misses and fallback. It contains no message text

- **立即备份** creates a local backup on the server. To restore an existing backup, select it, type **恢复** and confirm. Restoration first backs up the current state and applies deletion protection. Old backup files may still contain subsequently deleted records. Protect them and remove obsolete copies separately.
- **后台任务** lists the latest updates first. Follow a task by ID to check processed messages, skipped candidates by reason and actual writes. Each skipped candidate counts once regardless of how many messages support it. Failed tasks can be retried while their queued messages are available

### Role life facts

Open **角色生活事实** in Memory Management to filter by persona, source plugin, kind and keywords. Inspect event time, place and revision, export JSON, archive or restore, narrow disclosure to private chats, or delete a fact. Role facts are independently owned and do not appear in user profiles.
