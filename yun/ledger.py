"""Reconcile exact WebChat and OneBot sources and revoke evidence transactionally."""

import asyncio
import sqlite3
import time
from collections.abc import Callable, Iterable
from itertools import islice
from typing import Any

from astrbot.api import logger

from .db import Database
from .origin import HostTurn, history_status
from .records import composite_sql, erase_staged, stage_erasure


class UnavailableTurn(RuntimeError):
    """The host could not confirm a leased source, but did not withdraw it."""


def revoke(conn: sqlite3.Connection, sources: Iterable[str]) -> int:
    """Cancel affected leases and remove unsupported claims, including summaries.

    Args:
        conn: Writer in an active transaction.
        sources: Evidence UIDs of confirmed withdrawn messages.

    Returns:
        Number of claims removed. Other versions are never reactivated.
    """
    conn.execute("CREATE TEMP TABLE IF NOT EXISTS withdrawn(uid TEXT PRIMARY KEY)")
    conn.execute("DELETE FROM withdrawn")
    conn.executemany(
        "INSERT OR IGNORE INTO withdrawn VALUES (?)", ((s,) for s in sources)
    )
    now = time.time()
    conn.execute(
        "INSERT OR REPLACE INTO erasures SELECT 'turn',uid,? FROM withdrawn", (now,)
    )
    conn.execute(
        "INSERT OR REPLACE INTO erasures SELECT 'evidence',uid,? FROM withdrawn", (now,)
    )
    ids = [r[0] for r in conn.execute("SELECT id FROM evidence WHERE uid IN withdrawn")]
    stage_erasure(conn, [], ids, replay=True)
    # A summary combines text from all sources. Other claims can survive on
    # independent support, even after raw text has aged out of the store.
    conn.execute(
        "INSERT OR IGNORE INTO wipe SELECT m.id FROM memory_sources s "
        "JOIN memories m ON s.memory_id=m.id WHERE s.uid IN withdrawn AND "
        f"({composite_sql('m')} OR NOT EXISTS (SELECT 1 FROM memory_sources keep "
        "WHERE keep.memory_id=m.id AND keep.uid NOT IN withdrawn))"
    )
    # After receipt expiry only durable source IDs remain. Older edited
    # summaries may have the original dependency solely on a prior version.
    conn.execute(
        "INSERT OR IGNORE INTO wipe SELECT id FROM memories WHERE family IN "
        f"(SELECT family FROM memories m WHERE m.id IN wipe AND {composite_sql('m')})"
    )
    conn.execute(
        "UPDATE memories SET revision=revision+1,reason='' WHERE id IN "
        "(SELECT memory_id FROM memory_sources WHERE uid IN withdrawn) AND id NOT IN wipe"
    )
    conn.execute("DELETE FROM memory_sources WHERE uid IN withdrawn")
    conn.execute("DELETE FROM turn_links WHERE uid IN withdrawn")
    conn.execute("DELETE FROM onebot_links WHERE uid IN withdrawn")
    conn.execute("DELETE FROM withdrawn")
    return erase_staged(conn)


class Ledger:
    """Verify linked sources at admission, extraction, retrieval and in small sweeps."""

    def __init__(
        self, context: Any, db: Database, invalidate: Callable[[], None]
    ) -> None:
        self.context, self.db, self.invalidate = context, db, invalidate
        self.enabled = False
        self.cursor = 0
        self._pending: dict[str, None] = {}
        self._drained = 0
        self._writer: asyncio.Task[None] | None = None

    def withdraw(self, address: str) -> None:
        """Schedule one verified notice independently of the bounded capture queue.

        Args:
            address: Opaque, adapter-verified OneBot source key.
        """
        self._pending[address] = None
        if not self._writer or self._writer.done():
            self._writer = asyncio.create_task(self._drain(), name="yun-withdrawals")

    async def _drain(self) -> None:
        while self._pending:
            batch = tuple(islice(self._pending, 128))

            def apply(conn: sqlite3.Connection, keys=batch) -> bool:
                # The notice can win the race against the original message, even
                # before its persona or selected conversation has been resolved.
                now = time.time()
                conn.executemany(
                    "INSERT OR IGNORE INTO erasures VALUES('onebot',?,?)",
                    ((key, now) for key in keys),
                )
                sources = [
                    row[0]
                    for row in conn.execute(
                        f"SELECT uid FROM onebot_links WHERE address IN ({','.join('?' for _ in keys)})",
                        keys,
                    )
                ]
                if sources:
                    revoke(conn, sources)
                return bool(sources)

            for attempt in range(3):
                try:
                    if await self.db.write(apply, changed=False):
                        self.invalidate()
                    break
                except Exception as exc:
                    if attempt == 2:
                        logger.error(
                            "YunJian withdrawal failed (%s)", type(exc).__name__
                        )
                        return
                    await asyncio.sleep(0.1 * (attempt + 1))
            for key in batch:
                self._pending.pop(key, None)
            self._drained += 1

    async def flush(self) -> None:
        """Drain notices before dispatch or shutdown, preserving the writer on timeout."""
        while self._pending:
            if not self._writer or self._writer.done():
                self._writer = asyncio.create_task(
                    self._drain(), name="yun-withdrawals"
                )
            writer = self._writer
            await asyncio.shield(writer)
            if self._pending and self._writer is writer:
                raise UnavailableTurn

    async def withdrawn(self, address: str, *others: str) -> bool:
        """Block delayed OneBot requests before they can seed a new context.

        Args:
            address: Opaque, adapter-verified source key.
            *others: Additional messages required for the same action.

        Returns:
            Whether any source was withdrawn or could not be revalidated.
        """
        keys = tuple(k for k in (address, *others) if k)
        if not keys:
            return False
        marks = ",".join("?" for _ in keys)
        for _ in range(2):
            if any(key in self._pending for key in keys):
                return True
            drained = self._drained
            marked = await self.db.read(
                lambda c: c.execute(
                    f"SELECT 1 FROM erasures WHERE kind='onebot' AND key IN ({marks}) LIMIT 1",
                    keys,
                ).fetchone()
            )
            if marked or any(key in self._pending for key in keys):
                return True
            # A notice may have committed and left the queue while the
            # reader was still returning a snapshot taken before the write.
            if drained == self._drained:
                return False
        return True

    async def load(self) -> None:
        """Initialize the fast path without querying the host at startup."""
        self.enabled = await self.db.read(
            lambda c: bool(c.execute("SELECT 1 FROM turn_links LIMIT 1").fetchone())
        )

    async def current(
        self, link: HostTurn | str | None, request: HostTurn | str | None = None
    ) -> bool:
        """Recheck the user action and, for grants, its original request.

        Args:
            link: Verified WebChat display row, OneBot address, or no binding.
            request: Earlier action on the same platform requiring consent.

        Returns:
            Whether all bound messages are still current.
        """
        if request is not None and type(request) is not type(link):
            return False
        if isinstance(link, str):
            return bool(link) and not await self.withdrawn(
                link, request if isinstance(request, str) else ""
            )
        if not link:
            return True
        self.enabled = True
        turns = (link, request) if isinstance(request, HostTurn) else (link,)
        rows = await history_status(
            self.context, ids=tuple(t.history_id for t in turns)
        )
        return all(rows.get(t.history_id) == (t.origin_hash, True) for t in turns)

    async def verify(
        self,
        *,
        job_id: int = 0,
        memories: tuple[int, ...] = (),
        blocked: set[int] | None = None,
    ) -> bool:
        """Check live source addresses and fail closed on missing or mismatched rows.

        Args:
            job_id: Only sources of this extraction lease.
            memories: Only support for these otherwise authorized candidates.
                With neither argument, advance one bounded maintenance page.
            blocked: Optional destination for affected memory IDs from this batch.

        Returns:
            True when all projected host rows remain independently active.
        """
        if self._pending:
            await self.flush()
        if not self.enabled:
            return True

        dependencies: dict[tuple[int, str], set[int]] = {}

        def select(c: sqlite3.Connection) -> list[tuple[int, str]]:
            sql = "SELECT DISTINCT t.history_id,t.origin_hash FROM turn_links t "
            if job_id:
                rows = c.execute(
                    sql + "JOIN evidence e ON e.uid=t.uid WHERE e.job_id=?", (job_id,)
                )
            elif memories:
                marks = ",".join("?" for _ in memories)
                if blocked is not None:
                    for ident, address, mid in c.execute(
                        "SELECT t.history_id,t.origin_hash,s.memory_id FROM turn_links t "
                        f"JOIN memory_sources s ON s.uid=t.uid WHERE s.memory_id IN ({marks})",
                        memories,
                    ):
                        dependencies.setdefault((ident, address), set()).add(mid)
                    return list(dependencies)
                rows = c.execute(
                    sql
                    + f"JOIN memory_sources s ON s.uid=t.uid WHERE s.memory_id IN ({marks})",
                    memories,
                )
            else:
                rows = c.execute(
                    sql + "WHERE t.history_id>? ORDER BY t.history_id LIMIT 128",
                    (self.cursor,),
                )
            return [(r[0], r[1]) for r in rows]

        links = await self.db.read(select)
        if job_id and not links:
            # Linked jobs disappear as a unit when the lease is revoked.
            return False
        valid = True
        withdrawn: list[tuple[int, str]] = []
        for start in range(0, len(links), 128):
            page = links[start : start + 128]
            active = await history_status(
                self.context, ids=tuple(row[0] for row in page)
            )
            for ident, address in page:
                status = active.get(ident)
                if status != (address, True):
                    valid = False
                    if blocked is not None:
                        blocked.update(dependencies.get((ident, address), ()))
                if status == (address, False):
                    withdrawn.append((ident, address))
        if withdrawn:

            def apply(c: sqlite3.Connection) -> int:
                keys = [
                    row[0]
                    for pair in withdrawn
                    for row in c.execute(
                        "SELECT uid FROM turn_links WHERE history_id=? AND origin_hash=?",
                        pair,
                    )
                ]
                return revoke(c, keys)

            await self.db.write(apply, on_commit=self.invalidate)
        elif job_id and not valid:
            raise UnavailableTurn
        if not job_id and not memories:
            self.cursor = links[-1][0] if len(links) == 128 else 0
        return valid
