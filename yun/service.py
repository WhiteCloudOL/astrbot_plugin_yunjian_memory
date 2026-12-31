"""Own a single generation of the plugin and expose identity-bound operations."""

import asyncio
import sqlite3
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from contextlib import AsyncExitStack
from pathlib import Path
from typing import Any

from astrbot.api import logger

from . import queue, role_life
from .access import Access, Identity, digest, require_host_access
from .backup import Backups
from .config import nested, repair_native, validate, version
from .db import Database, join_critical
from .ledger import Ledger
from .origin import HostTurn
from .personas import Directory, catalog, rebind
from .providers import Providers, active_model, foreground
from .qq import QQDirectory
from .recall import RecallEngine
from .recall.cache import Cache
from .records import (
    Row,
    WriteCounts,
    checked,
    discard_fragments,
    remember,
    require_room,
    source,
    strengthen,
)
from .scheduler import Scheduler
from .write import clean, collectible, lifecycle, manual


class Memory:
    """Coordinate local storage, provider adapters, ACL epochs and the scheduler."""

    def __init__(self, context: Any, native: Any, directory: Path) -> None:
        self.context = context
        self.native = native
        self.config, self._config_repairs = repair_native(native)
        if self._config_repairs:
            # The host object must match the effective policy even if the
            # repaired snapshot cannot subsequently be written to disk.
            self.native.update(nested(self.config))
        self.db = Database(directory)
        self.qq = QQDirectory(context)
        self.epoch = 0
        self.integration_generation = 0
        self.on_restrict: Callable[[Mapping[str, Any], str], None] | None = None
        self.on_link_change: Callable[[str, str], None] | None = None
        self.intake_epoch = 0
        self.ready = False
        self._lock = asyncio.Lock()
        self.directory = Directory({}, {}, {})
        self._bindings_dirty = True
        self.ledger = Ledger(
            context, self.db, lambda: self.invalidate(cancel_intake=False)
        )
        self._generation()

    def _generation(self) -> None:
        self.provider = Providers(self.context, self.db, self.config)
        self.activity = self.provider.activity
        self.backups = Backups(self.db, self.config)
        self.engine = RecallEngine(
            self.db, self.provider, self.config, self.ledger, groups=self.qq.group_names
        )
        self.scheduler = Scheduler(
            self.db,
            self.provider,
            self.engine,
            self.backups,
            self.config,
            self.ledger,
        )
        self.profiles = Cache(
            min(64, self.config["cache_size"]), self.config["cache_ttl"]
        )
        self.graph = Cache(min(16, self.config["cache_size"]), self.config["cache_ttl"])
        self.recent = Cache(
            self.config["cache_size"], min(900, self.config["idle_seconds"])
        )
        self.person_focus = Cache(self.config["cache_size"], 120)

    async def open(self) -> None:
        """Start workers only after a successful schema and index installation."""
        async with self._lock:
            if self.ready:
                return
            if self._config_repairs:
                logger.warning(
                    "YunJian repaired configuration fields: %s",
                    ", ".join(self._config_repairs),
                )
                if save := getattr(self.native, "save_config_async", None):
                    try:
                        if not await save(nested(self.config)):
                            logger.warning("YunJian configuration repair was not saved")
                    except Exception as exc:
                        logger.warning(
                            "YunJian configuration repair could not be saved (%s)",
                            type(exc).__name__,
                        )
                self._config_repairs = []
            try:
                await self.db.open(extract_retries=self.config["extract_retries"])
                await self.ledger.load()
                await self._load_personas()
                accounts = await self.db.read(
                    lambda c: [
                        tuple(row)
                        for row in c.execute(
                            "SELECT DISTINCT adapter_id,bot_id FROM ("
                            "SELECT platform_id,adapter_id,bot_id,group_id FROM memories ORDER BY id DESC LIMIT 128) "
                            "WHERE platform_id='aiocqhttp' AND group_id<>'' "
                            "LIMIT 2"
                        )
                    ]
                )
                await self.scheduler.start()
                for adapter, bot in accounts:
                    self.qq.warm(adapter, bot)
                self.ready = True
            except BaseException:
                try:
                    await join_critical(asyncio.create_task(self._stop()))
                finally:
                    await self.db.close()
                raise
            logger.info("YunJian storage ready (FTS5=%s)", self.db.fts)
            self.activity.debug(
                "activity ready auto_capture=%s batch_messages=%d batch_chars=%d idle_s=%d model_timeout_s=%d",
                "true" if self.config["auto_capture"] else "false",
                self.config["batch_messages"],
                self.config["batch_chars"],
                self.config["idle_seconds"],
                self.config["model_timeout"],
            )

    def invalidate(self, *, cancel_intake: bool = True) -> None:
        """Revoke in-flight grants and purge all transient views on destructive changes."""
        self.epoch += 1
        # WebChat revocation targets one authenticated source. An edit
        # waiting for fresh authorization must survive withdrawal of its parent.
        if cancel_intake:
            self.intake_epoch += 1
        self.engine.clear()
        self.profiles.clear()
        self.qq.clear()
        self.graph.clear()
        self.recent.clear()
        self.person_focus.clear()

    async def _load_personas(self, update: Mapping[str, Any] | None = None) -> None:
        # A cancelled write may already have committed. Do not admit another
        # event against the old snapshot until the serialized writer reloads it.
        host = catalog(self.context)
        previous = self.directory
        self._bindings_dirty = (
            self._bindings_dirty or update is not None or previous.host != host
        )

        def load(conn: sqlite3.Connection) -> Directory:
            if update is not None:
                if previous.host != host:
                    raise ValueError("宿主人格已变化，请刷新预览")
                return rebind(conn, previous, **update)
            return Directory.load(conn, host)

        self.directory = await self.db.write(load, changed=update is not None)
        self._bindings_dirty = False
        if self.ready and previous != self.directory:
            moved = any(
                previous.host.get(name) == key
                and previous.active.get(name) != self.directory.active.get(name)
                for name, key in host.items()
            )
            if (
                update is not None
                or moved
                or not set(previous.host.values()) <= set(host.values())
            ):
                self.integration_generation += 1
            self.invalidate(cancel_intake=update is not None or moved)

    async def sync_personas(self, *, refresh: bool = False) -> Directory:
        """Refresh identity bindings on a host change, with a memory-only fast path.

        Args:
            refresh: Discover unregistered data from manual imports as well.

        Returns:
            The current name-to-storage mapping.
        """
        if (
            not refresh
            and not self._bindings_dirty
            and self.directory.host == catalog(self.context)
        ):
            return self.directory
        async with self._lock:
            if not self.ready:
                raise ValueError("插件尚未就绪")
            if (
                refresh
                or self._bindings_dirty
                or self.directory.host != catalog(self.context)
            ):
                await self._load_personas()
                if self.directory.host != catalog(self.context):
                    raise ValueError("宿主人格已变化，请重试")
            return self.directory

    async def rebind_persona(self, fields: Mapping[str, Any]) -> None:
        """Apply a confirmed administrator transfer and revoke outstanding authorizations.

        Args:
            fields: Strictly validated input and both tokens from the preview.
        """
        async with self._lock:
            if not self.ready or self._bindings_dirty:
                raise ValueError("人格信息已变化，请刷新后重试")
            try:
                await self._load_personas(fields)
            except ValueError:
                # The transaction was rolled back; keep current grants usable.
                self._bindings_dirty = False
                raise
            logger.info("YunJian persona binding updated")

    async def _stop(self) -> None:
        self.ready = False
        self.invalidate()
        self.provider.closed = True
        async with AsyncExitStack() as cleanup:
            cleanup.push_async_callback(self.engine.stop)
            cleanup.push_async_callback(self.scheduler.stop)
            cleanup.push_async_callback(self.qq.stop)

    async def close(self) -> None:
        """Stop background operations before closing the writer and readers."""
        async with self._lock:
            try:
                await join_critical(asyncio.create_task(self._stop()))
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
            # A disconnected dashboard must not interrupt the host disk write
            # or strand the plugin halfway through a worker generation change.
            await join_critical(asyncio.create_task(self._apply_settings(updated)))

    async def _apply_settings(self, updated: dict[str, Any]) -> None:
        old = self.config
        # A retrieval change revokes readers without disturbing active extraction.
        retrieval = ("default_scope",)
        live = {
            key: updated[key]
            for key in (*retrieval, "activity_log", "commands_enabled")
        }
        in_place = {**old, **live} == updated
        if not in_place:
            await self._stop()
        snapshot = nested(updated)
        try:
            try:
                committed = await self.native.save_config_async(snapshot)
            except Exception:
                # The host merges the candidate before its disk write starts.
                # Restore only our own failed snapshot, never a newer save.
                if all(self.native.get(k) == v for k, v in snapshot.items()):
                    self.native.update(nested(old))
                raise
            if not committed:
                raise ValueError("配置已被其他操作更新，请刷新")
            if self.on_restrict and any(
                old[key] != updated[key]
                for key in (
                    "deny_users",
                    "allow_users",
                    "deny_groups",
                    "allow_groups",
                    "isolated_sessions",
                    "default_scope",
                    "private_to_group",
                    "custom_rules",
                )
            ):
                self.on_restrict(updated, "")
            if in_place:
                if any(old[key] != updated[key] for key in retrieval):
                    self.invalidate(cancel_intake=False)
                old.update(live)
                self.activity.level = updated["activity_log"]
            else:
                self.config = updated
                if any(
                    old[key] != updated[key]
                    for key in (
                        "trusted_plugins",
                        "plugin_api_enabled",
                    )
                ):
                    self.integration_generation += 1
        finally:
            if not in_place:
                self._generation()
                await self.scheduler.start(
                    provider_changed=old["extract_provider"]
                    != self.config["extract_provider"]
                )
                self.ready = True
        if old["embedding_provider"] != updated["embedding_provider"]:
            logger.info("YunJian embedding provider changed")
        else:
            self.activity.debug("settings updated")

    async def restore(self, name: str) -> None:
        """Quiesce writers and model responses before restoring a verified snapshot."""
        async with self._lock:
            if not self.ready:
                raise ValueError("插件未就绪")
            await join_critical(asyncio.create_task(self._restore(name)))

    async def _restore(self, name: str) -> None:
        await self._stop()
        try:
            self.integration_generation += 1
            await self.backups.restore(name)
            await self.ledger.load()
            await self._load_personas()
        finally:
            self._generation()
            await self.scheduler.start()
            self.ready = True

    async def access(
        self,
        who: Identity,
        *,
        target: Mapping[str, str] | None = None,
        same_user_sessions: bool | None = None,
        same_user_only: bool = False,
    ) -> Access:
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
        get_config = getattr(self.context, "get_config", None)
        settings = (
            get_config(who.source_session_id)
            if get_config and who.source_session_id
            else {}
        )
        zone = settings.get("timezone", "") if settings else ""

        def source_allowed(src: Identity) -> bool:
            if get_config is None or not src.source_session_id:
                return True
            from . import PLUGIN

            try:
                source_config = get_config(src.source_session_id)
                require_host_access(
                    source_config, src.source_session_id, src.platform_id, src.group_id
                )
                names = source_config.get("plugin_set", ["*"])
                return PLUGIN not in source_config.get("disabled_plugins", []) and (
                    "*" in names or PLUGIN in names
                )
            except (ValueError, KeyError, AttributeError):
                return False

        return Access(
            who,
            config,
            target=target,
            same_user_sessions=same_user_sessions,
            same_user_only=same_user_only,
            source_allowed=source_allowed,
            linked=linked,
            zone=zone if isinstance(zone, str) and len(zone) <= 80 else "",
            paused=paused,
            epoch=epoch,
            current=lambda: (
                self.epoch if self.ready and not self._bindings_dirty else -1
            ),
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
                    discard_fragments(conn, refs)
            else:
                conn.execute("DELETE FROM pauses WHERE owner_id=?", (who.owner,))

        def committed() -> None:
            if paused and self.on_restrict:
                self.on_restrict(self.config, who.owner)
            self.invalidate()

        await self.db.write(apply, on_commit=committed)

    async def capture(
        self,
        access: Access,
        key: str,
        text: str,
        *,
        caption: str = "",
        own_reply: bool = False,
        reply_to: str = "",
        label: str = "",
        mention: str = "",
        provider: str = "",
        at: float | None = None,
        clock_known: bool = True,
        link: HostTurn | None = None,
    ) -> bool:
        """Queue the current sender's statements and optional preexisting caption."""
        if not access.valid or not access.identity.can_capture(self.config):
            self.activity.mark("filtered")
            self.activity.debug("capture skipped reason=disabled")
            return False
        # Freeze admission before asynchronous ledger and SQLite waits.
        # A caption and the body of a single event must share one default.
        policy = self.config.copy()
        pieces = [(text, "assistant" if own_reply else "user")]
        if not own_reply and policy["image_captions"] and caption:
            pieces.append((caption, "image"))
        pieces = [(v, role) for v, role in pieces if collectible(v, role)]
        if not pieces:
            self.activity.mark("filtered")
            self.activity.debug("capture skipped reason=filtered")
            return False
        now = time.time() if at is None else at
        if now < queue.cutoff(
            self.config, time.time()
        ) or not await self.ledger.current(link):
            self.activity.mark("filtered")
            return False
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
                    policy,
                    provider=provider,
                    role=role,
                    reply_to=reply_to,
                    label=label,
                    mention=mention,
                    progress=progress,
                    zone=access.zone,
                    clock_known=clock_known and at is not None,
                    link=link,
                )
            return accepted

        try:
            result = await self.db.write(stage, changed=False)
        except ValueError:
            self.activity.mark("full")
            raise
        if progress.full:
            self.activity.mark("full")
        if result:
            self.activity.mark("collected")
            if progress.pending:
                self.activity.mark("waiting")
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
        previous_revision: int | None = None,
        at: float | None = None,
        link: HostTurn | None = None,
    ) -> int:
        """Save an explicit statement or a confirmed edit of a personally owned note."""
        text = clean(text)
        if not access.valid or not text or len(text) > 2000:
            raise ValueError("内容为空、过长、包含敏感信息或已暂停记忆")
        who = access.identity
        sent_at = time.time() if at is None else at
        if not await self.ledger.current(link):
            raise ValueError("来源轮次已撤销")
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
            if key:
                existing = conn.execute(
                    "SELECT m.id FROM evidence e JOIN memory_evidence l ON e.id=l.evidence_id "
                    "JOIN memories m ON m.id=l.memory_id WHERE e.uid=? AND e.role='manual' "
                    "AND m.pinned=1 AND m.state IN ('active','fading','dormant') "
                    "AND m.text=? LIMIT 1",
                    (digest(who.thread, link.key if link else key, "user"), text),
                ).fetchone()
                if existing:
                    checked(conn, access, existing[0])
                    return existing[0]
            prior = checked(conn, access, previous_id) if previous_id else None
            if prior:
                if (
                    previous_revision is not None
                    and previous_revision != prior["revision"]
                ):
                    raise ValueError("记忆版本已变化")
                origin = Identity.from_row(prior)
                if (
                    prior["subject"] in {"assistant", "dialogue", "reported"}
                    or origin.principal != who.principal
                    or prior["scope"]
                    not in ("default", "persona_user", "session", "user")
                    or who.group_id
                    or prior["state"] in ("superseded", "expired")
                ):
                    raise ValueError("只能修订当前人格的本人私人记忆")
            message = source(
                conn,
                who,
                key or uuid.uuid4().hex,
                text,
                sent_at,
                role="manual",
                zone=access.zone,
                processed=True,
                link=link,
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
                scope=prior["scope"] if prior else "default",
                turn=digest(who.thread, message.id),
                previous=prior,
                counts=counts,
            )

        def committed() -> None:
            if counts.added or counts.revised or counts.merged:
                self.scheduler.notify("vector")
                self.activity.write("manual", counts)

        return await self.db.write(add, on_commit=committed)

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
        deadline: float | None = None,
        speaker: bool = False,
        other_sessions: bool = False,
        group_id: str = "",
        question: str = "",
        start: float | None = None,
        end: float | None = None,
        excluded: tuple[int, ...] = (),
        participant: str = "",
        excluded_role: frozenset[str] = frozenset(),
    ) -> Row:
        """Search once and record only confirmed active recall as reinforcement."""
        if not access.valid:
            return {}
        if access.identity.platform_id == "aiocqhttp" and (
            "群" in text or "群" in question
        ):
            self.qq.warm(access.identity.adapter_id, access.identity.bot_id)
        if deadline is None and not active_recall:
            deadline = time.perf_counter() + self.config["chat_recall_ms"] / 1000
        role_context = ""
        role_version = self.db.version
        allowance = (
            self.config["max_tokens"]
            if budget is None
            else min(budget, self.config["max_tokens"])
        )
        if (
            not (speaker or group_id or other_sessions or participant)
            and allowance >= 72
            and role_life.permitted_in_chat(self, access)
        ):
            from .recall.text import count_tokens

            role_context = await self.db.read(
                lambda c: role_life.context(
                    c,
                    self,
                    access,
                    (question + " " + text if question and question != text else text)[
                        :768
                    ],
                    allowance // 3,
                    start,
                    end,
                    recent=recent,
                    excluded=excluded_role,
                )
            )
            if self.db.version != role_version or not access.valid:
                role_context = ""
            if role_context:
                budget = max(0, allowance - count_tokens(role_context) - 2)
        key = active_model.set(provider)
        lane = foreground.set(deadline is not None)
        try:
            result = await self.engine.search(
                access,
                text,
                recent=recent,
                explicit=explicit,
                budget=budget,
                deadline=deadline,
                speaker=speaker,
                other_sessions=other_sessions,
                group_id=group_id,
                question=question,
                excluded=excluded,
                start=start,
                end=end,
                summaries_only=tool,
                omit_echo=not tool and not active_recall,
                participant=participant,
            )
        finally:
            active_model.reset(key)
            foreground.reset(lane)
        if not access.valid or (
            deadline is not None and time.perf_counter() >= deadline
        ):
            return {}
        if result.get("online_timeout"):
            self.activity.mark("online_timeout")
        if result["degraded"] and not any(
            "语义" in row["paths"] for row in result["selected"]
        ):
            self.activity.mark("local_fallback" if result["selected"] else "miss")
        if (
            role_context
            and not result.get("group_filter")
            and result.get("miss_reason") != "group_unresolved"
            and role_version == self.db.version
            and access.valid
            and role_life.permitted_in_chat(self, access)
        ):
            from .recall.text import count_tokens

            combined = "\n".join(s for s in (result.get("text", ""), role_context) if s)
            if count_tokens(combined) <= allowance:
                result["role_context"] = role_context
                result["role_hits"] = max(1, role_context.count("\n- "))
                result["text"] = combined
                result["tokens"] = count_tokens(combined)
                result["budget"] = max(result["budget"], result["tokens"])
        selected = result["selected"]
        found_version = self.db.version
        now = time.time()

        def update(conn: sqlite3.Connection) -> bool:
            if not access.valid or self.db.version != found_version:
                return False
            # An explicit recall can wait for the writer across a deadline.
            rows = [(item, checked(conn, access, item["id"])) for item in selected]
            committed_at = time.time()
            if any(
                row["revision"] != item["revision"]
                or lifecycle(row, committed_at, self.config) == "deleted"
                for item, row in rows
            ):
                return False
            for item, row in rows:
                if active_recall and turn and row["owner_id"] == access.identity.owner:
                    strengthen(conn, row, now, turn, "recall", self.config)
                conn.execute(
                    "UPDATE memories SET reason=?,recalled_at=? WHERE id=?",
                    ("、".join(item["paths"])[:200], now, row["id"]),
                )
            return True

        if selected and active_recall and not await self.db.write(update):
            return {}
        cache = result["cache"]
        self.provider.defer(
            "recall",
            access.identity.persona_id,
            recalled=[]
            if active_recall
            else [
                ("、".join(item["paths"])[:200], now, item["id"], item["revision"])
                for item in selected
            ],
            injected=0 if tool or active_recall else result["tokens"],
            elapsed_ms=result["elapsed_ms"],
            hits=int(bool(selected or result.get("role_context"))),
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

    async def summarize(self, *, start: bool = True) -> str:
        """Seal the present backlog or report its progress without blocking on inference."""
        if not start:
            return await self.db.read(
                lambda c: queue.summary_status(c, self.config, start=False)
            )
        status = await self.db.write(
            lambda c: queue.summary_status(c, self.config, start=True), changed=False
        )
        self.scheduler.notify("maintenance")
        self.scheduler.notify()
        return status

    async def enqueue(self, kind: str) -> int:
        """Request a deduplicated administrative task and wake its worker."""
        result = await self.db.write(
            lambda c: queue.enqueue(c, kind, self.config, time.time()), changed=False
        )
        self.scheduler.notify("maintenance")
        return result
