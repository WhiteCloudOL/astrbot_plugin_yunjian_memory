"""Native plugin-page backend. Authentication precedes decoding or dispatch."""

import asyncio
import hmac
from typing import Any

from astrbot.api.web import error_response, json_response, request
from pydantic import ValidationError

from . import PLUGIN, queue
from .access import Access, Identity, digest
from .admin import forms as f
from .admin import library, people, stats
from .config import BOUNDS, FIELDS, GROUPS, PRESETS, version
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
                result = await self._dispatch(operation, data, access)
                response = await asyncio.to_thread(
                    json_response, result, headers=_HEADERS
                )
                if not self._admin().valid:
                    raise PermissionError
                if (
                    operation
                    in {
                        "overview",
                        "memories",
                        "export",
                        "detail",
                        "people",
                        "person",
                        "graph",
                        "lab",
                        "settings",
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

    def _settings(self) -> Row:
        mem = self.memory
        return {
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
        if op == "settings":
            return self._settings()
        if isinstance(data, f.Configure):
            if not data.confirm:
                raise ValueError("保存设置需要确认")
            await mem.configure(data.values, data.version)
            return self._settings()
        if isinstance(data, f.Operation):
            return await self._maintenance(data)
        if op in {"overview", "diagnostics"}:
            if op == "overview":
                result = await db.read(lambda c: stats.overview(c, access, cfg))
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
                result = await db.read(stats.diagnostics)
                result["backups"] = await mem.backups.list()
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
                trace = await mem.engine.search(
                    access, data.q, mode="dense", lab=True, explicit=True, rerank=False
                )
                warnings = trace["degraded"]
                if "语义" in trace["paths"]:
                    ranked = [item["id"] for item in trace["paths"]["语义"]]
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
                lambda: db.read(lambda c: people.graph(c, access, data, db.fts)),
                {},
                "图谱",
            )
        if isinstance(data, f.People):
            return await db.read(lambda c: people.people(c, access, data))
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

        def update(conn: Any) -> Row:
            if not access.valid:
                raise PermissionError
            if isinstance(data, f.Save):
                return library.save(conn, access, data, cfg, counts=counts)
            if isinstance(data, f.Batch):
                return library.batch(conn, access, data, cfg, counts=counts)
            if isinstance(data, f.Import):
                return library.load_items(conn, access, data, cfg, counts=counts)
            if isinstance(data, f.Profile):
                return people.profile(conn, access, data, cfg)
            if isinstance(data, f.Purge):
                return library.purge(conn, access, data)
            raise ValueError("未知管理操作")

        result = await db.write(update)
        mem.invalidate()
        mem.scheduler.notify("vector")
        mem.activity.write("dashboard", counts)
        return result

    async def _maintenance(self, data: f.Operation) -> Row:
        mem = self.memory
        if data.action in ("restore", "remove_backup", "reindex") and not data.confirm:
            raise ValueError("该操作需要明确确认")
        if data.action == "restore":
            await mem.restore(data.name)
            return {"message": "已恢复并排除已删除的记录。"}
        if data.action == "remove_backup":
            await mem.backups.remove(data.name)
            return {"message": "备份已删除。"}
        if data.action == "retry":
            mid = data.id
            if not mid:
                raise ValueError("缺少任务编号")
            await mem.db.write(lambda c: queue.retry(c, mid), changed=False)
            mem.scheduler.notify()
            mem.scheduler.notify("maintenance")
        else:
            await mem.enqueue(data.action)
        return {"message": "已加入后台队列，可在任务记录查看结果。"}
