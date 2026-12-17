"""Durable bounded capture queue. Provider calls run outside all SQLite transactions."""

import sqlite3
import time
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, replace

from .access import Identity, digest
from .records import Config, Row, WriteCounts, remember, require_room, source
from .write import Draft, Message, batch_size, collectible, trigger

ADMIN_JOBS = ("reindex", "maintain", "backup", "check", "summarize")


def _message(row: sqlite3.Row) -> Message:
    return Message(row["id"], row["text"], row["at"], row["role"], row["reply_to"])


def _available(conn: sqlite3.Connection, config: Config) -> bool:
    return (
        conn.execute(
            "SELECT count(*) FROM jobs WHERE state IN ('pending','running','failed')"
        ).fetchone()[0]
        < config["queue_limit"]
    )


def enqueue(conn: sqlite3.Connection, kind: str, config: Config, now: float) -> int:
    """Enqueue at most one pending operation of each administrative type."""
    if kind not in ADMIN_JOBS:
        raise ValueError("未知任务")
    row = conn.execute(
        "SELECT id FROM jobs WHERE kind=? AND state IN ('pending','running')",
        (kind,),
    ).fetchone()
    if row:
        return row[0]
    # A full extraction queue must not prevent maintenance from reclaiming
    # storage. Keep at most one failed or live job per administrative type.
    retry = conn.execute(
        "UPDATE jobs SET state='pending',attempts=0,error='',updated_at=?,ready_at=? "
        "WHERE id=(SELECT id FROM jobs WHERE kind=? AND state='failed' LIMIT 1) RETURNING id",
        (now, now, kind),
    ).fetchone()
    if retry:
        return retry[0]
    return int(
        conn.execute(
            "INSERT INTO jobs(kind,created_at,updated_at,ready_at) VALUES (?,?,?,?)",
            (kind, now, now, now),
        ).lastrowid
        or 0
    )


@dataclass(slots=True)
class CaptureProgress:
    """Per-request queue progress, without persistent IDs or message bodies."""

    pending: int = 0
    queued: int = 0
    wait_seconds: int = 0


def schedule(
    conn: sqlite3.Connection,
    thread: str,
    now: float,
    config: Config,
    *,
    force: bool = False,
    progress: CaptureProgress | None = None,
) -> bool:
    """Seal one homogeneous prefix and keep an idle timer for the remaining tail."""
    messages = [
        _message(r)
        for r in conn.execute(
            "SELECT * FROM evidence WHERE thread=? AND processed=0 AND job_id IS NULL "
            "ORDER BY at,id LIMIT 33",
            (thread,),
        )
    ]
    if not messages:
        conn.execute("DELETE FROM buffers WHERE thread=?", (thread,))
        return False
    ready = (
        force
        or messages[-1].at + config["idle_seconds"] <= now
        or trigger(messages, now, config)
    )
    delay = now + 60 if ready else messages[-1].at + config["idle_seconds"]
    sealed = False
    if progress is not None:
        progress.pending = len(messages)
        progress.wait_seconds = max(0, round(delay - now))
    if ready and _available(conn, config):
        batch = messages[: batch_size(messages, config)]
        job_id = conn.execute(
            "INSERT INTO jobs(kind,thread,created_at,updated_at,ready_at) VALUES ('extract',?,?,?,?)",
            (thread, now, now, now),
        ).lastrowid
        conn.executemany(
            "UPDATE evidence SET job_id=? WHERE id=?", ((job_id, m.id) for m in batch)
        )
        sealed = True
        if progress is not None:
            progress.queued += len(batch)
            progress.pending -= len(batch)
            progress.wait_seconds = 0
        if len(batch) == len(messages) and len(messages) < 33:
            conn.execute("DELETE FROM buffers WHERE thread=?", (thread,))
            return True
        delay = now
    conn.execute(
        "INSERT INTO buffers VALUES (?,?) ON CONFLICT(thread) DO UPDATE SET ready_at=excluded.ready_at",
        (thread, delay),
    )
    return sealed


def capture(
    conn: sqlite3.Connection,
    who: Identity,
    message_id: str,
    text: str,
    at: float,
    config: Config,
    *,
    provider: str = "",
    role: str = "user",
    reply_to: str = "",
    progress: CaptureProgress | None = None,
) -> bool:
    """Admit an informative user fragment, enforcing opt-out even on a queued write."""
    if (
        not config["auto_capture"]
        or not who.permitted(config)
        or not collectible(text, role)
        or (role == "image" and not config["image_captions"])
        or conn.execute(
            "SELECT 1 FROM pauses WHERE owner_id=?", (who.owner,)
        ).fetchone()
        or not _available(conn, config)
    ):
        return False
    require_room(conn, config)
    buffered = conn.execute(
        "SELECT count(*) FROM (SELECT 1 FROM buffers LIMIT ?)", (config["queue_limit"],)
    ).fetchone()[0]
    if (
        buffered >= config["queue_limit"]
        and not conn.execute(
            "SELECT 1 FROM buffers WHERE thread=?", (who.thread,)
        ).fetchone()
    ):
        return False
    message = source(
        conn, who, message_id, text, at, role=role, reply_to=reply_to, provider=provider
    )
    if message is None:
        return False
    schedule(conn, who.thread, at, config, progress=progress)
    return True


def tick(conn: sqlite3.Connection, config: Config, now: float) -> None:
    """Schedule due idle segments and periodic operations once per durable interval."""
    if config["auto_capture"]:
        rows = conn.execute(
            "SELECT thread FROM buffers WHERE ready_at<=? ORDER BY ready_at LIMIT 12",
            (now,),
        ).fetchall()
        for row in rows:
            schedule(conn, row[0], now, config)
    for kind, hours in (
        ("maintain", config["maintenance_hours"]),
        ("backup", config["backup_hours"]),
    ):
        if not hours:
            continue
        key = "next_" + kind
        last = conn.execute(
            "SELECT value FROM maintenance WHERE key=?", (key,)
        ).fetchone()
        if last and float(last[0]) > now:
            continue
        if last:
            enqueue(conn, kind, config, now)
        conn.execute(
            "INSERT OR REPLACE INTO maintenance VALUES (?,?)",
            (key, str(now + hours * 3600)),
        )


def claim(conn: sqlite3.Connection, *, extraction: bool, now: float) -> Row | None:
    """Lease one due job. A ticket prevents late provider responses from committing."""
    which = "kind='extract'" if extraction else "kind<>'extract'"
    row = conn.execute(
        f"SELECT * FROM jobs WHERE state='pending' AND {which} AND ready_at<=? "
        "ORDER BY ready_at,id LIMIT 1",
        (now,),
    ).fetchone()
    if row is None:
        return None
    job = dict(row)
    job["ticket"] = uuid.uuid4().hex
    job["attempts"] += 1
    conn.execute(
        "UPDATE jobs SET state='running',attempts=attempts+1,updated_at=?,ticket=? WHERE id=?",
        (now, job["ticket"], job["id"]),
    )
    if extraction:
        rows = conn.execute(
            "SELECT * FROM evidence WHERE job_id=? AND processed=0 ORDER BY at,id",
            (job["id"],),
        ).fetchall()
        if not rows or any(r["thread"] != job["thread"] for r in rows):
            conn.execute("DELETE FROM jobs WHERE id=?", (job["id"],))
            return None
        job["identity"] = Identity.from_row(rows[0])
        job["messages"] = [_message(row) for row in rows]
        job["provider"] = rows[0]["provider"]
        if conn.execute(
            "SELECT 1 FROM pauses WHERE owner_id=?", (job["identity"].owner,)
        ).fetchone():
            conn.execute("DELETE FROM evidence WHERE job_id=?", (job["id"],))
            conn.execute("DELETE FROM jobs WHERE id=?", (job["id"],))
            return None
    return job


def finish(conn: sqlite3.Connection, job: Row, error: str = "") -> None:
    """Release a ticket with bounded backoff; failed jobs remain manually retryable."""
    state = ("failed" if job["attempts"] >= 3 else "pending") if error else "done"
    now = time.time()
    conn.execute(
        "UPDATE jobs SET state=?,updated_at=?,ready_at=?,ticket='',error=? "
        "WHERE id=? AND ticket=? AND state='running'",
        (
            state,
            now,
            now + min(300, 5 ** job["attempts"]),
            error,
            job["id"],
            job["ticket"],
        ),
    )


def commit_batch(
    conn: sqlite3.Connection,
    job: Row,
    drafts: Sequence[Draft],
    config: Config,
    *,
    now: float | None = None,
    counts: WriteCounts | None = None,
) -> int:
    """Commit a completed batch only if every source still exists and the lease is live."""
    if not conn.execute(
        "SELECT 1 FROM jobs WHERE id=? AND ticket=? AND state='running'",
        (job["id"], job["ticket"]),
    ).fetchone():
        return 0
    who: Identity = job["identity"]
    messages: list[Message] = job["messages"]
    expected = {m.id: m for m in messages}
    current = {
        r[0]
        for r in conn.execute(
            "SELECT id FROM evidence WHERE job_id=? AND thread=? AND processed=0",
            (job["id"], who.thread),
        )
    }
    if (
        current != expected.keys()
        or not who.permitted(config)
        or not config["auto_capture"]
        or conn.execute(
            "SELECT 1 FROM pauses WHERE owner_id=?", (who.owner,)
        ).fetchone()
    ):
        conn.execute("DELETE FROM evidence WHERE job_id=?", (job["id"],))
        finish(conn, job)
        return 0
    if not config["image_captions"]:
        conn.execute(
            "DELETE FROM evidence WHERE job_id=? AND role='image'", (job["id"],)
        )
        current.difference_update(m.id for m in messages if m.role == "image")
    require_room(conn, config)
    count = 0
    for draft in drafts:
        if (
            not draft.evidence_ids
            or not current.issuperset(draft.evidence_ids)
            or len(draft.text) > 2000
            or (draft.kind == "summary" and not config["auto_summary"])
        ):
            continue
        ref = expected[draft.evidence_ids[0]]
        if draft.valid_from is None:
            draft = replace(draft, valid_from=ref.at)
        source_kind = "image" if ref.role == "image" else "auto"
        if draft.kind == "summary":
            source_kind = "summary"
        remember(
            conn,
            who,
            draft,
            config,
            source_kind=source_kind,
            counts=counts,
            turn=digest(who.thread, ref.id),
            now=now,
        )
        count += 1
    conn.execute("UPDATE evidence SET processed=1 WHERE job_id=?", (job["id"],))
    finish(conn, job)
    return count


def retry(conn: sqlite3.Connection, job_id: int) -> None:
    """Allow administrators to resubmit only a previously failed operation."""
    if not conn.execute(
        "UPDATE jobs SET state='pending',ready_at=?,updated_at=?,attempts=0,error='' "
        "WHERE id=? AND state='failed'",
        (time.time(), time.time(), job_id),
    ).rowcount:
        raise ValueError("该任务不可重试")
