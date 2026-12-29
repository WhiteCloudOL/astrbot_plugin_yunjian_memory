"""Native plugin-page backend. Authentication precedes decoding or dispatch."""

import asyncio
import hmac
from typing import Any

from astrbot.api.web import error_response, json_response, request
from pydantic import ValidationError

from . import PLUGIN, queue, role_life
from .access import Access, Identity, digest
from .admin import forms as f
from .admin import library, people, stats, views
from .config import BOUNDS, DEFAULTS, FIELDS, GROUPS, PRESETS, SCHEMA, validate, version
from .personas import options as persona_options
from .prompts import context_header, extraction_prompt, guidance, verification_prompt
from .recall.text import count_tokens, estimate_info
from .records import Row, WriteCounts
from .service import Memory

_HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
_MAX_BODY = 1024 * 1024


class Dashboard:
    """Only a verified Dashboard login may administer data or simulate a principal."""

    def __init__(self, memory: Memory) -> None:
        self.memory = memory
        self._route = f"/{PLUGIN}/<operation>"
        self._slots = asyncio.Semaphore(6)

    def register(self) -> None:
        """Use the host's authenticated extension route and Bridge."""
        self.memory.context.register_web_api(
            self._route, self.handle, ["POST"], "Manage YunJian Memory"
        )

    def unregister(self) -> None:
        """Detach only this instance; a replacement registered on reload stays active."""
        routes = self.memory.context.registered_web_apis
        routes[:] = [
            entry
            for entry in routes
            if not (entry[0] == self._route and entry[1] == self.handle)
        ]

    def _admin(self) -> Access:
        mem = self.memory
        account = mem.context.get_config().get("dashboard", {}).get("username")
        actual = request.username
        if (
            request.plugin_name != PLUGIN
            or not isinstance(actual, str)
            or not actual
            or not isinstance(account, str)
            or not account
            or not hmac.compare_digest(actual.encode(), account.encode())
        ):
            raise PermissionError
        return Access(
            Identity("dashboard", "host", PLUGIN, "admin", digest(account)),
            mem.config,
            epoch=mem.epoch,
            current=lambda: mem.epoch if mem.ready else -1,
            admin=True,
        )

    async def handle(self, operation: str) -> Any:
        """Serve bounded JSON and hide submitted values, SQL and internal exceptions."""
        try:
            access = self._admin()
            if not self.memory.ready:
                return error_response("云笺尚未就绪", status_code=503, headers=_HEADERS)
            if operation not in f.FORMS:
                return error_response(
                    "没有这个管理操作", status_code=404, headers=_HEADERS
                )
            if (
                request.method != "POST"
                or (request.content_type or "").split(";")[0].strip().lower()
                != "application/json"
            ):
                return error_response(
                    "请使用 JSON 请求", status_code=415, headers=_HEADERS
                )
            if int(request.headers.get("content-length", "0")) > _MAX_BODY:
                return error_response(
                    "文件超过 1 MiB", status_code=413, headers=_HEADERS
                )
            async with self._slots:
                raw = await request.body()
                if len(raw) > _MAX_BODY:
                    return error_response(
                        "文件超过 1 MiB", status_code=413, headers=_HEADERS
                    )
                data = await asyncio.to_thread(
                    f.FORMS[operation].model_validate_json, raw
                )
                if not access.valid:
                    raise PermissionError
                if operation in {
                    "overview",
                    "personas",
                    "rebind_persona",
                    "lab",
                    "purge",
                    "purge_options",
                }:
                    await self.memory.sync_personas(refresh=operation == "personas")
                    access = self._admin()
                result = await self._dispatch(operation, data, access)
                if (
                    isinstance(data, f.View)
                    and data.snapshot is not None
                    and operation != "export"
                ):
                    result = await asyncio.to_thread(
                        views.compact, operation, result, data.snapshot
                    )
                response = await asyncio.to_thread(
                    json_response, result, headers=_HEADERS
                )
                if not self._admin().valid:
                    raise PermissionError
                if (
                    operation
                    in {
                        "overview",
                        "role_facts",
                        "memories",
                        "export",
                        "detail",
                        "purge_options",
                        "people",
                        "personas",
                        "qq_display",
                        "person",
                        "graph",
                        "lab",
                        "settings",
                        "preview_prompt",
                        "lifecycle",
                        "diagnostics",
                        "usage",
                    }
                    and not access.valid
                ):
                    return error_response(
                        "数据或权限已更新，请刷新", status_code=409, headers=_HEADERS
                    )
                return response
        except PermissionError:
            return error_response(
                "仅限已认证的 AstrBot 管理员", status_code=403, headers=_HEADERS
            )
        except ValidationError as exc:
            field = exc.errors(
                include_input=False, include_context=False, include_url=False
            )[0]["loc"]
            name = next((v for v in field if v in f.FORMS[operation].model_fields), "")
            return error_response(
                "请求字段无效，请检查内容、类型和长度"
                + (f"（{name}）" if name else ""),
                status_code=422,
                headers=_HEADERS,
            )
        except ValueError as exc:
            message = str(exc)
            if not message or not "\u4e00" <= message[0] <= "\u9fff":
                message = "输入格式无效，请检查后重试"
            return error_response(message[:160], status_code=400, headers=_HEADERS)
        except Exception as exc:
            self.memory.provider.warn("dashboard", exc)
            return error_response(
                "请求未完成，请核对权限、模型和磁盘状态",
                status_code=500,
                headers=_HEADERS,
            )

    async def _settings(self) -> Row:
        mem = self.memory
        # Read addresses only. Aliases, senders, histories and conversation
        # bodies are neither needed nor valid whitelist selectors.
        sessions = []
        try:
            from astrbot.core.db.po import ConversationV3
            from sqlalchemy import func, inspect, select

            c = inspect(ConversationV3).local_table.c
            query = (
                select(c.umo)
                .where(
                    c.umo.contains(":GroupMessage:") | c.umo.contains(":FriendMessage:")
                )
                .group_by(c.umo)
                .order_by(func.max(c.updated_at).desc(), c.umo)
                .limit(500)
            )
            async with mem.context.conversation_manager.db.get_db() as store:
                sessions = [
                    row[0]
                    for row in (await store.execute(query)).all()
                    if len(row[0]) <= 256
                ]
        except Exception as exc:
            mem.provider.warn("sessions", exc)
        return {
            "sessions": sessions,
            "plugins": [
                {
                    "value": star.name,
                    "label": star.display_name or star.name,
                    "hint": star.name,
                }
                for star in mem.context.get_all_stars()
                if star.name
                and star.name != PLUGIN
                and star.activated
                and star.star_cls is not None
            ],
            "schema": FIELDS,
            "values": mem.config,
            "version": version(mem.config),
            "models": mem.provider.models(),
            "groups": GROUPS,
            "bounds": BOUNDS,
            "presets": PRESETS,
        }

    async def _dispatch(self, op: str, data: f.Form, access: Access) -> Row:
        if not access.admin or not access.valid:
            raise PermissionError
        mem = self.memory
        cfg, db = mem.config, mem.db
        if isinstance(data, f.RoleFacts):
            return await db.read(lambda c: role_life.listing(c, **data.model_dump()))
        if isinstance(data, f.RoleFactAction):
            if not data.confirm:
                raise ValueError("需要确认角色事实变更")

            def change_role(conn: Any) -> Row:
                if not access.valid:
                    raise PermissionError
                return role_life.administer(
                    conn, data.receipt, data.revision, data.updated_at, data.action
                )

            return await db.write(
                change_role, on_commit=lambda: mem.invalidate(cancel_intake=False)
            )
        if op == "personas":
            directory = mem.directory
            return {"items": await db.read(lambda c: persona_options(c, directory))}
        if isinstance(data, f.RebindPersona):
            await mem.rebind_persona(data.model_dump())
            return {"message": "已重新绑定人格，原始记忆与来源均已保留"}
        if op == "settings":
            return await self._settings()
        if isinstance(data, f.PurgeOptions):
            return await db.read(lambda c: library.purge_options(c, access, data))
        if isinstance(data, f.QQDisplay):
            return {
                "items": await mem.qq.display(
                    db, access, [target.identity_value() for target in data.targets]
                )
            }
        if isinstance(data, f.PromptPreview):
            # Render only synthetic records with the supplied draft, never
            # live messages, provider instances, tools or stored user prompts.
            fields = SCHEMA["prompts"]["items"].keys()
            allowed = fields | {
                "auto_summary",
                "capture_replies",
                "extract_detail",
                "extract_limit",
                "model_min_confidence",
            }
            if data.field not in fields or set(data.values) - allowed:
                raise ValueError("提示词或预览参数无效")
            draft = validate({**DEFAULTS, **data.values})
            if data.field in {"prompt_extract", "prompt_summary"}:
                text = extraction_prompt(
                    draft,
                    [
                        {
                            "n": i,
                            "role": "assistant" if i == 4 else "user",
                            "sender_id": ("10001", "10002", "10001", "90001")[i - 1],
                            "group_id": "20001",
                            **({"to": "10002"} if i == 1 else {}),
                            **({"reply_to": 1} if i == 2 else {}),
                            **({"reply_to": 2} if i == 4 else {}),
                            "date": f"2026-05-18T10:0{i}:00+08:00",
                            "weekday": "星期一",
                            "text": s,
                        }
                        for i, s in enumerate(
                            (
                                "我昨天在陶艺课上做了第一只茶杯，杯沿不平怎么办？",
                                "我帮你把杯沿修圆了，再看看",
                                "现在好多了，谢谢！",
                                *(
                                    ["下次我陪你一起挑釉色"]
                                    if draft["capture_replies"]
                                    else ()
                                ),
                            ),
                            1,
                        )
                    ],
                )
            elif data.field == "prompt_verify":
                text = verification_prompt(
                    draft,
                    "我上次做了什么手工？",
                    [
                        {
                            "i": 0,
                            "claim": "我做完了第一只茶杯",
                            "kind": "episode",
                            "subject": "self",
                            "source_role": "",
                            "source": "",
                            "state": "active",
                            "event_at": "2026-05-17T00:00:00+08:00",
                            "said_at": "2026-05-18T10:02:00+08:00",
                            "polarity": 1,
                            "plan_status": "",
                        }
                    ],
                )
            elif data.field == "prompt_inject":
                text = (
                    context_header(draft)
                    + "- 【2026-05-17，对方说】我做完了第一只茶杯\n- 【2026-05-18，我当时的回复，仅证明说过】下次我陪你一起挑釉色\n</relevant_memory>"
                )
            else:
                text = guidance(draft, data.field)
            return {
                "text": text,
                "estimated_tokens": count_tokens(text),
                "counter": estimate_info()["source"],
            }
        if isinstance(data, f.Configure):
            if not data.confirm:
                raise ValueError("保存设置需要确认")
            await mem.configure(data.values, data.version)
            return await self._settings()
        if isinstance(data, f.Operation):
            return await self._maintenance(data)
        if op in {"overview", "diagnostics"}:
            if op == "overview":
                key = ("people", access.key, db.version)
                count = mem.profiles.get(key)
                brief = isinstance(data, f.View) and data.snapshot is not None
                result = await db.read(
                    lambda c: stats.overview(
                        c, access, cfg, brief=brief, people_count=count
                    )
                )
                if count is None and access.valid and db.version == key[2]:
                    mem.profiles.put(key, result["people"])
                result["persona_labels"] = mem.directory.labels
                result["personas"] = list(
                    dict.fromkeys([*result["personas"], *mem.directory.active.values()])
                )
                result["models"] = mem.provider.models()
                result["providers"] = {
                    k: cfg[k]
                    for k in (
                        "extract_provider",
                        "embedding_provider",
                        "rerank_provider",
                        "deep_provider",
                    )
                }
            else:
                result = await db.read(lambda c: stats.diagnostics(c, cfg))
                result["backups"] = await mem.backups.list()
            result["activity"] = list(mem.activity.recent)
            result["index"] = await mem.engine.index_status()
            result["fts"] = db.fts
            if result["index"]["state"] == "failed":
                result["warnings"].append("向量重建正在退避，已保留本地检索。")
            if cfg["embedding_provider"] and not mem.provider.fingerprint():
                result["warnings"].append("已选向量模型不可用，当前使用本地检索。")
            if not db.fts:
                result["warnings"].append(
                    "当前 SQLite 未启用 FTS5，正在使用本地倒排索引。"
                )
            if result["db_bytes"] >= cfg["storage_mb"] * 1024 * 1024 * 0.9:
                result["warnings"].append("数据库接近容量上限。")
            return result
        if isinstance(data, f.Usage):
            result = await db.read(lambda c: stats.usage(c, data))
            result["index_bytes"] = (await mem.engine.index_status())["bytes"]
            return result
        if isinstance(data, f.Lifecycle):
            return await db.read(lambda c: stats.lifecycle(c, access, cfg, data.days))
        if isinstance(data, f.Lab):
            if (data.mode != "keyword" or data.rerank) and not data.allow_models:
                raise ValueError("使用模型前需要确认可能产生的费用")
            actor = await mem.access(data.identity.identity_value())
            return await mem.engine.search(
                actor,
                data.text,
                mode=data.mode,
                recent=data.recent,
                budget=data.budget,
                rerank=data.rerank and data.mode != "keyword",
                lab=True,
                start=data.start,
                end=data.end,
            )
        if isinstance(data, f.Filters):
            ranked = None
            warnings = []
            if data.semantic and data.q:
                ranked, warnings = await mem.engine.rank_library(
                    access, data.q, library.filters(access, data, cfg)
                )
            result = await db.read(
                lambda c: library.listing(
                    c, access, data, cfg, fts=db.fts, semantic_ids=ranked
                )
            )
            return {**result, "degraded": warnings}
        if isinstance(data, f.Item):
            return await db.read(lambda c: library.detail(c, access, data.id, cfg))
        if isinstance(data, f.Graph):
            return await mem.graph.resolve(
                (access.key, db.version, data.model_dump_json()),
                lambda: db.read(
                    lambda c: people.graph(
                        c, access, data, db.fts, mem.directory.labels, config=cfg
                    )
                ),
                {},
                "图谱",
            )
        if isinstance(data, f.People):
            return await db.read(lambda c: people.people(c, access, data, cfg))
        if isinstance(data, f.Person) and not isinstance(data, f.Profile):
            who = data.identity.identity_value()
            return await mem.profiles.resolve(
                (access.key, db.version, who.thread),
                lambda: db.read(lambda c: people.person(c, access, who, cfg)),
                {},
                "人物",
            )
        if isinstance(data, f.Purge) and not data.confirm:
            return await db.write(
                lambda c: library.purge(c, access, data), changed=False
            )

        counts = WriteCounts()

        link_changed: tuple[str, str] | None = None

        def update(conn: Any) -> Row:
            nonlocal link_changed
            if not access.valid:
                raise PermissionError
            if isinstance(data, f.Save):
                return library.save(conn, access, data, cfg, counts=counts)
            if isinstance(data, f.Batch):
                return library.batch(conn, access, data, cfg, counts=counts)
            if isinstance(data, f.Import):
                return library.load_items(conn, access, data, cfg, counts=counts)
            if isinstance(data, f.Profile):
                who = data.identity.identity_value()
                previous = conn.execute(
                    "SELECT binding FROM profiles WHERE owner_id=? AND persona_id=?",
                    (who.owner, who.persona_id),
                ).fetchone()
                result = people.profile(conn, access, data, cfg)
                if (previous[0] if previous else "") != data.binding:
                    link_changed = (who.owner, who.persona_id)
                return result
            if isinstance(data, f.Purge):
                return library.purge(conn, access, data)
            raise ValueError("未知管理操作")

        def committed() -> None:
            if link_changed and mem.on_link_change:
                mem.on_link_change(*link_changed)
            mem.invalidate()
            mem.scheduler.notify("vector")
            mem.activity.write("dashboard", counts)

        return await db.write(update, on_commit=committed)

    async def _maintenance(self, data: f.Operation) -> Row:
        mem = self.memory
        if (
            data.action
            in ("restore", "remove_backup", "reindex", "retry_failed", "ignore_failed")
            and not data.confirm
        ):
            raise ValueError("该操作需要明确确认")
        if data.action == "restore":
            await mem.restore(data.name)
            return {"message": "已恢复并排除已删除的记录。"}
        if data.action == "remove_backup":
            await mem.backups.remove(data.name)
            return {"message": "备份已删除。"}
        if data.action == "summarize":
            return {"message": await mem.summarize()}
        if data.action == "retry_failed":
            count, remaining = await mem.db.write(
                lambda c: queue.retry_failed(c, mem.config), changed=False
            )
            if count:
                mem.scheduler.notify()
            return {
                "message": f"已安排 {count} 个失败任务重试，{remaining} 个暂不可重试"
            }
        if data.action == "ignore_failed":
            count, removed = await mem.db.write(
                lambda c: queue.ignore_failed(c, data.id)
            )
            mem.scheduler.notify("maintenance")
            return {
                "message": f"已忽略 {count} 个失败任务，清理 {removed} 条待处理消息"
            }
        if data.action == "retry":
            mid = data.id
            if not mid:
                raise ValueError("缺少任务编号")
            await mem.db.write(lambda c: queue.retry(c, mid, mem.config), changed=False)
            mem.scheduler.notify()
            mem.scheduler.notify("maintenance")
        else:
            await mem.enqueue(data.action)
        return {"message": "已加入后台队列，可在任务记录查看结果。"}
