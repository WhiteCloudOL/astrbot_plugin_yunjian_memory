"""Rebuildable search structures. The memories and evidence tables own all data."""

from __future__ import annotations

import asyncio
import sqlite3
from typing import TYPE_CHECKING

from .text import terms

if TYPE_CHECKING:
    from ..db import Database

# Only these fixed table names may enter the SQL templates below.
_SOURCES = (("memory", "memories"), ("evidence", "evidence"))
BANDS = 8

_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS recall_state(
        slot INTEGER PRIMARY KEY CHECK(slot = 1),
        fts INTEGER NOT NULL,
        active INTEGER,
        target INTEGER,
        total INTEGER NOT NULL,
        epoch INTEGER NOT NULL DEFAULT 0
    )""",
    """CREATE TABLE IF NOT EXISTS recall_generation(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        model TEXT NOT NULL,
        fingerprint TEXT NOT NULL DEFAULT '',
        dimension INTEGER NOT NULL DEFAULT 0,
        indexed INTEGER NOT NULL DEFAULT 0,
        bytes INTEGER NOT NULL DEFAULT 0,
        failures INTEGER NOT NULL DEFAULT 0,
        error TEXT NOT NULL DEFAULT '',
        retry_at REAL NOT NULL DEFAULT 0
    )""",
    """CREATE TABLE IF NOT EXISTS recall_pending(
        memory_id INTEGER PRIMARY KEY REFERENCES memories(id) ON DELETE CASCADE
    )""",
    """CREATE TABLE IF NOT EXISTS recall_vectors(
        generation INTEGER NOT NULL REFERENCES recall_generation(id) ON DELETE CASCADE,
        memory_id INTEGER NOT NULL REFERENCES memories(id) ON DELETE CASCADE,
        vector BLOB NOT NULL CHECK(length(vector) > 0 AND length(vector) % 4 = 0),
        PRIMARY KEY(generation,memory_id)
    ) WITHOUT ROWID""",
    """CREATE INDEX IF NOT EXISTS recall_vector_memory
        ON recall_vectors(memory_id,generation)""",
    """CREATE TABLE IF NOT EXISTS recall_buckets(
        generation INTEGER NOT NULL,
        code INTEGER NOT NULL,
        memory_id INTEGER NOT NULL,
        PRIMARY KEY(generation,code,memory_id),
        FOREIGN KEY(generation,memory_id)
            REFERENCES recall_vectors(generation,memory_id) ON DELETE CASCADE
    ) WITHOUT ROWID""",
    """CREATE INDEX IF NOT EXISTS recall_bucket_memory
        ON recall_buckets(generation,memory_id)""",
    """CREATE TRIGGER IF NOT EXISTS recall_vector_add AFTER INSERT ON recall_vectors
        BEGIN
            UPDATE recall_generation SET indexed=indexed+1, bytes=bytes+length(new.vector)
            WHERE id=new.generation;
        END""",
    """CREATE TRIGGER IF NOT EXISTS recall_vector_remove AFTER DELETE ON recall_vectors
        BEGIN
            UPDATE recall_generation SET indexed=indexed-1, bytes=bytes-length(old.vector)
            WHERE id=old.generation;
        END""",
    """CREATE TRIGGER IF NOT EXISTS recall_add AFTER INSERT ON memories
        BEGIN
            UPDATE recall_state SET total=total+1 WHERE slot=1;
            INSERT OR IGNORE INTO recall_pending(memory_id)
                SELECT new.id FROM recall_state WHERE slot=1 AND target IS NOT NULL;
        END""",
    """CREATE TRIGGER IF NOT EXISTS recall_remove AFTER DELETE ON memories
        BEGIN
            UPDATE recall_state SET total=total-1 WHERE slot=1;
        END""",
    """CREATE TRIGGER IF NOT EXISTS recall_change AFTER UPDATE OF text ON memories
        WHEN new.text <> old.text
        BEGIN
            DELETE FROM recall_vectors WHERE memory_id=old.id;
            INSERT OR IGNORE INTO recall_pending(memory_id)
                SELECT new.id FROM recall_state WHERE slot=1 AND target IS NOT NULL;
        END""",
    """CREATE INDEX IF NOT EXISTS recall_audience_time
        ON memories(audience,event_at DESC,id DESC)""",
    """CREATE INDEX IF NOT EXISTS recall_audience_kind
        ON memories(audience,kind,event_at DESC,id DESC)""",
    """CREATE INDEX IF NOT EXISTS recall_audience_slot
        ON memories(audience,attribute,event_at DESC,id DESC)""",
    # A matching second ORDER BY term here would force the SQLite planner
    # to scan the whole audience on every deduplication lookup.
    "DROP INDEX IF EXISTS recall_audience_mention",
    """CREATE INDEX IF NOT EXISTS recall_mentioned
        ON memories(audience,valid_from DESC)""",
    """CREATE INDEX IF NOT EXISTS recall_kind_time
        ON memories(kind,event_at DESC,id DESC)""",
    """CREATE INDEX IF NOT EXISTS recall_time ON memories(event_at DESC,id DESC)""",
    """CREATE INDEX IF NOT EXISTS recall_entity_name
        ON entities(name COLLATE NOCASE,memory_id)""",
    """CREATE INDEX IF NOT EXISTS recall_evidence_links
        ON memory_evidence(evidence_id,memory_id)""",
)


def install(conn: sqlite3.Connection) -> bool:
    """Install or reopen indexes without committing the caller's migration.

    Args:
        conn: A SQLite connection with foreign keys enabled.

    Returns:
        Whether this database uses SQLite FTS5 for text retrieval.
    """
    for sql in _SCHEMA:
        conn.execute(sql)
    modules = {row[0] for row in conn.execute("PRAGMA module_list")}
    fts = "fts5" in modules
    installed = (
        conn.execute(
            "INSERT OR IGNORE INTO recall_state(slot,fts,total) "
            "SELECT 1,?,count(*) FROM memories",
            (fts,),
        ).rowcount
        > 0
    )
    # Keep an existing fallback database searchable across SQLite upgrades.
    was_fts = conn.execute("SELECT fts FROM recall_state WHERE slot=1").fetchone()[0]
    fts = bool(fts and was_fts)
    for label, source in _SOURCES:
        table = f"recall_{label}"
        if fts:
            columns = [
                row[1] for row in conn.execute(f"PRAGMA table_info({table}_fts)")
            ]
            if columns and columns != ["tokens", "partition", "category"]:
                # Only rebuild a derived virtual table. The source rows are untouched.
                conn.execute(f"DROP TABLE {table}_fts")
                installed = True
            conn.execute(
                f"CREATE VIRTUAL TABLE IF NOT EXISTS {table}_fts "
                "USING fts5(tokens, partition, category)"
            )
            if sqlite3.sqlite_version_info >= (3, 42, 0):
                conn.execute(
                    f"INSERT INTO {table}_fts({table}_fts,rank) VALUES('secure-delete',1)"
                )
            conn.execute(
                f"CREATE TRIGGER IF NOT EXISTS {table}_delete AFTER DELETE ON {source} "
                f"BEGIN DELETE FROM {table}_fts WHERE rowid=old.id; END"
            )
            if label == "memory":
                conn.execute(
                    "CREATE TRIGGER IF NOT EXISTS recall_rescope "
                    "AFTER UPDATE OF audience,kind ON memories "
                    "BEGIN UPDATE recall_memory_fts SET partition=new.audience,"
                    "category=new.kind WHERE rowid=new.id; END"
                )
        else:
            conn.execute("DROP TRIGGER IF EXISTS recall_rescope")
            conn.execute(f"DROP TRIGGER IF EXISTS {table}_delete")
            conn.execute(
                f"CREATE TABLE IF NOT EXISTS {table}_terms("
                "term TEXT NOT NULL,"
                f"doc INTEGER NOT NULL REFERENCES {source}(id) ON DELETE CASCADE,"
                "PRIMARY KEY(term,doc)) WITHOUT ROWID"
            )
            conn.execute(
                f"CREATE INDEX IF NOT EXISTS {table}_doc ON {table}_terms(doc)"
            )
    if installed or fts != was_fts:
        conn.execute("UPDATE recall_state SET fts=? WHERE slot=1", (fts,))
        for label, source in _SOURCES:
            for doc, body in conn.execute(f"SELECT id,text FROM {source}"):
                _index(conn, label, doc, body, fts=fts)
    return fts


def _index(
    conn: sqlite3.Connection, label: str, doc: int, body: str, *, fts: bool
) -> None:
    words = terms(body, singles=True)
    if fts:
        origin = (
            "audience,kind FROM memories"
            if label == "memory"
            else "owner_id,role FROM evidence"
        )
        conn.execute(
            f"INSERT OR REPLACE INTO recall_{label}_fts(rowid,tokens,partition,category) "
            f"SELECT id,?,{origin} WHERE id=?",
            (" ".join(words), doc),
        )
    else:
        conn.execute(f"DELETE FROM recall_{label}_terms WHERE doc=?", (doc,))
        # An empty sentinel keeps symbol-only records visible to the integrity check.
        conn.executemany(
            f"INSERT INTO recall_{label}_terms(term,doc) VALUES(?,?)",
            ((word, doc) for word in words or ("",)),
        )


def index_memory(conn: sqlite3.Connection, memory_id: int, text: str) -> None:
    """Update the searchable form of a memory in its write transaction."""
    fts = conn.execute("SELECT fts FROM recall_state WHERE slot=1").fetchone()[0]
    _index(conn, "memory", memory_id, text, fts=fts)


def index_evidence(conn: sqlite3.Connection, evidence_id: int, text: str) -> None:
    """Update the searchable form of one original message in its write transaction."""
    fts = conn.execute("SELECT fts FROM recall_state WHERE slot=1").fetchone()[0]
    _index(conn, "evidence", evidence_id, text, fts=fts)


async def rebuild_text(db: Database, batch_size: int = 256) -> int:
    """Repair live text indexes in short, restartable transactions.

    Args:
        db: Authoritative plugin database.
        batch_size: Maximum source rows in one write transaction.

    Returns:
        Number of memories and evidence snippets indexed.
    """
    batch_size = max(1, min(1024, batch_size))
    total = 0
    for label, source in _SOURCES:
        table = f"recall_{label}_{'fts' if db.fts else 'terms'}"
        column = "rowid" if db.fts else "doc"
        await db.write(
            lambda conn, table=table, source=source, column=column: (
                conn.execute(
                    f"DELETE FROM {table} WHERE {column} NOT IN (SELECT id FROM {source})"
                ).rowcount
            )
        )
        last = 0
        while True:

            def step(
                conn: sqlite3.Connection,
                source=source,
                label=label,
                last=last,
                table=table,
            ) -> tuple[int, int]:
                if db.fts:
                    origin = (
                        "s.audience,s.kind"
                        if label == "memory"
                        else "s.owner_id,s.role"
                    )
                    rows = conn.execute(
                        f"SELECT s.id,s.text,{origin},t.tokens,t.partition,t.category "
                        f"FROM {source} s LEFT JOIN {table} t ON s.id=t.rowid "
                        "WHERE s.id>? ORDER BY s.id LIMIT ?",
                        (last, batch_size),
                    ).fetchall()
                    for doc, body, scope, kind, tokens, partition, category in rows:
                        if (tokens, partition, category) != (
                            " ".join(terms(body, singles=True)),
                            scope,
                            kind,
                        ):
                            _index(conn, label, doc, body, fts=True)
                else:
                    rows = conn.execute(
                        f"SELECT id,text FROM {source} WHERE id>? ORDER BY id LIMIT ?",
                        (last, batch_size),
                    ).fetchall()
                    for doc, body in rows:
                        _index(conn, label, doc, body, fts=False)
                return len(rows), rows[-1][0] if rows else last

            size, last = await db.write(step)
            total += size
            if size < batch_size:
                break
            await asyncio.sleep(0)
        if db.fts:
            # Rebuild postings once per table, without a secure-delete rewrite
            # of the same posting list for each unchanged source record.
            await db.write(
                lambda conn, table=table: (
                    conn.execute(
                        f"INSERT INTO {table}({table}) VALUES('rebuild')"
                    ).rowcount
                )
            )
    return total


async def check_indexes(db: Database) -> dict[str, int]:
    """Count missing references, orphans and malformed vector postings offline.

    Pending embeddings belong to a durable rebuild and are not considered missing.
    This scan belongs in maintenance, never on the foreground search path.
    """

    def check(conn: sqlite3.Connection) -> dict[str, int]:
        result: dict[str, int] = {}
        for label, source in _SOURCES:
            table = f"recall_{label}_{'fts' if db.fts else 'terms'}"
            column = "rowid" if db.fts else "doc"
            result[f"{label}_missing"] = conn.execute(
                f"SELECT count(*) FROM {source} s WHERE NOT EXISTS "
                f"(SELECT 1 FROM {table} t WHERE t.{column}=s.id)"
            ).fetchone()[0]
            result[f"{label}_orphans"] = conn.execute(
                f"SELECT count(DISTINCT t.{column}) FROM {table} t WHERE NOT EXISTS "
                f"(SELECT 1 FROM {source} s WHERE s.id=t.{column})"
            ).fetchone()[0]
            if db.fts:
                owner, kind = (
                    ("audience", "kind") if label == "memory" else ("owner_id", "role")
                )
                result[f"{label}_stale"] = conn.execute(
                    f"SELECT count(*) FROM {source} s JOIN {table} t ON t.rowid=s.id "
                    f"WHERE t.partition IS NOT s.{owner} OR t.category IS NOT s.{kind}"
                ).fetchone()[0]
        target, total = conn.execute(
            "SELECT target,total FROM recall_state WHERE slot=1"
        ).fetchone()
        result["vector_missing"] = (
            conn.execute(
                "SELECT count(*) FROM memories m WHERE NOT EXISTS "
                "(SELECT 1 FROM recall_vectors v WHERE v.memory_id=m.id AND v.generation=?) "
                "AND NOT EXISTS (SELECT 1 FROM recall_pending p WHERE p.memory_id=m.id)",
                (target,),
            ).fetchone()[0]
            if target is not None
            else 0
        )
        result["vector_orphans"] = conn.execute(
            "SELECT count(*) FROM recall_vectors v LEFT JOIN memories m "
            "ON m.id=v.memory_id LEFT JOIN recall_generation g ON g.id=v.generation "
            "WHERE m.id IS NULL OR g.id IS NULL"
        ).fetchone()[0]
        result["vector_invalid"] = conn.execute(
            "SELECT count(*) FROM recall_vectors v JOIN recall_generation g "
            "ON g.id=v.generation WHERE length(v.vector)<>4*g.dimension OR "
            "(SELECT count(*) FROM recall_buckets b WHERE b.generation=v.generation "
            "AND b.memory_id=v.memory_id)<>?",
            (BANDS,),
        ).fetchone()[0]
        other = conn.execute("SELECT count(*) FROM memories").fetchone()[0]
        result["vector_invalid"] += int(total != other)
        return result

    return await db.snapshot(check)
