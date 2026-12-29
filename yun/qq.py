"""Short-lived OneBot presentation data and group labels for source filtering."""

import asyncio
import re
import time
import unicodedata
from collections.abc import Mapping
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
        self._groups = Cache(32, 1800)
        self._refresh = Cache(32, 1800)
        self._loading: dict[tuple[str, str], asyncio.Task[None]] = {}
        self._slots = asyncio.Semaphore(2)
        self._pace = asyncio.Lock()
        self._next = 0.0

    def clear(self) -> None:
        """Revoke stale display data, including in-flight lookups."""
        self._names.clear()
        self._attempts.clear()
        self._groups.clear()
        self._refresh.clear()
        for task in self._loading.values():
            task.cancel()

    async def stop(self) -> None:
        """Join any bounded directory refresh before detaching the adapter."""
        self.clear()
        if self._loading:
            await asyncio.gather(*self._loading.values(), return_exceptions=True)

    def group_names(self, who: Identity) -> Mapping[str, str]:
        """Read the local directory for one bot without waiting on OneBot."""
        if who.platform_id != "aiocqhttp":
            return {}
        return self._groups.get((who.adapter_id, who.bot_id), {})

    def _platform(self, adapter: str, account: str) -> Any:
        platform = self.context.get_platform_inst(adapter)
        if not platform:
            return None
        meta = platform.meta()
        if meta.name != "aiocqhttp" or meta.id != adapter:
            return None
        clients = getattr(getattr(platform, "bot", None), "_wsr_api_clients", None)
        if isinstance(clients, Mapping) and not any(str(k) == account for k in clients):
            return None
        return platform

    def warm(self, adapter: str, bot: str) -> None:
        """Refresh the bot's group list in the background, coalescing bursts."""
        key = adapter, bot
        account = bot.partition("@")[0]
        if (
            not _QQ_NUMBER.fullmatch(account)
            or key in self._loading
            or len(self._loading) >= 2
            or self._refresh.get(key)
            or self._attempts.get(key)
        ):
            return
        self._attempts.put(key, True)
        epoch = self._groups.epoch

        async def load() -> None:
            try:
                async with self._slots, asyncio.timeout(3):
                    platform = self._platform(adapter, account)
                    if platform is None or epoch != self._groups.epoch:
                        return
                    rows = await platform.get_client().call_action(
                        action="get_group_list", self_id=int(account)
                    )
                if (
                    epoch != self._groups.epoch
                    or self._platform(adapter, account) is not platform
                    or not isinstance(rows, list)
                    or len(rows) > 4096
                ):
                    return
                names = {}
                for row in rows:
                    if (
                        not isinstance(row, dict)
                        or str(row.get("self_id", account)) != account
                    ):
                        continue
                    gid = str(row.get("group_id", ""))
                    label = _label(row.get("group_name"))
                    if _QQ_NUMBER.fullmatch(gid) and label and label != gid:
                        names[gid] = self._names.get((*key, gid, ""), label)
                if names:
                    self._groups.put(key, names)
                    self._refresh.put(key, True)
            except Exception:
                # The originating event and exact IDs remain usable offline.
                return

        task = asyncio.create_task(load(), name="yun-group-directory")
        self._loading[key] = task
        task.add_done_callback(lambda _: self._loading.pop(key, None))

    def _group(self, key: Key, name: str) -> None:
        self._names.put(key, name)
        groups = self._groups.get(key[:2])
        if groups is None:
            groups = {}
            self._groups.put(key[:2], groups)
        if key[2] in groups or len(groups) < 4096:
            groups[key[2]] = name

    def observe(self, who: Identity, name: str, group: str) -> None:
        """Reuse authenticated sender and group labels without fetching any media."""
        if who.platform_id != "aiocqhttp":
            return
        if (label := _label(name)) and label != who.user_id:
            self._names.put(
                (who.adapter_id, who.bot_id, who.group_id, who.user_id), label
            )
        if who.group_id and (label := _label(group)) and label != who.group_id:
            self._group((who.adapter_id, who.bot_id, who.group_id, ""), label)

    async def _lookup(self, key: Key, access: Access) -> str:
        if name := self._names.get(key):
            return name
        adapter, bot, group, user = key
        if not user and (name := self._groups.get((adapter, bot), {}).get(group)):
            return name
        account = bot.partition("@")[0]
        if not _QQ_NUMBER.fullmatch(account):
            return ""
        epoch = self._names.epoch

        async def load() -> str:
            try:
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
                        platform = self._platform(adapter, account)
                        if platform is None:
                            return ""
                        client = platform.get_client()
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
                    or self._platform(adapter, account) is not platform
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
                    if user:
                        self._names.put(key, name)
                    else:
                        self._group(key, name)
                    return name
            except asyncio.CancelledError:
                if (task := asyncio.current_task()) and task.cancelling():
                    raise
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
