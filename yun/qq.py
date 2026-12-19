"""Transient QQ presentation data. Only the dashboard can initiate lookups."""

import asyncio
import re
import time
import unicodedata
from typing import Any

from .access import BOUNDARY, Access, Identity
from .recall.cache import Cache

_QQ_NUMBER = re.compile(r"[1-9][0-9]{3,11}")
type Key = tuple[str, str, str, str]


def _label(value: Any) -> str:
    if not isinstance(value, str) or value in {"N/A", "未知用户"}:
        return ""
    return "".join(
        c for c in value[:128] if unicodedata.category(c) not in {"Cc", "Cs", "Cf"}
    ).strip()[:64]


class QQDirectory:
    """Cache names by adapter, bot and QQ numbers without changing a stored identity."""

    def __init__(self, context: Any) -> None:
        self.context = context
        self._names = Cache(2048, 1800)
        self._attempts = Cache(1024, 180)
        self._slots = asyncio.Semaphore(2)
        self._pace = asyncio.Lock()
        self._next = 0.0

    def clear(self) -> None:
        """Revoke stale display data, including in-flight lookups."""
        self._names.clear()
        self._attempts.clear()

    def observe(self, who: Identity, name: str, group: str) -> None:
        """Reuse authenticated sender and group labels without fetching any media."""
        if who.platform_id != "aiocqhttp":
            return
        if (label := _label(name)) and label != who.user_id:
            self._names.put(
                (who.adapter_id, who.bot_id, who.group_id, who.user_id), label
            )
        if who.group_id and (label := _label(group)) and label != who.group_id:
            self._names.put((who.adapter_id, who.bot_id, who.group_id, ""), label)

    async def _lookup(self, key: Key, access: Access) -> str:
        if name := self._names.get(key):
            return name
        adapter, bot, group, user = key
        account = bot.partition("@")[0]
        if not _QQ_NUMBER.fullmatch(account):
            return ""
        epoch = self._names.epoch

        async def load() -> str:
            try:
                platform = self.context.get_platform_inst(adapter)
                if (
                    not platform
                    or platform.meta().name != "aiocqhttp"
                    or platform.meta().id != adapter
                ):
                    return ""
                client = platform.get_client()
                action = (
                    "get_group_member_info"
                    if group and user
                    else "get_group_info"
                    if group
                    else "get_stranger_info"
                )
                params = {"self_id": int(account)}
                if group:
                    params["group_id"] = int(group)
                if user:
                    params["user_id"] = int(user)
                async with self._slots:
                    async with self._pace:
                        await asyncio.sleep(max(0.0, self._next - time.monotonic()))
                        if not access.valid or epoch != self._names.epoch:
                            return ""
                        if name := self._names.get(key):
                            return name
                        self._next = time.monotonic() + 0.3
                    async with asyncio.timeout(3):
                        info = await client.call_action(action=action, **params)
                if (
                    not isinstance(info, dict)
                    or any(
                        field in info and str(info[field]) != str(value)
                        for field, value in params.items()
                    )
                    or not access.valid
                    or epoch != self._names.epoch
                ):
                    return ""
                if user:
                    name = (_label(info.get("card")) if group else "") or _label(
                        info.get("nickname")
                    )
                else:
                    name = _label(info.get("group_name"))
                if name and name != (user or group):
                    # A message arriving during the lookup has fresher data.
                    name = self._names.get(key, name)
                    self._names.put(key, name)
                    return name
            except Exception:
                # Offline adapters and unsupported actions degrade to the numeric ID.
                pass
            return ""

        try:
            return await self._attempts.resolve(key, load, {}, "qq")
        except (RuntimeError, TimeoutError):
            return ""

    async def display(
        self, db: Any, access: Access, targets: list[Identity]
    ) -> list[dict[str, str]]:
        """Resolve only a small, administrator-authorized set of existing identities.

        Args:
            db: Plugin database containing the original numeric identifiers.
            access: Current dashboard permission snapshot.
            targets: Display targets from the current page.

        Returns:
            Labels in input order. Missing or unverified targets return empty labels.
        """
        if not access.admin or not access.valid or not 1 <= len(targets) <= 4:
            raise PermissionError

        def available(conn):
            allowed = set()
            for who in targets:
                if (
                    who.platform_id != "aiocqhttp"
                    or not _QQ_NUMBER.fullmatch(who.user_id)
                    or (who.group_id and not _QQ_NUMBER.fullmatch(who.group_id))
                ):
                    continue
                # Pending evidence and orphaned profile cards are selectable
                # in cleanup even when no durable fact remains.
                fields = ",".join(BOUNDARY)
                clause = "owner_id=? AND persona_id=? AND group_id=?"
                args = (who.owner, who.persona_id, who.group_id)
                row = conn.execute(
                    f"SELECT {fields} FROM memories WHERE {clause} "
                    f"UNION ALL SELECT {fields} FROM evidence WHERE {clause} "
                    "UNION ALL SELECT m.platform_id,m.adapter_id,m.bot_id,m.persona_id,p.user_id,m.group_id "
                    "FROM event_participants p JOIN memories m ON m.id=p.memory_id "
                    "WHERE p.owner_id=? AND m.persona_id=? AND m.group_id=? "
                    "UNION ALL SELECT platform_id,adapter_id,bot_id,persona_id,user_id,'' FROM profiles "
                    "WHERE owner_id=? AND persona_id=? AND ?='' LIMIT 1",
                    args * 4,
                ).fetchone()
                if row and tuple(row) == who.principal:
                    allowed.add(who.principal)
            return allowed

        allowed = await db.read(available)

        async def one(who: Identity) -> dict[str, str]:
            if who.principal not in allowed or not access.valid:
                return {}
            keys = [(who.adapter_id, who.bot_id, who.group_id, who.user_id)]
            if who.group_id:
                keys.append((who.adapter_id, who.bot_id, who.group_id, ""))
            labels = await asyncio.gather(*(self._lookup(key, access) for key in keys))
            return {"user": labels[0], "group": labels[1] if who.group_id else ""}

        items = await asyncio.gather(*(one(who) for who in targets))
        if not access.valid:
            raise PermissionError
        return list(items)
