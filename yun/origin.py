"""Source addresses for WebChat display records and OneBot withdrawals."""

import re
from dataclasses import dataclass
from typing import Any

from .access import digest

_QQ_ACCOUNT = re.compile(r"[1-9][0-9]{0,19}")


def onebot_address(adapter: str, bot: str, group: str, user: str, message: str) -> str:
    """Identify a physical OneBot message independently of a conversation switch.

    Args:
        adapter: Platform instance from the authenticated host event.
        bot: Numeric login, optionally followed by the stored profile suffix.
        group: Verified group number or the empty string for a friend.
        user: Original author, never the moderator performing the recall.
        message: Signed OneBot ID, or the parent ID for an assistant reply.

    Returns:
        An opaque index key, or an empty string for an ambiguous address.
    """
    login = bot.partition("@")[0]
    if (
        not adapter
        or login == user
        or not _QQ_ACCOUNT.fullmatch(login)
        or not _QQ_ACCOUNT.fullmatch(user)
        or (group and not _QQ_ACCOUNT.fullmatch(group))
        or not re.fullmatch(r"-?[1-9][0-9]{0,19}", message)
    ):
        return ""
    return digest("aiocqhttp", adapter, login, group, user, message)


@dataclass(frozen=True, slots=True)
class HostTurn:
    """A user display row checked against all three host address components."""

    history_id: int
    turn_id: str
    origin_hash: str

    @property
    def key(self) -> str:
        """Return a stable identity even when WebChat regenerates message IDs."""
        return "turn:" + self.origin_hash


async def history_status(
    context: Any,
    *,
    ids: tuple[int, ...] = (),
    turn_id: str = "",
) -> dict[int, tuple[str, bool]]:
    """Project only addresses and liveness for a bounded set of WebChat rows.

    Args:
        context: AstrBot context holding the active conversation store.
        ids: Previously verified numeric history row IDs.
        turn_id: Exact host-supplied turn for a new display record.

    Returns:
        History IDs mapped to address digests and the host's active flag.
    """
    from astrbot.core.db.po import PlatformMessageHistory
    from sqlalchemy import inspect, select

    table = inspect(PlatformMessageHistory).local_table
    c = table.c
    query = select(
        c.id, c.platform_id, c.user_id, c.sender_id, c.turn_id, c.is_active
    ).where(
        c.content["type"].as_string() == "user",
        c.turn_id == turn_id if turn_id else c.id.in_(ids),
    )
    async with context.conversation_manager.db.get_db() as session:
        rows = (await session.execute(query.limit(2 if turn_id else len(ids)))).all()
    return {
        row.id: (
            digest(row.platform_id, row.user_id, row.sender_id, row.turn_id),
            bool(row.is_active),
        )
        for row in rows
    }


@dataclass(frozen=True, slots=True)
class WebOrigin:
    """Minimal authenticated address retained while an event waits for admission."""

    platform: str
    session: str
    sender: str
    turn_id: str

    @classmethod
    def read(cls, event: Any) -> "WebOrigin | None":
        """Read only host-bound extras for WebChat user display records."""
        if event.get_platform_name() != "webchat":
            return None
        turn_id = event.get_extra("turn_id")
        if not turn_id:
            return None
        platform = event.get_extra("view_history_platform_id")
        session = event.get_extra("view_session_id")
        sender = event.get_sender_id()
        if (
            platform not in ("webchat", "webchat_thread")
            or not all(
                isinstance(x, str) and 0 < len(x) <= 256
                for x in (turn_id, session, sender)
            )
            or event.get_session_id() != f"webchat!{sender}!{session}"
        ):
            raise ValueError("无法确认 WebChat 来源")
        return cls(platform, session, sender, turn_id)

    async def bind(self, context: Any) -> HostTurn:
        """Require one exact active host row before using its address."""
        expected = digest(self.platform, self.session, self.sender, self.turn_id)
        rows = await history_status(context, turn_id=self.turn_id)
        if len(rows) != 1 or next(iter(rows.values())) != (expected, True):
            raise ValueError("WebChat 轮次不存在或已撤销")
        return HostTurn(next(iter(rows)), self.turn_id, expected)
