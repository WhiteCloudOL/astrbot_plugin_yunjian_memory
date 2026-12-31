"""Verified online snapshots and restore with a live deletion barrier."""

import asyncio
import hashlib
import re
import sqlite3
import time
import uuid
from collections.abc import Callable
from contextlib import closing
from pathlib import Path

from .db import Database, connect, initialize, join_critical
from .ledger import revoke
from .maintenance import prune_retained_data, retention_page
from .records import Config, erase_staged, stage_erasure
from .role_life import install as install_role_life
from .schema import VERSION, install_windows

_NAME = re.compile(r"yj-(\d{18,20})-([0-9a-f]{24})\.sqlite3")
_MIB = 1024 * 1024


async def _filesystem[T](operation: Callable[[], T]) -> T:
    # asyncio cancellation cannot stop the underlying thread. Keep the
    # enclosing backup lock until its filesystem operation has finished.
    return await join_critical(asyncio.create_task(asyncio.to_thread(operation)))


def _hash(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()[:24]


def _check(conn: sqlite3.Connection) -> None:
    if (
        conn.execute("PRAGMA integrity_check(1)").fetchone()[0] != "ok"
        or conn.execute("PRAGMA foreign_key_check").fetchone() is not None
    ):
        raise ValueError("数据库完整性校验失败")


class Backups:
    """Expose local snapshot names only; arbitrary client paths are never opened."""

    def __init__(self, db: Database, config: Config) -> None:
        self.db, self.config = db, config
        self.folder = db.directory / "backups"
        self.lock = asyncio.Lock()

    def _path(self, name: str) -> Path:
        if not _NAME.fullmatch(name) or self.folder.is_symlink():
            raise ValueError("备份名称无效")
        path = self.folder / name
        if (
            path.is_symlink()
            or path.resolve().parent != self.folder
            or not path.is_file()
        ):
            raise ValueError("备份不存在")
        return path

    def _list(self) -> list[dict]:
        if not self.folder.is_dir() or self.folder.resolve() != self.folder:
            return []
        snapshots = []
        for path in sorted(self.folder.iterdir(), reverse=True):
            match = _NAME.fullmatch(path.name)
            if match and path.is_file() and not path.is_symlink():
                snapshots.append(
                    {
                        "name": path.name,
                        "bytes": path.stat().st_size,
                        "created_at": int(match.group(1)) / 1e9,
                    }
                )
        return snapshots

    async def list(self) -> list[dict]:
        """List verified-format files in newest-first order."""
        async with self.lock:
            return await _filesystem(self._list)

    def _prune(self) -> None:
        cutoff = time.time() - self.config["backup_days"] * 86400
        total = 0
        for item in self._list():
            if (
                item["created_at"] < cutoff
                or total + item["bytes"] > self.config["backup_mb"] * _MIB
            ):
                self._path(item["name"]).unlink()
            else:
                total += item["bytes"]

    async def prune(self) -> None:
        """Apply both retention policies even when automatic creation is off."""
        async with self.lock:
            await _filesystem(self._prune)

    def _copy(self, conn: sqlite3.Connection) -> str:
        self.folder.mkdir(mode=0o700, exist_ok=True)
        if self.folder.resolve() != self.folder:
            raise ValueError("备份目录不可为链接")
        size = (
            conn.execute("PRAGMA page_count").fetchone()[0]
            * conn.execute("PRAGMA page_size").fetchone()[0]
        )
        if size > self.config["backup_mb"] * _MIB:
            raise ValueError("备份容量不足，请扩大备份上限")
        temp = self.folder / (uuid.uuid4().hex + ".partial")
        try:
            with closing(connect(temp)) as out:
                conn.backup(out, pages=256, sleep=0.01)
                out.execute("PRAGMA journal_mode=DELETE")
                _check(out)
            name = f"yj-{time.time_ns()}-{_hash(temp)}.sqlite3"
            temp.replace(self.folder / name)
            return name
        finally:
            temp.unlink(missing_ok=True)

    async def create(self) -> str:
        """Create and verify an online SQLite snapshot in a dedicated read lane."""

        async def save() -> str:
            name = await self.db.snapshot(self._copy)
            await asyncio.to_thread(self._prune)
            return name

        async with self.lock:
            return await join_critical(asyncio.create_task(save()))

    async def remove(self, name: str) -> None:
        """Remove exactly one listed local backup after administrator confirmation."""

        def delete() -> None:
            self._path(name).unlink()

        async with self.lock:
            await _filesystem(delete)

    def _restore(self, path: Path, name: str) -> None:
        stored = self._path(name)
        if stored.stat().st_size > self.config["storage_mb"] * _MIB:
            raise ValueError("备份大于当前容量限制")
        if not name.endswith(f"-{_hash(stored)}.sqlite3"):
            raise ValueError("备份校验值不匹配")
        staging = path.with_name(f".restore-{uuid.uuid4().hex}.sqlite3")
        try:
            with (
                closing(connect(stored, readonly=True)) as old,
                closing(connect(staging)) as out,
            ):
                previous = old.execute("PRAGMA user_version").fetchone()[0]
                if (
                    previous not in (9, VERSION)
                    or previous == 9
                    and (
                        not old.execute(
                            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='memories'"
                        ).fetchone()
                        or old.execute(
                            "SELECT 1 FROM sqlite_master WHERE name='role_life'"
                        ).fetchone()
                    )
                ):
                    raise ValueError("备份架构版本不受支持")
                _check(old)
                origin = old.execute(
                    "SELECT value FROM maintenance WHERE key='persona_origin'"
                ).fetchone()
                with closing(connect(path, readonly=True)) as live:
                    local = live.execute(
                        "SELECT value FROM maintenance WHERE key='persona_origin'"
                    ).fetchone()
                if not origin or not local or origin[0] != local[0]:
                    raise ValueError("备份不属于当前记忆库")
                old.backup(out)
            with closing(connect(path)) as live:
                if live.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0]:
                    raise ValueError("记忆库仍有其他连接占用，请稍后重试")
                self._copy(live)
            with closing(connect(staging)) as db:
                db.execute("PRAGMA journal_mode=DELETE")
                db.execute("ATTACH DATABASE ? AS live", (str(path),))
                db.execute("BEGIN IMMEDIATE")
                install_windows(db)
                install_role_life(db)
                db.execute(f"PRAGMA user_version={VERSION}")
                # The live source revision and tombstone ledger is authoritative.
                db.execute("DELETE FROM main.role_life")
                db.execute("INSERT INTO main.role_life SELECT * FROM live.role_life")
                db.execute(
                    "INSERT INTO main.role_life_terms SELECT * FROM live.role_life_terms"
                )
                db.execute(
                    "INSERT OR REPLACE INTO main.erasures SELECT * FROM live.erasures"
                )
                db.execute(
                    "DELETE FROM main.memories WHERE uid IN "
                    "(SELECT key FROM main.erasures WHERE kind='retention')"
                )
                revoked = [
                    row[0]
                    for row in db.execute(
                        "SELECT m.id FROM main.memories m WHERE "
                        "EXISTS (SELECT 1 FROM main.erasures WHERE kind='memory' AND key=m.uid) "
                        "OR EXISTS (SELECT 1 FROM main.erasures WHERE kind='grant' AND key=m.uid||':'||m.audience)"
                    )
                ]
                fragments = [
                    row[0]
                    for row in db.execute(
                        "SELECT e.id FROM main.evidence e JOIN main.erasures r "
                        "ON r.kind='evidence' AND r.key=e.uid"
                    )
                ]
                # A raw tombstone may belong to a shared source. Replaying it
                # must not erase surviving independent claims in the snapshot.
                turn_keys = [
                    row[0]
                    for row in db.execute(
                        "SELECT key FROM main.erasures WHERE kind='turn' UNION "
                        "SELECT l.uid FROM main.onebot_links l JOIN main.erasures e "
                        "ON e.kind='onebot' AND e.key=l.address"
                    )
                ]
                if turn_keys:
                    revoke(db, turn_keys)
                stage_erasure(db, revoked, fragments, replay=True)
                erase_staged(db)
                # Security settings, accounting and current identity bindings never roll back.
                for table in (
                    "pauses",
                    "profiles",
                    "persona_bindings",
                    "quotas",
                    "usage",
                    "activity_days",
                    "failure_counts",
                ):
                    db.execute(f"DELETE FROM main.{table}")
                    db.execute(f"INSERT INTO main.{table} SELECT * FROM live.{table}")
                db.execute(
                    "INSERT OR REPLACE INTO main.maintenance SELECT * FROM live.maintenance "
                    "WHERE key IN ('last_extract_start','next_backup')"
                )
                # A pre-restore browser tab can still hold IDs allocated after
                # this snapshot. Never recycle those IDs for unrelated rows.
                for table, highest in db.execute(
                    "SELECT name,seq FROM live.sqlite_sequence WHERE name IN ('memories','evidence','jobs')"
                ):
                    if not db.execute(
                        "UPDATE main.sqlite_sequence SET seq=max(seq,?) WHERE name=?",
                        (highest, table),
                    ).rowcount:
                        db.execute(
                            "INSERT INTO main.sqlite_sequence(name,seq) VALUES (?,?)",
                            (table, highest),
                        )
                db.execute("DELETE FROM main.decisions")
                db.execute("DELETE FROM main.jobs WHERE state<>'done'")
                db.execute("DELETE FROM main.buffers")
                db.execute("DELETE FROM main.evidence WHERE processed=0")
                now = time.time()
                last = 0
                while last := retention_page(db, last, now, self.config):
                    continue
                while prune_retained_data(db, now, self.config):
                    continue
                db.commit()
                db.execute("DETACH DATABASE live")
                _check(db)
            initialize(staging, self.config["extract_retries"])
            with closing(connect(staging)) as out:
                out.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                _check(out)
            staging.replace(path)
        finally:
            for suffix in ("", "-shm", "-wal", "-journal"):
                staging.with_name(staging.name + suffix).unlink(missing_ok=True)

    async def restore(self, name: str) -> None:
        """Replace the live file only after validation and anti-resurrection replay."""
        async with self.lock:
            await self.db.exclusive(lambda path: self._restore(path, name))
            await _filesystem(self._prune)
