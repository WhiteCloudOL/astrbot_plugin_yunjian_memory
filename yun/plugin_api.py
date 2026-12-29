"""Plugin-only API. No registration as an agent tool, command or HTTP endpoint."""

import asyncio
import re
import secrets
import time
from collections import OrderedDict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Any

from astrbot.api import logger
from astrbot.api.event import AstrMessageEvent
from astrbot.api.message_components import Plain

from . import PLUGIN, role_life
from .access import Access, Identity, admitted, digest
from .db import join_critical
from .intake import CONFIRM, Arrival, Intake, require_host_access
from .origin import HostTurn, onebot_address
from .plugin_query import (
    MAX_PAGE,
    PURPOSES,
    Filters,
    Position,
    Range,
    Result,
    StaleRead,
    read_page,
)
from .recall.cache import Cache
from .records import PLAN_STATES, Row
from .service import Memory
from .write.dates import calendar_zone
from .write.types import KINDS

_WEEK = 7 * 86400
_REF_TTL = 3600
_CONFIRM_TTL = 300
_MAX_BINDINGS = 256
_MAX_TASKS = 128


@dataclass(slots=True)
class _Binding:
    """One page of receipts. Never cache summary text or host event objects."""

    token: str
    origin: Arrival
    requester: Identity
    source: dict[str, str]
    purpose: str
    policy: Filters
    versions: dict[int, tuple[int, str]]
    until: float
    guards: dict[int, Row]
    linked: tuple[Identity, ...]
    same_user_only: bool = False
    same_user_sessions: bool | None = None
    invalid: list[int] = field(default_factory=list)

    def ref(self, ident: int) -> Row:
        """Return a copy safe for mutation by a consuming plugin."""
        return {"id": ident, "revision": self.versions[ident][0], "binding": self.token}


@dataclass(slots=True)
class _Challenge:
    binding: str
    ident: int
    start: float
    end: float
    message: str
    request_turn: HostTurn | str | None
    issued_tick: float = field(default_factory=time.monotonic)


@dataclass(slots=True)
class _Task:
    grant: _Binding
    ident: int
    start: float
    end: float
    adapter: Any
    request_turn: HostTurn | str | None
    consent_turn: HostTurn | str | None
    job: str = ""
    sent: bool = False


@dataclass(slots=True)
class _Partner:
    name: str
    instance: Any
    generation: int
    cursors: Cache = field(default_factory=lambda: Cache(256, 900))
    grants: OrderedDict[str, _Binding] = field(default_factory=OrderedDict)
    challenges: dict[str, _Challenge] = field(default_factory=dict)
    tasks: dict[str, _Task] = field(default_factory=dict)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    def prune(self) -> None:
        """Expire only integration-local references, never the underlying memory."""
        now = time.time()
        for token, grant in list(self.grants.items()):
            if grant.until <= now:
                del self.grants[token]
        tick = time.monotonic()
        for code, challenge in list(self.challenges.items()):
            if challenge.issued_tick + _CONFIRM_TTL <= tick:
                del self.challenges[code]
        for token, task in list(self.tasks.items()):
            if task.end <= now:
                del self.tasks[token]


def _purpose(value: str) -> None:
    if value not in PURPOSES:
        raise ValueError("不支持的记忆用途")


def _allowed(context: Any, peer: _Partner, umo: str) -> None:
    config = context.get_config(umo)
    enabled = config.get("plugin_set", ["*"])
    if peer.name in config.get("disabled_plugins", []) or (
        "*" not in enabled and peer.name not in enabled
    ):
        raise PermissionError("当前会话未启用调用插件")


def _refs(refs: Sequence[Mapping[str, Any]]) -> list[tuple[str, int, int]]:
    if not isinstance(refs, (list, tuple)) or not 1 <= len(refs) <= MAX_PAGE:
        raise ValueError("请提供 1 至 20 个记忆引用")
    output = []
    for ref in refs:
        if not isinstance(ref, Mapping):
            raise ValueError("无效的记忆引用")
        binding = ref.get("binding", "")
        ident, rev = ref.get("id"), ref.get("revision")
        if (
            not isinstance(binding, str)
            or len(binding) > 64
            or type(ident) is not int
            or not 1 <= ident < 2**63
            or type(rev) is not int
            or not 1 <= rev < 2**63
        ):
            raise ValueError("无效的记忆引用")
        output.append((binding, ident, rev))
    return list(dict.fromkeys(output))


class PluginAPI:
    """Bind plugin calls to the actual Star instance in the host registry."""

    memory: Memory
    intake: Intake
    _partners: dict[str, _Partner]

    def _revoke_access(self, config: Mapping[str, Any], paused: str = "") -> None:
        # Invalidate at the policy transition. Restoring access before a
        # consumer polls must not resurrect previously issued consent.
        for peer in self._partners.values():
            peer.prune()
            # An active task can outlive its original page and its receipt.
            for page in (
                *peer.grants.values(),
                *(t.grant for t in peer.tasks.values()),
            ):
                access = Access(
                    page.requester,
                    config,
                    target=page.source,
                    linked=page.linked,
                    same_user_only=page.same_user_only,
                    same_user_sessions=page.same_user_sessions,
                )
                for ident, row in page.guards.items():
                    if ident in page.invalid:
                        continue
                    if (
                        paused in (page.requester.owner, row["owner_id"])
                        or not access.allows(row)
                        or any(
                            owner == paused
                            or not admitted(config, user, row["group_id"])
                            for owner, user in row["_members"]
                        )
                    ):
                        page.invalid.append(ident)
            for code, challenge in list(peer.challenges.items()):
                grant = peer.grants.get(challenge.binding)
                if grant is None or challenge.ident in grant.invalid:
                    del peer.challenges[code]
            for handle, task in list(peer.tasks.items()):
                if task.ident in task.grant.invalid:
                    del peer.tasks[handle]

    def _revoke_link(self, owner: str, persona: str) -> None:
        """Invalidate receipts that depended on a changed administrator identity link."""
        for peer in self._partners.values():
            for grant in peer.grants.values():
                if grant.requester.persona_id != persona:
                    continue
                for ident, row in grant.guards.items():
                    if (
                        row["owner_id"] != grant.requester.owner
                        and any(
                            other.owner == row["owner_id"] for other in grant.linked
                        )
                        and owner in (grant.requester.owner, row["owner_id"])
                        and ident not in grant.invalid
                    ):
                        grant.invalid.append(ident)

    def _partner(self, caller: Any) -> _Partner:
        mem = self.memory
        allowed = mem.config["trusted_plugins"]
        if (
            not mem.ready
            or not mem.config["plugin_api_enabled"]
            or caller is None
            or caller is self
        ):
            raise PermissionError("调用插件未获授权或已重载")
        active = {
            star.name: star.star_cls
            for star in mem.context.get_all_stars()
            if star.name and star.activated and star.star_cls is not None
        }
        for name, peer in list(self._partners.items()):
            if (
                peer.generation != mem.integration_generation
                or active.get(name) is not peer.instance
                or (allowed and name not in allowed)
            ):
                del self._partners[name]
        if active.get(PLUGIN) is self:
            for name, instance in active.items():
                if instance is not caller or (allowed and name not in allowed):
                    continue
                state = self._partners.get(name)
                if state is None:
                    state = _Partner(name, caller, mem.integration_generation)
                    self._partners[name] = state
                state.prune()
                return state
        raise PermissionError("调用插件未获授权或已重载")

    def _still_live(self, peer: _Partner, umo: str) -> None:
        if self._partner(peer.instance) is not peer:
            raise PermissionError("已失效的插件授权")
        _allowed(self.memory.context, peer, umo)

    def capabilities(self, *, caller: Any) -> Row:
        """Describe the current plugin contract without inspecting user data.

        Args:
            caller: Live plugin instance registered with this AstrBot context.

        Returns:
            Capabilities of this activation, including time units and limits.

        Raises:
            PermissionError: Caller is not authorized or no longer active.
        """
        self._partner(caller)
        return {
            "contract_version": 1,
            "features": {
                "role_life_memory": {
                    "version": 1,
                    "enabled": True,
                    "methods": ["write_role_life_fact", "revoke_role_life_fact"],
                    "owner": "role",
                    "kinds": ["event", "work", "diary"],
                    "visibility": ["character", "public"],
                    "idempotent": True,
                    "max_summary": 2000,
                    "time_unit": "unix_seconds",
                },
                "same_user_cross_session": {
                    "version": 1,
                    "enabled": (self.memory.config["default_scope"] != "session"),
                    "parameter": "same_user_sessions",
                    "default": True,
                },
            },
            "methods": [
                "query_memories",
                "resolve_refs",
                "bind_followup",
                "resolve_followup",
                "cancel_followup",
                "poll_invalidations",
                "write_role_life_fact",
                "revoke_role_life_fact",
            ],
            "source": ["user_id", "group_id", "source_session_id", "conversation_id"],
            "filters": list(Filters.model_fields),
            "kinds": list(KINDS),
            "subjects": [
                "self",
                "context",
                "interaction",
                "image",
                "reported",
                "assistant",
                "dialogue",
            ],
            "plan_status": list(PLAN_STATES),
            "purposes": list(PURPOSES),
            "offline_recheck": True,
            "limits": {
                "page": MAX_PAGE,
                "refs": MAX_PAGE,
                "reference_seconds": _REF_TTL,
                "followup_seconds": _WEEK,
                "confirmation_seconds": _CONFIRM_TTL,
            },
            "time_unit": "unix_seconds",
            "lifetime": "activation",
            "followup": {
                "audience": "private",
                "phases": ["generate", "send"],
                "max_sends": 1,
                "max_refs": 1,
            },
        }

    def _role_current(self, peer: _Partner) -> bool:
        mem = self.memory
        config = mem.config
        if (
            not mem.ready
            or peer.generation != mem.integration_generation
            or not config["plugin_api_enabled"]
            or config["trusted_plugins"]
            and peer.name not in config["trusted_plugins"]
            or self._partners.get(peer.name) is not peer
        ):
            return False
        active = {
            s.name: s.star_cls for s in mem.context.get_all_stars() if s.activated
        }
        return active.get(PLUGIN) is self and active.get(peer.name) is peer.instance

    async def write_role_life_fact(
        self, *, caller: Any, role: Mapping[str, Any], fact: Mapping[str, Any]
    ) -> Row:
        """Write an independently owned completed role fact by stable revision."""
        peer = self._partner(caller)
        target, value = role_life.parse_role(role), role_life.parse_fact(fact)
        mem = self.memory
        try:
            await mem.sync_personas()
            owner = role_life.verify_role(mem, target)
        except ValueError:
            return {"status": "unavailable", "reason": "role_changed"}
        epoch = mem.epoch

        def write(conn: Any) -> Row:
            if not self._role_current(peer) or epoch != mem.epoch:
                return {"status": "unavailable", "reason": "authorization_changed"}
            return role_life.write(conn, mem, peer.name, target, value, owner)

        async with mem._lock:
            if not self._role_current(peer) or epoch != mem.epoch:
                return {"status": "unavailable", "reason": "authorization_changed"}
            try:
                async with asyncio.timeout(6):
                    records = list(await mem.context.persona_manager.get_all_personas())
                if (
                    role_life.host_key(mem.context, target.persona_name, records)
                    != target.persona_key
                ):
                    return {"status": "unavailable", "reason": "role_changed"}
            except Exception as exc:
                logger.debug(
                    "Role identity verification unavailable (%s)", type(exc).__name__
                )
                return {"status": "unavailable", "reason": "role_changed"}
            try:
                return await join_critical(asyncio.create_task(mem.db.write(write)))
            except ValueError:
                return {"status": "unavailable", "reason": "role_or_capacity_changed"}

    async def revoke_role_life_fact(
        self, *, caller: Any, role: Mapping[str, Any], source_id: str, revision: int
    ) -> Row:
        """Withdraw a fact using its original verified source namespace."""
        peer = self._partner(caller)
        target = role_life.parse_role(role)
        if (
            not isinstance(source_id, str)
            or not re.fullmatch(r"[0-9a-f]{64}", source_id)
            or type(revision) is not int
            or not 1 <= revision < 2**53
        ):
            raise ValueError("无效的来源或版本")
        mem = self.memory

        def revoke(conn: Any) -> Row:
            if not self._role_current(peer):
                return {"status": "unavailable", "reason": "authorization_changed"}
            return role_life.revoke(conn, peer.name, target, source_id, revision)

        async with mem._lock:
            if not self._role_current(peer):
                return {"status": "unavailable", "reason": "authorization_changed"}
            return await join_critical(asyncio.create_task(mem.db.write(revoke)))

    async def _event(
        self, peer: _Partner, event: AstrMessageEvent
    ) -> tuple[Arrival, Identity]:
        if not isinstance(event, AstrMessageEvent):
            raise ValueError("需要当前 AstrBot 消息事件")
        origin = Arrival.read(self.memory, event)
        _allowed(self.memory.context, peer, origin.umo)
        who = await origin.identify(self.memory)
        self._still_live(peer, origin.umo)
        return origin, who

    async def _read(
        self,
        peer: _Partner,
        who: Identity,
        source: dict[str, str],
        filters: Filters,
        key: str,
        limit: int,
        position: Position | None = None,
        *,
        same_user_only: bool = False,
        same_user_sessions: bool | None = None,
    ) -> tuple[list[Result], Position | None]:
        for _ in range(2):
            access = await self.memory.access(
                who,
                target=source,
                same_user_only=same_user_only,
                same_user_sessions=same_user_sessions,
            )
            try:
                records, after = await read_page(
                    self.memory, access, filters, key, limit, position
                )
            except StaleRead:
                continue
            self._still_live(peer, who.source_session_id)
            if not access.valid:
                return [], None
            return records, after
        raise StaleRead

    async def query_memories(
        self,
        event: AstrMessageEvent,
        *,
        caller: Any,
        source: Mapping[str, str],
        filters: Mapping[str, Any] | None = None,
        cursor: str | None = None,
        limit: int = 5,
        purpose: str = "recall",
        same_user_sessions: bool | None = None,
    ) -> Row:
        """List authorized summaries, ordered by event time and record ID.

        Args:
            event: Current host event, never a caller-supplied identity.
            caller: Active Star instance allowed by the integration policy.
            source: At least one exact source ID, combined by intersection.
            filters: Restrictions and optional participation or target-time fields.
            cursor: Opaque continuation from an identical query.
            limit: Page length in the range 1 through 20.
            purpose: Either recall or followup.

        Returns:
            Items, their binding, and the next cursor if one exists.

        Raises:
            ValueError: Missing source, invalid filter or mismatched cursor.
            PermissionError: Unapproved plugin.
        """
        peer = self._partner(caller)
        _purpose(purpose)
        if (
            not isinstance(source, Mapping)
            or not source
            or any(
                not isinstance(k, str) or not isinstance(v, str)
                for k, v in source.items()
            )
        ):
            raise ValueError("请提供至少一个精确的来源标识")
        target = dict(source)
        if type(limit) is not int or not 1 <= limit <= MAX_PAGE:
            raise ValueError("查询数量应为 1 至 20")
        if filters is not None and not isinstance(filters, Mapping):
            raise ValueError("无效的记忆查询条件")
        spec = Filters.parse(filters)
        origin, who = await self._event(peer, event)
        if same_user_sessions is not None and type(same_user_sessions) is not bool:
            raise ValueError("同用户跨会话参数无效")
        if same_user_sessions is True:
            target.setdefault("user_id", who.user_id)
        own = target.get("user_id") == who.user_id and (
            not who.group_id
            or self.memory.config["default_scope"] != "session"
            or target.get("group_id", who.group_id) == who.group_id
        )
        if same_user_sessions is True and not own:
            raise ValueError("同用户跨会话需要当前用户和目标群")
        same = purpose == "recall" and own
        enabled = (
            same
            and same_user_sessions is not False
            and (self.memory.config["default_scope"] != "session")
        )
        # Explicitly requesting a source conversation still filters it in SQL.
        key = digest(
            who.thread,
            sorted(target.items()),
            spec.model_dump(),
            purpose,
            same,
            enabled,
            self.memory.epoch,
        )
        position = None
        if cursor is not None:
            if (
                not isinstance(cursor, str)
                or not (position := peer.cursors.get(cursor))
                or position.key != key
            ):
                raise ValueError("请使用本次查询返回的有效游标")
        try:
            rows, after = await self._read(
                peer,
                who,
                target,
                spec,
                key,
                limit,
                position,
                same_user_only=same,
                same_user_sessions=enabled if same else None,
            )
        except StaleRead:
            return {
                "items": [],
                "next_cursor": None,
                "binding": None,
                "status": "unavailable",
            }
        if not rows:
            return {"items": [], "next_cursor": None, "binding": None, "status": "ok"}
        token = secrets.token_urlsafe(24)
        grant = _Binding(
            token,
            replace(
                origin,
                source=replace(origin.source, consent=""),
                text="",
                sender_label="",
                group_label="",
                reply="",
                mention="",
                provider="",
                web=None,
            ),
            who,
            target,
            purpose,
            Filters(
                include_dormant=spec.include_dormant,
                include_participation=spec.include_participation,
                include_timing=spec.include_timing,
            ),
            {r.item["id"]: (r.item["revision"], r.signature) for r in rows},
            time.time() + _REF_TTL,
            {r.item["id"]: r.guard for r in rows},
            rows[0].linked,
            same,
            enabled if same else None,
        )
        if len(peer.grants) >= _MAX_BINDINGS:
            peer.grants.popitem(last=False)
        peer.grants[token] = grant
        continuation = None
        if after:
            continuation = secrets.token_urlsafe(24)
            peer.cursors.put(continuation, after)
        return {
            "items": [
                {
                    **r.item,
                    "ref": grant.ref(r.item["id"]),
                    **(
                        {"disclosure": {"group_id": who.group_id, "allowed": True}}
                        if same and who.group_id
                        else {}
                    ),
                }
                for r in rows
            ],
            "next_cursor": continuation,
            "binding": token,
            "status": "ok",
        }

    def _grant(
        self, peer: _Partner, who: Identity, purpose: str, ref: tuple[str, int, int]
    ) -> _Binding | None:
        token, ident, revision = ref
        # Bare ID/revision pairs are accepted only after this integration
        # has actually received the record in this exact requesting context.
        grants = [peer.grants.get(token)] if token else reversed(peer.grants.values())
        for grant in grants:
            if (
                grant
                and grant.requester == who
                and grant.purpose == purpose
                and ident in grant.versions
                and grant.versions[ident][0] == revision
                and grant.until > time.time()
                and ident not in grant.invalid
            ):
                return grant
        return None

    async def _current(
        self, peer: _Partner, grant: _Binding, ids: list[int], *, offline: bool = False
    ) -> dict[int, Result]:
        who = grant.requester
        valid = grant.until > time.time()
        if offline and valid:
            # No fabricated AstrBot event and no background sender lookup.
            # Re-evaluate the host's current assignment for the original UMO.
            saved = grant.origin
            try:
                cfg = self.memory.context.get_config(saved.umo)
                require_host_access(cfg, saved.umo, saved.platform, saved.group)
                active = replace(
                    saved,
                    source=replace(saved.source, intake_epoch=self.memory.intake_epoch),
                )
                valid = await active.identify(self.memory) == who
                self._still_live(peer, who.source_session_id)
            except ValueError:
                valid = False
        candidates = {}
        if valid:
            spec = grant.policy.model_copy(update={"ids": ids})
            records, _ = await self._read(
                peer,
                who,
                grant.source,
                spec,
                "",
                len(ids),
                same_user_only=grant.same_user_only,
                same_user_sessions=grant.same_user_sessions,
            )
            candidates = {row.item["id"]: row for row in records}
        found = {}
        for ident in ids:
            row = candidates.get(ident)
            if ident in grant.invalid:
                continue
            if (
                row
                and grant.until > time.time()
                and (row.item["revision"], row.signature) == grant.versions[ident]
            ):
                found[ident] = row
            else:
                grant.invalid.append(ident)
        return found

    async def resolve_refs(
        self,
        event: AstrMessageEvent,
        *,
        caller: Any,
        refs: Sequence[Mapping[str, Any]],
        purpose: str,
    ) -> Row:
        """Revalidate issued revisions without widening their source selection.

        Args:
            event: Current requester event.
            caller: Trusted plugin instance.
            refs: Previously received IDs and revisions, preferably with binding.
            purpose: Same purpose as the initial query.

        Returns:
            Only still-visible versions. Invalid, revoked or unknown references
            are omitted without disclosing the reason.
        """
        peer = self._partner(caller)
        _purpose(purpose)
        requested = _refs(refs)
        async with peer.lock:
            try:
                _, who = await self._event(peer, event)
                batches: dict[str, list[int]] = {}
                for ref in requested:
                    if grant := self._grant(peer, who, purpose, ref):
                        batch = batches.setdefault(grant.token, [])
                        if ref[1] not in batch:
                            batch.append(ref[1])
                epoch = self.memory.epoch
                version = self.memory.db.version
                resolved = {}
                for token, ids in batches.items():
                    page = peer.grants.get(token)
                    if not page:
                        continue
                    for ident, record in (await self._current(peer, page, ids)).items():
                        resolved[ident] = {
                            **record.item,
                            "ref": page.ref(ident),
                            **(
                                {
                                    "disclosure": {
                                        "group_id": who.group_id,
                                        "allowed": True,
                                    }
                                }
                                if page.same_user_only and who.group_id
                                else {}
                            ),
                        }
                self._still_live(peer, who.source_session_id)
                if epoch != self.memory.epoch or version != self.memory.db.version:
                    return {"items": []}
                now = time.time()
                return {
                    "items": [
                        item
                        for item in resolved.values()
                        if (item["valid_to"] is None or item["valid_to"] > now)
                        and item["ref"]["binding"] in peer.grants
                    ]
                }
            except (StaleRead, ValueError):
                return {"items": []}

    async def poll_invalidations(
        self, cursor: str | None = None, *, caller: Any, binding: str
    ) -> Row:
        """Return withdrawn references for one page of the calling integration.

        Args:
            cursor: Last returned position in this binding, or None initially.
            caller: Trusted plugin instance.
            binding: Receipt for a previously returned page.

        Returns:
            Just invalidated references, a new cursor and a reset flag. A reset
            requires discarding everything cached under that binding.
        """
        peer = self._partner(caller)
        reset = {"items": [], "next_cursor": None, "reset": True}
        async with peer.lock:
            if not isinstance(binding, str) or len(binding) > 64:
                return reset
            page = peer.grants.get(binding)
            if not page:
                return reset
            offset = 0
            if cursor is not None:
                if (
                    not isinstance(cursor, str)
                    or len(cursor) > 70
                    or not cursor.startswith(binding + ".")
                ):
                    return reset
                tail = cursor[len(binding) + 1 :]
                if (
                    not tail.isascii()
                    or not tail.isdigit()
                    or int(tail) > len(page.invalid)
                ):
                    return reset
                offset = int(tail)
            remaining = [ident for ident in page.versions if ident not in page.invalid]
            if remaining:
                try:
                    await self._current(peer, page, remaining, offline=True)
                except (StaleRead, PermissionError):
                    return reset
            if peer.grants.get(binding) is not page:
                return reset
            return {
                "items": [page.ref(i) for i in page.invalid[offset:]],
                "next_cursor": f"{binding}.{len(page.invalid)}",
                "reset": False,
            }

    def _adapter(self, origin: Arrival) -> Any:
        if getattr(self.memory.context, "platform_manager", None) is None:
            return None
        adapter = self.memory.context.get_platform_inst(origin.adapter)
        observed = self.intake.accounts.get(origin.adapter)
        if (
            not adapter
            or not observed
            or observed[0] is not adapter
            or observed[1] != origin.bot
        ):
            return None
        meta = adapter.meta()
        if meta.name != origin.platform or meta.id != origin.adapter:
            return None
        if origin.platform == "aiocqhttp":
            # A reverse WebSocket can switch accounts without replacing the
            # adapter or delivering a new private message to the observer.
            clients = getattr(getattr(adapter, "bot", None), "_wsr_api_clients", None)
            if not isinstance(clients, Mapping) or {str(k) for k in clients} != {
                origin.bot
            }:
                return None
        return adapter

    async def bind_followup(
        self,
        event: AstrMessageEvent,
        *,
        caller: Any,
        refs: Sequence[Mapping[str, Any]],
        due_window: Mapping[str, float],
        purpose: str,
        audience: str,
    ) -> Row:
        """Request or redeem private, one-off consent for a single verified memory.

        Args:
            event: Actual private host event. Confirmation requires a new message.
            caller: Trusted plugin instance.
            refs: One currently visible reference queried for followup.
            due_window: Start (inclusive) and end (exclusive) in Unix seconds.
            purpose: Must be followup.
            audience: Must be private. The recipient comes only from the event.

        Returns:
            A prompt for explicit consent, a short-lived opaque handle, or
            unavailable. This method does not send a message or create a job.
        """
        peer = self._partner(caller)
        unavailable = {"status": "unavailable"}
        async with peer.lock:
            try:
                requested = _refs(refs)
                window = Range.model_validate(dict(due_window))
                start, end = window.start, window.end
                now = time.time()
                if (
                    len(requested) != 1
                    or purpose != "followup"
                    or audience != "private"
                    or start is None
                    or end is None
                    or not start < end
                    or end <= now
                    or end - start > _WEEK
                    or end > now + _WEEK
                ):
                    return unavailable
                arrival, who = await self._event(peer, event)
                if (
                    who.group_id
                    or not who.source_session_id
                    or (arrival.platform == "webchat" and not arrival.web)
                    or not (adapter := self._adapter(arrival))
                ):
                    return unavailable
                consent_turn: HostTurn | str | None = None
                if arrival.web:
                    consent_turn = await arrival.web.bind(self.memory.context)
                elif arrival.platform == "aiocqhttp":
                    consent_turn = onebot_address(
                        arrival.adapter,
                        arrival.bot,
                        "",
                        arrival.user,
                        arrival.source.key,
                    )
                ref = requested[0]
                ident = ref[1]
                page = self._grant(peer, who, purpose, ref)
                if not page:
                    return unavailable
                current = await self._current(peer, page, [ident])
                row = current.get(ident)
                if (
                    not row
                    or row.owner != who.owner
                    or row.item["group_id"]
                    or row.item["source_session_id"] != who.source_session_id
                    or row.item["subject"] in {"reported", "context", "image"}
                    or row.item["plan_status"] in {"cancelled", "completed"}
                ):
                    return unavailable
                components = event.get_messages()
                text = (
                    components[0].text.strip()
                    if len(components) == 1 and isinstance(components[0], Plain)
                    else ""
                )
                receipt = CONFIRM.fullmatch(text)
                challenge = peer.challenges.get(receipt[1]) if receipt else None
                version = self.memory.db.version
                live = await self.memory.ledger.current(
                    consent_turn, challenge.request_turn if challenge else None
                )
                self._still_live(peer, who.source_session_id)
                now = time.time()
                if (
                    not live
                    or version != self.memory.db.version
                    or self._adapter(arrival) is not adapter
                    or peer.grants.get(page.token) is not page
                    or ident in page.invalid
                    or min(page.until, end) <= now
                    or (
                        row.item["valid_to"] is not None and row.item["valid_to"] <= now
                    )
                ):
                    return unavailable
                if not receipt:
                    if "同意跟进" in arrival.text or len(peer.challenges) >= _MAX_TASKS:
                        return unavailable
                    code = secrets.token_hex(5)
                    created = time.time()
                    peer.challenges[code] = _Challenge(
                        page.token, ident, start, end, arrival.source.key, consent_turn
                    )
                    tz = (
                        calendar_zone(
                            self.memory.context.get_config(arrival.umo).get(
                                "timezone", ""
                            )
                        )
                        or UTC
                    )
                    begin = datetime.fromtimestamp(start, tz).isoformat(
                        timespec="seconds"
                    )
                    finish = datetime.fromtimestamp(end, tz).isoformat(
                        timespec="seconds"
                    )
                    prompt = (
                        f"允许 {peer.name} 在本私聊跟进一次吗？\n"
                        f"事项「{row.item['text']}」\n时间 {begin} 至 {finish}\n"
                        f"仅使用这条摘要、计划状态和事件时间。5 分钟内单独回复「同意跟进 {code}」确认"
                    )
                    return {
                        "status": "consent_required",
                        "prompt": prompt,
                        "confirmation": f"同意跟进 {code}",
                        "expires_at": min(end, created + _CONFIRM_TTL, page.until),
                    }
                if (
                    not challenge
                    or peer.challenges.get(receipt[1]) is not challenge
                    or challenge.binding != page.token
                    or challenge.ident != ident
                    or (start, end) != (challenge.start, challenge.end)
                    or arrival.source.consent
                    != digest(id(event), arrival.umo, who.user_id, arrival.bot, text)
                    or arrival.source.observed_tick < challenge.issued_tick
                    or arrival.source.key == challenge.message
                    or time.monotonic() >= challenge.issued_tick + _CONFIRM_TTL
                    or len(peer.tasks) >= _MAX_TASKS
                ):
                    return unavailable
                # Consume before issuance. Nothing below can yield to a
                # duplicate confirmation or another cancellation.
                del peer.challenges[receipt[1]]
                handle = secrets.token_urlsafe(32)
                ticket = replace(
                    page,
                    versions={ident: page.versions[ident]},
                    guards={ident: page.guards[ident]},
                    until=end,
                )
                peer.tasks[handle] = _Task(
                    ticket,
                    ident,
                    start,
                    end,
                    adapter,
                    challenge.request_turn,
                    consent_turn,
                )
                return {"status": "ok", "handle": handle, "expires_at": end}
            except (ValueError, TypeError, OverflowError, StaleRead, PermissionError):
                return unavailable

    async def resolve_followup(
        self, handle: str, *, caller: Any, phase: str, job_id: str
    ) -> Row:
        """Authorize generation or one send without depending on a new chat event.

        Args:
            handle: Opaque, revocable capability returned after consent.
            caller: Same active plugin instance.
            phase: generate first, then send immediately before delivery.
            job_id: Stable integration job identifier, shared across retries.

        Returns:
            Minimal current fields at generation, one send permit at delivery,
            or unavailable. Repeated sends never issue a second permit.
        """
        unavailable = {"status": "unavailable"}
        try:
            peer = self._partner(caller)
            if (
                not isinstance(handle, str)
                or len(handle) > 64
                or not isinstance(job_id, str)
                or not 1 <= len(job_id) <= 128
                or job_id.strip() != job_id
                or phase not in ("generate", "send")
            ):
                return unavailable
            async with peer.lock:
                task = peer.tasks.get(handle)
                if (
                    not task
                    or not task.start <= time.time() < task.end
                    or (task.job and task.job != job_id)
                    or (phase == "send" and not task.job)
                ):
                    return unavailable
                if self._adapter(task.grant.origin) is not task.adapter:
                    peer.tasks.pop(handle, None)
                    return unavailable
                current = await self._current(
                    peer, task.grant, [task.ident], offline=True
                )
                version = self.memory.db.version
                live = await self.memory.ledger.current(
                    task.consent_turn, task.request_turn
                )
                self._still_live(peer, task.grant.requester.source_session_id)
                now = time.time()
                record = current.get(task.ident)
                if (
                    not record
                    or not live
                    or task.ident in task.grant.invalid
                    or peer.tasks.get(handle) is not task
                    or not task.start <= now < task.end
                    or (
                        record.item["valid_to"] is not None
                        and record.item["valid_to"] <= now
                    )
                    or self._adapter(task.grant.origin) is not task.adapter
                ):
                    peer.tasks.pop(handle, None)
                    return unavailable
                if version != self.memory.db.version:
                    return unavailable
                if phase == "generate":
                    if task.sent:
                        return unavailable
                    task.job = job_id
                    return {
                        "status": "ok",
                        "item": {
                            k: record.item[k]
                            for k in ("text", "plan_status", "event_at")
                        },
                    }
                # A concurrent retry observes the consumed permit. The caller
                # still owns transport idempotency and must use this exact UMO.
                first = not task.sent
                task.sent = True
                return {
                    "status": "ok",
                    "send": first,
                    "audience": task.grant.requester.source_session_id,
                }
        except (PermissionError, ValueError, StaleRead, RuntimeError):
            return unavailable

    async def cancel_followup(self, handle: str, *, caller: Any) -> None:
        """Cancel a task in the calling plugin's own namespace, idempotently.

        Args:
            handle: Existing followup capability or an already canceled one.
            caller: Trusted plugin instance which acquired consent.
        """
        peer = self._partner(caller)
        if isinstance(handle, str) and len(handle) <= 64:
            # Do not wait for an in-flight host check. The resolver tests
            # object identity again immediately before issuing its permit.
            peer.tasks.pop(handle, None)
