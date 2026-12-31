"""Bounded SQLite scheduling, hot-reload shutdown, and transactional initialization."""

import asyncio
import sqlite3
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from typing import TypeVar

from .config import DEFAULTS
from .schema import VERSION, create, install_windows

T = TypeVar("T")
Op = Callable[[sqlite3.Connection], T]


async def join_critical[T](worker: asyncio.Future[T]) -> T:
    """Delay cancellation until a submitted operation has reached a safe boundary.

    Args:
        worker: An already scheduled task or executor future for the operation.

    Returns:
        The worker result if the caller was not cancelled.

    Raises:
        asyncio.CancelledError: Cancellation was requested while waiting. Any
            failure of the worker itself takes precedence over caller cancellation.
    """
    cancelled = None
    while not worker.done():
        try:
            await asyncio.shield(worker)
        except asyncio.CancelledError as exc:
            cancelled = exc
    result = worker.result()
    if cancelled is not None:
        raise cancelled
    return result


def connect(path: Path, *, readonly: bool = False) -> sqlite3.Connection:
    """Open one SQLite connection for a worker, with integrity constraints enabled."""
    conn = sqlite3.connect(
        path.as_uri() + "?mode=ro" if readonly else path,
        uri=readonly,
        timeout=4,
        isolation_level=None,
        check_same_thread=False,
        cached_statements=128,
    )
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA temp_store=MEMORY")
    conn.execute("PRAGMA cache_size=-4096")
    if readonly:
        conn.execute("PRAGMA query_only=ON")
    else:
        conn.execute("PRAGMA secure_delete=ON")
        conn.execute("PRAGMA synchronous=FULL")
    return conn


def initialize(path: Path, extract_retries: int = DEFAULTS["extract_retries"]) -> bool:
    """Check a current database or atomically initialize an empty store."""
    from .maintenance import purge_archives
    from .queue import recover
    from .recall.schema import install
    from .role_life import install as install_role_life

    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(connect(path)) as db:
        previous: int = db.execute("PRAGMA user_version").fetchone()[0]
        if (
            previous not in (0, 9, VERSION)
            or previous == 9
            and (
                not db.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='memories'"
                ).fetchone()
                or db.execute(
                    "SELECT 1 FROM sqlite_master WHERE name='role_life'"
                ).fetchone()
            )
        ):
            raise RuntimeError("Unsupported memory database schema")
        if previous and db.execute("PRAGMA quick_check(1)").fetchone()[0] != "ok":
            raise RuntimeError("SQLite quick_check failed")
        try:
            db.execute("PRAGMA journal_mode=WAL").fetchone()
        except sqlite3.OperationalError:
            db.execute("PRAGMA journal_mode=DELETE")
        db.execute("BEGIN IMMEDIATE")
        try:
            if not previous:
                create(db)
            install_windows(db)
            install_role_life(db)
            db.execute(f"PRAGMA user_version={VERSION}")
            db.execute(
                "INSERT OR IGNORE INTO maintenance(key,value) "
                "VALUES('persona_origin', lower(hex(randomblob(16))))"
            )
            db.execute(
                "CREATE INDEX IF NOT EXISTS jobs_recent ON jobs(updated_at DESC,id DESC)"
            )
            fts = install(db)
            purge_archives(db, time.time())
            recover(db, time.time(), extract_retries)
            db.execute("DELETE FROM decisions")
            db.commit()
        except BaseException:
            db.rollback()
            raise
    return fts


class Database:
    """Single writer, two readers and a separate lane for online snapshots.

    Workers own their connections until a barrier drains every outstanding call.
    Cancelling an awaiter cannot release the barrier while SQLite is still busy.
    """

    def __init__(self, directory: Path) -> None:
        self.directory = directory.resolve()
        self.path = self.directory / "memory.sqlite3"
        self.version = 0
        self.fts = False
        self._writer = ThreadPoolExecutor(max_workers=1, thread_name_prefix="yj-write")
        self._readers = ThreadPoolExecutor(max_workers=2, thread_name_prefix="yj-read")
        self._backup = ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="yj-snapshot"
        )
        self._local = threading.local()
        self._connections: list[sqlite3.Connection] = []
        self._generation = 0
        self._limit = asyncio.Semaphore(48)
        self._lock = asyncio.Lock()
        self._pending: set[asyncio.Future] = set()
        self._open = False
        self._closed = False

    async def open(self, *, extract_retries: int = DEFAULTS["extract_retries"]) -> None:
        """Prepare storage before the scheduler or handlers can use it."""
        async with self._lock:
            if self._closed:
                raise RuntimeError("Database is closed")
            if not self._open:
                self.fts = await join_critical(
                    asyncio.get_running_loop().run_in_executor(
                        self._writer, initialize, self.path, extract_retries
                    )
                )
                self._open = True
                self.version += 1

    def _execute(self, fn: Op[T], read: bool, changed: bool, snapshot: bool) -> T:
        if snapshot:
            # FTS5 can retain a stale checksum across integrity checks when
            # another connection updates the index. Isolate maintenance reads.
            conn = connect(self.path, readonly=True)
        else:
            local = self._local
            if getattr(local, "generation", -1) != self._generation:
                local.conn = connect(self.path, readonly=read)
                self._connections.append(local.conn)
                local.generation = self._generation
            conn = local.conn
        try:
            conn.execute("BEGIN" if read else "BEGIN IMMEDIATE")
            value = fn(conn)
            if isinstance(value, sqlite3.Cursor):
                raise TypeError("Return materialized data, not a cursor")
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            if snapshot:
                conn.close()
        if changed:
            self.version += 1
        return value

    def _finish(self, future: asyncio.Future) -> None:
        self._pending.discard(future)
        self._limit.release()
        if not future.cancelled():
            future.exception()

    async def _run(
        self,
        pool: ThreadPoolExecutor,
        fn: Op[T],
        *,
        read: bool,
        changed: bool,
        on_commit: Callable[[], None] | None = None,
    ) -> T:
        await self._limit.acquire()
        try:
            async with self._lock:
                if not self._open or self._closed:
                    raise RuntimeError("Database is not available")
                future = asyncio.get_running_loop().run_in_executor(
                    pool, self._execute, fn, read, changed, pool is self._backup
                )
                self._pending.add(future)
                future.add_done_callback(self._finish)
                if on_commit is not None:
                    # The waiter can time out while the serialized transaction
                    # is queued. Its completion still belongs to the host loop.
                    def committed(done: asyncio.Future[T]) -> None:
                        if not done.cancelled() and done.exception() is None:
                            on_commit()

                    future.add_done_callback(committed)
        except BaseException:
            self._limit.release()
            raise
        return await asyncio.shield(future)

    async def read(self, fn: Op[T]) -> T:
        """Execute a bounded read in a consistent snapshot."""
        return await self._run(self._readers, fn, read=True, changed=False)

    async def write(
        self,
        fn: Op[T],
        *,
        changed: bool = True,
        on_commit: Callable[[], None] | None = None,
    ) -> T:
        """Commit a short synchronous mutation on the serialized writer.

        Args:
            fn: Transaction body on the writer thread.
            changed: Invalidate content caches after a successful commit.
            on_commit: Synchronous host-loop notification, including late commits.

        Returns:
            The materialized result of the transaction.
        """
        return await self._run(
            self._writer, fn, read=False, changed=changed, on_commit=on_commit
        )

    async def snapshot(self, fn: Op[T]) -> T:
        """Perform long read-only work without occupying a foreground reader."""
        return await self._run(self._backup, fn, read=True, changed=False)

    def _disconnect(self) -> None:
        for conn in self._connections:
            conn.close()
        self._connections.clear()
        self._generation += 1

    async def exclusive(self, action: Callable[[Path], T]) -> T:
        """Run a file operation after all connections have been drained and closed."""
        async with self._lock:
            if not self._open or self._closed:
                raise RuntimeError("Database is not available")
            if self._pending:
                await asyncio.shield(
                    asyncio.gather(*self._pending, return_exceptions=True)
                )

            def run() -> T:
                self._disconnect()
                output = action(self.path)
                self.version += 1
                return output

            future = asyncio.get_running_loop().run_in_executor(self._writer, run)
            return await join_critical(future)

    async def close(self) -> None:
        """Join active SQLite calls before disposing of worker threads."""
        async with self._lock:
            if self._closed:
                return
            self._closed = True

            async def drain() -> None:
                if self._pending:
                    await asyncio.gather(*self._pending, return_exceptions=True)
                await asyncio.get_running_loop().run_in_executor(
                    self._writer, self._disconnect
                )
                for pool in (self._readers, self._writer, self._backup):
                    await asyncio.to_thread(
                        pool.shutdown, wait=True, cancel_futures=True
                    )

            await join_critical(asyncio.create_task(drain()))
