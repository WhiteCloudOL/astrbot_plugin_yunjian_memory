"""Own a single generation of the plugin and expose identity-bound operations."""

import asyncio
import sqlite3
import time
import uuid
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from astrbot.api import logger

from . import queue
from .access import Access, Identity, digest
from .backup import Backups
from .config import nested, validate, version
from .db import Database
from .providers import Providers, active_model
from .recall import RecallEngine
from .recall.cache import Cache
from .records import (
    Row,
    WriteCounts,
    checked,
    erase,
    remember,
    require_room,
    source,
    strengthen,
)
from .scheduler import Scheduler
from .write import clean, collectible, manual


class Memory:
    """Coordinate local storage, provider adapters, ACL epochs and the scheduler."""

    def __init__(self, context: Any, native: Any, directory: Path) -> None:
        self.context = context
        self.native = native
        self.config = validate(native, native=True)
        self.db = Database(directory)
        self.epoch = 0
        self.ready = False
        self._lock = asyncio.Lock()
        self._generation()

    def _generation(self) -> None:
        self.provider = Providers(self.context, self.db, self.config)
        self.activity = self.provider.activity
        self.backups = Backups(self.db, self.config)
        self.engine = RecallEngine(self.db, self.provider, self.config)
        self.scheduler = Scheduler(
            self.db,
            self.provider,
            self.engine,
            self.backups,
            self.config,
        )
        self.profiles = Cache(
            min(64, self.config["cache_size"]), self.config["cache_ttl"]
        )
        self.graph = Cache(min(16, self.config["cache_size"]), self.config["cache_ttl"])
        self.recent = Cache(
            self.config["cache_size"], min(900, self.config["idle_seconds"])
        )

    async def open(self) -> None:
        """Start workers only after a successful schema and index installation."""
        async with self._lock:
            if self.ready:
                return
            try:
                await self.db.open()
            except BaseException:
                await self.db.close()
                raise
            self.ready = True
            self.scheduler.start()
            logger.info("YunJian storage ready (FTS5=%s)", self.db.fts)
            self.activity.debug(
                "activity ready auto_capture=%s batch_messages=%d batch_chars=%d idle_s=%d model_timeout_s=%d",
                "true" if self.config["auto_capture"] else "false",
                self.config["batch_messages"],
                self.config["batch_chars"],
                self.config["idle_seconds"],
                self.config["model_timeout"],
            )

    def invalidate(self) -> None:
        """Revoke in-flight grants and purge all transient views on destructive changes."""
        self.epoch += 1
        self.engine.clear()
        self.profiles.clear()
        self.graph.clear()
        self.recent.clear()

    async def _stop(self) -> None:
        self.ready = False
        self.invalidate()
        self.provider.closed = True
        await self.scheduler.stop()

    async def close(self) -> None:
        """Stop background operations before closing the writer and readers."""
        async with self._lock:
            try:
                await self._stop()
            finally:
                await self.db.close()

    async def configure(self, values: Mapping[str, Any], current: str) -> None:
        """Validate a complete form, commit to the host and atomically rebind workers."""
        updated = validate(values)
        async with self._lock:
            if (
                not self.ready
                or current != version(self.config)
                or current != version(validate(self.native, native=True))
            ):
                raise ValueError("配置已变化，请刷新后重试")
            old = self.config
            # Logging-only saves must not cancel a running model request or reset caches.
            logging_only = {**old, "activity_log": updated["activity_log"]} == updated
            if not logging_only:
                await self._stop()
            try:
                if not await self.native.save_config_async(nested(updated)):
                    raise ValueError("配置已被其他操作更新，请刷新")
                if logging_only:
                    old["activity_log"] = updated["activity_log"]
                    self.activity.level = updated["activity_log"]
                else:
                    self.config = updated
            except BaseException:
                self.native.update(nested(old))
                raise
            finally:
                if not logging_only:
                    self._generation()
                    self.ready = True
                    self.scheduler.start()
            if old["embedding_provider"] != updated["embedding_provider"]:
                logger.info("YunJian embedding provider changed")
            else:
                self.activity.debug("settings updated")

    async def restore(self, name: str) -> None:
        """Quiesce writers and model responses before restoring a verified snapshot."""
        async with self._lock:
            if not self.ready:
                raise ValueError("插件未就绪")
            await self._stop()
            try:
                await self.backups.restore(name)
            finally:
                self._generation()
                self.ready = True
                self.scheduler.start()

    async def access(self, who: Identity) -> Access:
        """Build a revocable grant from the live pause list and administrator bindings."""
        epoch, config = self.epoch, self.config

        def grants(conn: sqlite3.Connection) -> tuple[bool, list[Identity]]:
            paused = bool(
                conn.execute(
                    "SELECT 1 FROM pauses WHERE owner_id=?", (who.owner,)
                ).fetchone()
            )
            if paused or who.group_id or not who.permitted(config):
                return paused, []
            linked = [
                Identity(
                    r["platform_id"],
                    r["adapter_id"],
                    r["bot_id"],
                    r["persona_id"],
                    r["user_id"],
                )
                for r in conn.execute(
                    "SELECT p.* FROM profiles a JOIN profiles p "
                    "ON a.binding=p.binding AND a.persona_id=p.persona_id "
                    "WHERE a.owner_id=? AND a.persona_id=? AND a.binding<>'' AND p.owner_id<>? "
                    "AND NOT EXISTS (SELECT 1 FROM pauses WHERE owner_id=p.owner_id) LIMIT 32",
                    (who.owner, who.persona_id, who.owner),
                )
            ]
            return False, linked

        paused, linked = await self.db.read(grants)
        return Access(
            who,
            config,
            linked=linked,
            paused=paused,
            epoch=epoch,
            current=lambda: self.epoch if self.ready else -1,
        )

    async def pause(self, who: Identity, paused: bool) -> None:
        """Persist one account's opt-out and discard any unprocessed evidence."""

        def apply(conn: sqlite3.Connection) -> None:
            if paused:
                conn.execute(
                    "INSERT OR REPLACE INTO pauses VALUES (?,?)",
                    (who.owner, time.time()),
                )
                refs = [
                    r[0]
                    for r in conn.execute(
                        "SELECT id FROM evidence WHERE owner_id=? AND processed=0",
                        (who.owner,),
                    )
                ]
                if refs:
                    erase(conn, [], refs)
            else:
                conn.execute("DELETE FROM pauses WHERE owner_id=?", (who.owner,))

        await self.db.write(apply)
        self.invalidate()

    async def capture(
        self,
        access: Access,
        key: str,
        text: str,
        *,
        caption: str = "",
        reply_to: str = "",
        provider: str = "",
    ) -> bool:
        """Queue the current sender's statements and optional preexisting caption."""
        if not access.valid or not self.config["auto_capture"]:
            self.activity.debug("capture skipped reason=disabled")
            return False
        pieces = [(text, "user")]
        if self.config["image_captions"] and caption:
            pieces.append((caption, "image"))
        pieces = [(v, role) for v, role in pieces if collectible(v, role)]
        if not pieces:
            self.activity.debug("capture skipped reason=filtered")
            return False
        now = time.time()
        progress = queue.CaptureProgress()

        def stage(conn: sqlite3.Connection) -> bool:
            if not access.valid:
                return False
            accepted = False
            for body, role in pieces:
                accepted |= queue.capture(
                    conn,
                    access.identity,
                    key,
                    body,
                    now,
                    self.config,
                    provider=provider,
                    role=role,
                    reply_to=reply_to,
                    progress=progress,
                )
            return accepted

        result = await self.db.write(stage, changed=False)
        if result:
            self.scheduler.notify()
            self.activity.debug(
                "capture queued=%d pending=%d/%d next_check_s=%d",
                progress.queued,
                progress.pending,
                self.config["batch_messages"],
                progress.wait_seconds,
            )
        else:
            self.activity.debug("capture skipped reason=not_admitted")
        return result

    async def note(
        self,
        access: Access,
        text: str,
        *,
        key: str = "",
        previous_id: int | None = None,
    ) -> int:
        """Save an explicit statement or a confirmed edit of a personally owned note."""
        text = clean(text)
        if not access.valid or not text or len(text) > 2000:
            raise ValueError("内容为空、过长、包含敏感信息或已暂停记忆")
        who = access.identity
        now = time.time()

        counts = WriteCounts()

        def add(conn: sqlite3.Connection) -> int:
            require_room(conn, self.config)
            if (
                not access.valid
                or conn.execute(
                    "SELECT 1 FROM pauses WHERE owner_id=?", (who.owner,)
                ).fetchone()
            ):
                raise ValueError("已暂停")
            prior = checked(conn, access, previous_id) if previous_id else None
            if prior:
                origin = Identity.from_row(prior)
                if (
                    origin.principal != who.principal
                    or prior["scope"] not in ("persona_user", "session")
                    or who.group_id
                    or prior["state"] in ("superseded", "expired")
                ):
                    raise ValueError("只能修订当前人格的本人私人记忆")
            message = source(
                conn,
                who,
                key or uuid.uuid4().hex,
                text,
                now,
                role="manual",
                processed=True,
            )
            if message is None:
                raise ValueError("该消息已处理或不能保存")
            try:
                draft = manual(message)
            except ValueError as exc:
                raise ValueError("仅支持明确陈述，请避开假设、转述与敏感资料") from exc
            return remember(
                conn,
                who,
                draft,
                self.config,
                source_kind="manual",
                scope=prior["scope"] if prior else None,
                turn=digest(who.thread, message.id),
                previous=prior,
                now=now,
                counts=counts,
            )

        result = await self.db.write(add)
        self.invalidate()
        self.scheduler.notify("vector")
        self.activity.write("manual", counts)
        return result

    async def recall(
        self,
        access: Access,
        text: str,
        *,
        recent: Sequence[str] = (),
        explicit: bool = False,
        active_recall: bool = False,
        provider: str = "",
        budget: int | None = None,
        turn: str = "",
        tool: bool = False,
    ) -> Row:
        """Search once and record only confirmed active recall as reinforcement."""
        if not access.valid:
            return {}
        key = active_model.set(provider)
        try:
            result = await self.engine.search(
                access,
                text,
                recent=recent,
                explicit=explicit,
                budget=budget,
            )
        finally:
            active_model.reset(key)
        if not access.valid:
            return {}
        if (
            not tool
            and not active_recall
            and any(r["text"] in text for r in result["selected"])
        ):
            result.update(text="", selected=[], tokens=0)
        selected = result["selected"]
        found_version = self.db.version
        now = time.time()

        def update(conn: sqlite3.Connection) -> bool:
            if not access.valid or self.db.version != found_version:
                return False
            for item in selected:
                row = checked(conn, access, item["id"])
                if active_recall and turn and row["owner_id"] == access.identity.owner:
                    strengthen(conn, row, now, turn, "recall", self.config)
                conn.execute(
                    "UPDATE memories SET reason=?,recalled_at=? WHERE id=?",
                    ("、".join(item["paths"])[:200], now, row["id"]),
                )
            return True

        if selected and not await self.db.write(update, changed=active_recall):
            return {}
        cache = result["cache"]
        await self.provider.record(
            "recall",
            access.identity.persona_id,
            provider,
            injected=0 if tool or active_recall else result["tokens"],
            elapsed_ms=result["elapsed_ms"],
            hits=int(bool(selected)),
            cache_hits=sum(bool(s) for s in cache.values()),
            cache_checks=len(cache),
            degraded=int(bool(result["degraded"])),
        )
        if selected and self.db.version != found_version + int(active_recall):
            return {}
        if not access.valid:
            return {}
        if tool or active_recall:
            self.activity.recall("tool" if tool else "command", result)
        return result

    async def enqueue(self, kind: str) -> int:
        """Request a deduplicated administrative task and wake its worker."""
        result = await self.db.write(
            lambda c: queue.enqueue(c, kind, self.config, time.time()), changed=False
        )
        self.scheduler.notify("maintenance")
        return result
