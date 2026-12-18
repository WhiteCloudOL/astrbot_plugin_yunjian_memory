"""Durable bounded capture queue. Provider calls run outside all SQLite transactions."""

import sqlite3
import time
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date

from .access import Identity, digest
from .origin import HostTurn
from .records import (
    Config,
    Row,
    WriteCounts,
    discard_fragments,
    remember,
    require_room,
    source,
)
from .write import Draft, Message, batch_size, collectible, trigger
from .write.quality import explicit_body
from .write.types import ExtractionStats

REVIEW_ERRORS = (
    "ReviewUnavailable",
    "ReviewTimeout",
    "ReviewProvider",
    "ReviewEmpty",
    "ReviewJSON",
    "ReviewSchema",
    "ReviewEvidence",
)
ADMIN_JOBS = ("reindex", "maintain", "backup", "check", "summarize")


def _message(row: sqlite3.Row) -> Message:
    return Message(
        row["id"],
        row["text"],
        row["at"],
        row["role"],
        row["reply_to"],
        row["provider"],
        row["message_id"],
        row["timezone"],
        row["capture_scope"],
    )


def pending_count(conn: sqlite3.Connection) -> int:
    """Count all open, sealed and leased messages, excluding terminal failures."""
    return conn.execute(
        "SELECT count(*) FROM evidence e LEFT JOIN jobs j ON j.id=e.job_id "
        "WHERE e.processed=0 AND (e.job_id IS NULL OR j.state IN ('pending','running'))"
    ).fetchone()[0]


def prepare(
    conn: sqlite3.Connection,
    config: Config,
    now: float,
    *,
    provider_changed: bool = False,
) -> None:
    """Rearm durable windows on startup, restore and configuration changes.

    Old immediate-rule jobs never opt an installation into per-message calls.
    A lease with failed attempts keeps its original retry budget.
    """
    conn.execute(
        "DELETE FROM jobs WHERE kind IN ('instant','extract') AND state='pending' "
        "AND NOT EXISTS (SELECT 1 FROM evidence WHERE job_id=jobs.id AND processed=0)"
    )
    if provider_changed:
        # The previous provider's wait should not block the new one. Keep
        # attempts and terminal failures intact. Claim still enforces quotas.
        conn.execute(
            "UPDATE jobs SET ready_at=? WHERE state='pending' AND kind IN ('extract','instant') "
            f"AND attempts<3 AND ready_at>? AND error IN ('ProviderBackoff',{','.join('?' for _ in REVIEW_ERRORS)})",
            (now, now, *REVIEW_ERRORS),
        )
    if not config["instant_llm"]:
        conn.execute(
            "DELETE FROM jobs WHERE kind='instant' AND state='pending' AND attempts=0"
        )
        conn.execute(
            "UPDATE jobs SET kind='extract' WHERE kind='instant' AND state='pending'"
        )
    conn.execute(
        "INSERT OR REPLACE INTO buffers(thread,ready_at) SELECT DISTINCT thread,? "
        "FROM evidence WHERE processed=0 AND job_id IS NULL",
        (now,),
    )


def cutoff(config: Config, now: float) -> float:
    """Apply the stricter of the pending and raw retention periods."""
    return now - min(config["pending_days"], config["evidence_days"]) * 86400


def _count_failure(
    conn: sqlite3.Connection, category: str, now: float, count: int = 1
) -> None:
    conn.execute(
        "INSERT INTO failure_counts VALUES (?,?,?) ON CONFLICT(category) DO UPDATE "
        "SET total=total+excluded.total,last_at=excluded.last_at",
        (category, count, now),
    )


def recover(conn: sqlite3.Connection, now: float) -> None:
    """Retire exhausted leases on restart or cancellation without resetting attempts."""
    failed = conn.execute(
        "UPDATE jobs SET state='failed',error='Interrupted',ticket='',updated_at=? "
        "WHERE state IN ('running','pending') AND attempts>=3",
        (now,),
    ).rowcount
    if failed:
        _count_failure(conn, "Interrupted", now, failed)
    conn.execute(
        "UPDATE jobs SET state='pending',ticket='',ready_at=? WHERE state='running'",
        (now,),
    )


def reap(conn: sqlite3.Connection, config: Config, now: float) -> bool:
    """Retire one bounded page, preserving only categorized terminal failure totals.

    Expiring a leased source invalidates the whole ticket. Surviving members of
    active batches return to their own buffers. A failed group retires together.
    """
    age = cutoff(config, now)
    failed = {
        r[0]
        for r in conn.execute(
            "SELECT id FROM jobs WHERE state='failed' ORDER BY updated_at DESC,id DESC "
            "LIMIT 16 OFFSET ?",
            (min(128, config["queue_limit"]),),
        )
    }
    failed.update(
        r[0]
        for r in conn.execute(
            "SELECT id FROM jobs WHERE state='failed' AND updated_at<? LIMIT 16", (age,)
        )
    )
    expired = {
        r[0]
        for r in conn.execute(
            "SELECT id FROM evidence WHERE processed=0 AND at<? ORDER BY at,id LIMIT 256",
            (age,),
        )
    }
    over = conn.execute(
        "SELECT id FROM evidence WHERE processed=0 ORDER BY at DESC,id DESC LIMIT 256 OFFSET ?",
        (config["evidence_limit"],),
    ).fetchall()
    expired.update(r[0] for r in over)
    if expired:
        marks = ",".join("?" for _ in expired)
        failed.update(
            r[0]
            for r in conn.execute(
                "SELECT j.id FROM evidence e JOIN jobs j ON j.id=e.job_id "
                f"WHERE j.state='failed' AND e.id IN ({marks})",
                tuple(expired),
            )
        )
    for ident in failed:
        expired.update(
            r[0]
            for r in conn.execute(
                "SELECT id FROM evidence WHERE processed=0 AND job_id=?", (ident,)
            )
        )
    if expired:
        _count_failure(conn, "PendingExpired", now, discard_fragments(conn, expired))
    conn.executemany(
        "DELETE FROM jobs WHERE state='failed' AND id=?", ((j,) for j in failed)
    )
    conn.execute(
        "DELETE FROM jobs WHERE id IN (SELECT id FROM jobs WHERE state='done' "
        "AND id<>coalesce((SELECT max(id) FROM jobs WHERE kind='summarize'),0) "
        "ORDER BY updated_at DESC,id DESC LIMIT 512 OFFSET 256)"
    )
    return len(failed) >= 16 or len(expired) >= 256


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


def attach_summary(conn: sqlite3.Connection, job_id: int) -> int:
    """Mark only the current pending backlog, including windows already in flight."""
    attached = conn.execute(
        "UPDATE evidence SET summary_id=? WHERE processed=0 AND summary_id IS NULL "
        "AND (job_id IS NULL OR job_id IN (SELECT id FROM jobs WHERE state IN ('pending','running')))",
        (job_id,),
    ).rowcount
    conn.execute(
        "INSERT INTO job_reports(job_id,total) VALUES(?,?) "
        "ON CONFLICT(job_id) DO UPDATE SET total=total+excluded.total",
        (job_id, attached),
    )
    return attached


def summary_status(conn: sqlite3.Connection, config: Config, *, start: bool) -> str:
    """Describe actual work and the latest outcome without waiting for a provider.

    Args:
        conn: A writer for scheduling, or a reader for progress only.
        config: Current capture, processing and quota policy.
        start: Whether to include as yet unrequested messages in a run.

    Returns:
        Aggregate, body-free status for an administrator.
    """
    rows = conn.execute(
        "SELECT coalesce(j.state,'open') AS state,count(*) AS n,count(e.summary_id) AS assigned "
        "FROM evidence e LEFT JOIN jobs j ON j.id=e.job_id "
        "WHERE e.processed=0 GROUP BY coalesce(j.state,'open')"
    ).fetchall()
    counts = {r["state"]: r["n"] for r in rows}
    available = sum(
        r["n"] - r["assigned"]
        for r in rows
        if r["state"] in {"open", "pending", "running"}
    )
    active = sum(counts.get(k, 0) for k in ("open", "pending", "running"))
    lines = []
    if not config["auto_capture"] or not config["use_llm"]:
        lines.append(
            "自动采集已关闭" if not config["auto_capture"] else "自动模型处理已暂停"
        )
    elif start and available:
        job_id = enqueue(conn, "summarize", config, time.time())
        number = attach_summary(conn, job_id)
        lines.append(f"已安排整理 {number} 条消息，按原有并发和间隔处理")
    elif not active:
        lines.append("没有待整理的新消息，已处理的内容不会重复提交")
    elif start:
        lines.append("已有整理任务，无需重复提交")
    if active:
        lines.append(
            f"等待分窗 {counts.get('open', 0)} · 排队 {counts.get('pending', 0)} · 处理中 {counts.get('running', 0)}"
        )
        if (
            config["daily_calls"]
            and (
                spent := conn.execute(
                    "SELECT calls FROM quotas WHERE day=?", (date.today().isoformat(),)
                ).fetchone()
            )
            and spent[0] >= config["daily_calls"]
        ):
            lines.append("今日请求额度已用完，额度恢复后继续")
    if failed := counts.get("failed"):
        lines.append(f"失败 {failed} 条，可在管理页检查后重试")
    report = conn.execute(
        "SELECT r.*,j.kind FROM job_reports r JOIN jobs j ON r.job_id=j.id "
        "ORDER BY (j.kind='summarize') DESC,j.updated_at DESC,j.id DESC LIMIT 1"
    ).fetchone()
    if report:
        label = "最近整理" if report["kind"] == "summarize" else "最近一批"
        lines.append(
            f"{label} · 已处理 {report['processed']}/{report['total']} 条 · 选中 {report['selected']} 条"
        )
        if report["processed"]:
            lines.append(
                f"新增 {report['added']} · 修订 {report['revised']} · 合并 {report['merged']} · 其中摘要 {report['summaries']}"
            )
            if report["limited"]:
                lines.append(f"超出每窗上限 {report['limited']} 项")
            if report["invalid"]:
                prefix = "部分采纳 · " if report["selected"] else ""
                lines.append(f"{prefix}引用未通过核验 {report['invalid']} 条")
            if report["filtered"]:
                lines.append(f"低于采信分 {report['filtered']} 项")
            if report["submitted"] and not (
                report["selected"] or report["filtered"] or report["invalid"]
            ):
                lines.append("模型未选中可入库的内容")
        if report["kind"] == "summarize":
            remaining = conn.execute(
                "SELECT count(*) FROM evidence WHERE summary_id=?", (report["job_id"],)
            ).fetchone()[0]
            if missing := report["total"] - report["processed"] - remaining:
                lines.append(f"已撤回、过期或移除 {missing} 条")
    return "\n".join(lines)


@dataclass(slots=True)
class CaptureProgress:
    """Per-request queue progress, without persistent IDs or message bodies."""

    pending: int = 0
    queued: int = 0
    wait_seconds: int = 0
    full: bool = False
    instant: bool = False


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
    # Read one extra source to detect a tail even for a full 100-message window.
    page = config["batch_messages"] + 1
    rows = conn.execute(
        "SELECT * FROM evidence WHERE thread=? AND processed=0 AND job_id IS NULL "
        "ORDER BY summary_id IS NULL,summary_id,at,id LIMIT ?",
        (thread, page),
    ).fetchall()
    if not rows:
        conn.execute("DELETE FROM buffers WHERE thread=?", (thread,))
        return False
    # Keep each administrator snapshot separate from later arrivals.
    request = rows[0]["summary_id"]
    messages = [_message(r) for r in rows if r["summary_id"] == request]
    ready = (
        force
        or request is not None
        or messages[-1].at + config["idle_seconds"] <= now
        or trigger(messages, now, config)
    )
    delay = now + 60 if ready else messages[-1].at + config["idle_seconds"]
    sealed = False
    if progress is not None:
        progress.pending = len(messages)
        progress.wait_seconds = max(0, round(delay - now))
    if ready:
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
        if len(batch) == len(rows) and len(rows) < page:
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
    zone: str = "",
    link: HostTurn | None = None,
    role: str = "user",
    reply_to: str = "",
    progress: CaptureProgress | None = None,
) -> bool:
    """Admit an informative user fragment, enforcing opt-out even on a queued write."""
    if (
        not who.can_capture(config)
        or not collectible(text, role)
        or (role == "image" and not config["image_captions"])
        or conn.execute(
            "SELECT 1 FROM pauses WHERE owner_id=?", (who.owner,)
        ).fetchone()
    ):
        return False
    scope = (
        "session"
        if who.source_session_id in config["isolated_sessions"]
        else config["default_scope"]
    )
    if role == "assistant":
        parent = conn.execute(
            "SELECT capture_scope FROM evidence WHERE thread=? AND message_id=? AND role='user' AND uid=? AND at>=?",
            (
                who.thread,
                reply_to,
                digest(who.thread, link.key if link else reply_to, "user"),
                cutoff(config, at),
            ),
        ).fetchone()
        if not config["capture_replies"] or not parent:
            return False
        # A setting change between the request and its delivery receipt
        # cannot expand the parent's audience.
        if parent[0] == "session" or (parent[0] == "persona_user" and scope == "user"):
            scope = parent[0]
    if scope == "session" and not (who.source_session_id and who.conversation_id):
        return False
    if pending_count(conn) >= config["queue_limit"]:
        if progress is not None:
            progress.full = True
        return False
    require_room(conn, config)
    message = source(
        conn,
        who,
        message_id,
        text,
        at,
        role=role,
        reply_to=reply_to,
        provider=provider,
        zone=zone,
        capture_scope=scope,
        link=link,
    )
    if message is None:
        return False
    if config["instant_llm"]:
        # Text and an existing caption from the same event enter one request.
        existing = conn.execute(
            "SELECT j.id FROM jobs j JOIN evidence e ON e.job_id=j.id "
            "WHERE e.thread=? AND e.message_id=? AND e.provider=? AND e.capture_scope=? AND e.timezone=? AND j.kind='instant' "
            "AND j.state='pending' AND j.attempts=0 AND e.summary_id IS NULL LIMIT 1",
            (
                who.thread,
                reply_to if role == "assistant" else message_id,
                provider[:256],
                scope,
                zone,
            ),
        ).fetchone()
        job_id = (
            existing[0]
            if existing
            else conn.execute(
                "INSERT INTO jobs(kind,thread,created_at,updated_at,ready_at) VALUES ('instant',?,?,?,?)",
                (who.thread, at, at, at),
            ).lastrowid
        )
        conn.execute("UPDATE evidence SET job_id=? WHERE id=?", (job_id, message.id))
        if progress is not None:
            progress.instant = True
            progress.queued += 1
    else:
        schedule(conn, who.thread, at, config, progress=progress)
    return True


def tick(conn: sqlite3.Connection, config: Config, now: float) -> None:
    """Schedule due idle segments and periodic operations once per durable interval."""
    reap(conn, config, now)
    if config["auto_capture"]:
        rows = conn.execute(
            "SELECT thread FROM buffers WHERE ready_at<=? ORDER BY ready_at LIMIT 12",
            (now,),
        ).fetchall()
        for row in rows:
            schedule(conn, row[0], now, config, force=config["instant_llm"])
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


def claim(
    conn: sqlite3.Connection,
    *,
    extraction: bool,
    now: float,
    instant: bool | None = None,
    config: Config | None = None,
) -> Row | None:
    """Lease one due job. A ticket prevents late provider responses from committing."""
    which = "kind NOT IN ('extract','instant')"
    if not extraction and config and not (config["auto_capture"] and config["use_llm"]):
        which += " AND kind!='summarize'"
    if extraction:
        which = (
            "kind IN ('extract','instant')"
            if instant is None
            else ("kind='instant'" if instant else "kind='extract'")
        )
        if config and not (config["auto_capture"] and config["use_llm"]):
            return None
        if config and (cap := config["daily_calls"]):
            spent = conn.execute(
                "SELECT calls FROM quotas WHERE day=?",
                (date.fromtimestamp(now).isoformat(),),
            ).fetchone()
            if spent and spent[0] >= cap:
                return None
        # Job IDs do not preserve source order after a batch split or a mode
        # change. Lease only the thread's earliest live evidence, skipping
        # terminal failures and never overtaking a pending retry.
        which += (
            " AND NOT EXISTS (SELECT 1 FROM jobs prior WHERE prior.thread=jobs.thread AND prior.state='running') "
            "AND jobs.id=(SELECT e.job_id FROM evidence e LEFT JOIN jobs j ON e.job_id=j.id "
            "WHERE e.thread=jobs.thread AND e.processed=0 AND (e.job_id IS NULL OR j.state!='failed') "
            "ORDER BY e.id LIMIT 1)"
        )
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
        if config and job["kind"] == "extract" and len(rows) > 1:
            # Old sealed windows can exceed a new limit or span two providers.
            # Keep the tail sealed and retain attempts even when it splits again.
            size = batch_size([_message(r) for r in rows], config)
            if size < len(rows):
                tail = conn.execute(
                    "INSERT INTO jobs(kind,thread,attempts,created_at,updated_at,ready_at) VALUES ('extract',?,?,?,?,?)",
                    (job["thread"], job["attempts"] - 1, job["created_at"], now, now),
                ).lastrowid
                conn.executemany(
                    "UPDATE evidence SET job_id=? WHERE id=?",
                    ((tail, r["id"]) for r in rows[size:]),
                )
                rows = rows[:size]
        job["identity"] = Identity.from_row(rows[0])
        job["messages"] = [_message(row) for row in rows]
        job["provider"] = rows[0]["provider"]
        job["linked"] = any(r["turn_id"] for r in rows)
        if (
            conn.execute(
                "SELECT 1 FROM pauses WHERE owner_id=?", (job["identity"].owner,)
            ).fetchone()
            or config
            and not job["identity"].can_capture(config)
        ):
            discard_fragments(conn, (r["id"] for r in rows))
            return None
        if rows[0]["capture_scope"] == "session" and not (
            rows[0]["conversation_id"] and rows[0]["source_session_id"]
        ):
            # An old queue entry with no reliable window cannot be widened on upgrade.
            finish(conn, job, "UnconfirmedWindow", config=config)
            return None
        if config:
            expired = [r["id"] for r in rows if r["at"] < cutoff(config, now)]
            if expired:
                removed = discard_fragments(conn, expired)
                _count_failure(conn, "PendingExpired", now, removed)
                return None
            if not config["capture_replies"] and (
                replies := [r["id"] for r in rows if r["role"] == "assistant"]
            ):
                discard_fragments(conn, replies)
                return None
            if not config["image_captions"] and (
                images := [r["id"] for r in rows if r["role"] == "image"]
            ):
                discard_fragments(conn, images)
                return None
    return job


def defer_unsent(conn: sqlite3.Connection, job: Row, delay: float) -> None:
    """Release an unsent request without consuming an extraction attempt."""
    now = time.time()
    conn.execute(
        "UPDATE jobs SET state='pending',attempts=max(0,attempts-1),updated_at=?,ready_at=?,ticket='',error='ProviderBackoff' "
        "WHERE id=? AND ticket=? AND state='running'",
        (now, now + max(1, min(3600, delay)), job["id"], job["ticket"]),
    )


def finish(
    conn: sqlite3.Connection, job: Row, error: str = "", *, config: Config | None = None
) -> None:
    """Release a ticket with bounded backoff; failed jobs remain manually retryable."""
    state = (
        (
            "failed"
            if job["attempts"] >= 3 or error == "UnconfirmedWindow"
            else "pending"
        )
        if error
        else "done"
    )
    now = time.time()
    if error:
        error = (
            error
            if error
            in {
                "TimeoutError",
                "OperationalError",
                "IntegrityError",
                "OSError",
                "ValueError",
                "RuntimeError",
                "CancelledError",
                "Interrupted",
                "UnavailableTurn",
                "UnconfirmedWindow",
                *REVIEW_ERRORS,
            }
            else "OtherError"
        )
    updated = conn.execute(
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
    if updated.rowcount and state == "failed":
        _count_failure(conn, error, now)
        # A burst of failures can outrun the periodic maintenance page.
        if config is not None:
            reap(conn, config, now)


def dispatchable(conn: sqlite3.Connection, job: Row, config: Config) -> bool:
    """Revalidate a leased window after rate limiting and before sharing text."""
    who = job["identity"]
    if not config["use_llm"] or not who.can_capture(config):
        return False
    if any(
        (m.role == "assistant" and not config["capture_replies"])
        or (m.role == "image" and not config["image_captions"])
        for m in job["messages"]
    ):
        return False
    rows = conn.execute(
        "SELECT e.id,e.text,e.at,e.role,e.reply_to,e.provider,e.message_id,e.timezone,e.capture_scope FROM jobs j "
        "JOIN evidence e ON e.job_id=j.id AND e.thread=j.thread "
        "WHERE j.id=? AND j.ticket=? AND j.state='running' AND j.thread=? AND e.processed=0 "
        "AND NOT EXISTS(SELECT 1 FROM pauses WHERE owner_id=?) ORDER BY e.at,e.id",
        (job["id"], job["ticket"], who.thread, who.owner),
    )
    return [_message(r) for r in rows] == job["messages"] and job["messages"][
        0
    ].at >= cutoff(config, time.time())


def commit_batch(
    conn: sqlite3.Connection,
    job: Row,
    drafts: Sequence[Draft],
    config: Config,
    *,
    now: float | None = None,
    counts: WriteCounts | None = None,
    stats: ExtractionStats | None = None,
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
    snapshot = {
        r["id"]: _message(r)
        for r in conn.execute(
            "SELECT id,text,at,role,reply_to,provider,message_id,timezone,capture_scope FROM evidence WHERE job_id=? AND thread=? AND processed=0",
            (job["id"], who.thread),
        )
    }
    current = set(snapshot)
    if (
        snapshot != expected
        or not who.can_capture(config)
        or conn.execute(
            "SELECT 1 FROM pauses WHERE owner_id=?", (who.owner,)
        ).fetchone()
    ):
        if current:
            discard_fragments(conn, current)
        finish(conn, job)
        return 0
    timestamp = time.time() if now is None else now
    expired = [m.id for m in messages if m.at < cutoff(config, timestamp)]
    if expired:
        removed = discard_fragments(conn, expired)
        _count_failure(conn, "PendingExpired", timestamp, removed)
        return 0
    if not config["use_llm"] or (
        job["kind"] == "instant" and not config["instant_llm"]
    ):
        conn.execute("DELETE FROM jobs WHERE id=?", (job["id"],))
        schedule(conn, who.thread, timestamp, config)
        return 0
    if not config["capture_replies"] and (
        replies := [m.id for m in messages if m.role == "assistant"]
    ):
        discard_fragments(conn, replies)
        return 0
    if not config["image_captions"]:
        conn.execute(
            "DELETE FROM evidence WHERE job_id=? AND role='image'", (job["id"],)
        )
        current.difference_update(m.id for m in messages if m.role == "image")
    require_room(conn, config)
    counts = counts or WriteCounts()
    stats = stats or ExtractionStats()
    summaries = 0
    count = 0
    automated = 0
    applied: set[tuple[int, str]] = set()
    selected_ids: set[int] = set()
    for draft in drafts:
        if (
            not draft.evidence_ids
            or not current.issuperset(draft.evidence_ids)
            or len(draft.text) > 2000
            or (draft.kind == "summary" and not config["auto_summary"])
        ):
            continue
        ref = expected[draft.evidence_ids[0]]
        if ref.capture_scope not in ("session", "persona_user", "user") or any(
            expected[k].capture_scope != ref.capture_scope for k in draft.evidence_ids
        ):
            continue
        if (ref.id, draft.text) in applied or (
            draft.pinned
            and (ref.role != "user" or explicit_body(ref.text) != draft.text)
        ):
            continue
        if not (draft.model_reviewed or draft.pinned):
            continue
        applied.add((ref.id, draft.text))
        if draft.valid_from is None:
            draft = replace(draft, valid_from=ref.at)
        roles = {expected[key].role for key in draft.evidence_ids}
        if (
            (
                draft.subject in {"assistant", "dialogue", "reported"}
                and (
                    draft.kind
                    not in {
                        "working",
                        "status",
                        "emotion",
                        "episode",
                        "important",
                        "summary",
                    }
                    or draft.attribute
                    or draft.value
                    or draft.plan_status
                    or draft.pinned
                )
            )
            or (
                draft.kind == "summary"
                and (len(set(draft.evidence_ids)) < 2 or "image" in roles)
            )
            or "assistant" in roles
            and (
                draft.subject not in {"assistant", "dialogue"}
                or draft.attribute
                or draft.pinned
            )
            or "assistant" not in roles
            and draft.subject in {"assistant", "dialogue"}
            or (draft.subject == "assistant" and roles != {"assistant"})
            or (
                draft.subject == "dialogue"
                and (roles != {"user", "assistant"} or draft.kind != "summary")
            )
        ):
            continue
        if not draft.pinned:
            if automated >= config["extract_limit"]:
                stats.limited += 1
                continue
            automated += 1
            selected_ids.update(draft.evidence_ids)
        source_kind = ref.role if ref.role in {"image", "assistant"} else "auto"
        if draft.kind == "summary":
            source_kind = "summary"
            summaries += 1
        remember(
            conn,
            who,
            draft,
            config,
            source_kind=source_kind,
            scope="persona_user"
            if draft.subject in {"assistant", "dialogue"}
            and ref.capture_scope == "user"
            else ref.capture_scope,
            counts=counts,
            turn=digest(who.thread, ref.id),
            now=now,
        )
        count += 1
    # Commit both reports with the facts, under the same still-live ticket.
    # A command may have assigned a run while this provider call was in flight.
    request = conn.execute(
        "SELECT summary_id FROM evidence WHERE job_id=? LIMIT 1", (job["id"],)
    ).fetchone()
    conn.execute(
        "INSERT INTO job_reports(job_id,total) VALUES(?,?)", (job["id"], len(messages))
    )
    conn.execute(
        "UPDATE job_reports SET processed=processed+?,submitted=submitted+?,selected=selected+?,"
        "filtered=filtered+?,invalid=invalid+?,added=added+?,revised=revised+?,merged=merged+?,summaries=summaries+?,"
        "limited=limited+?,first_at=min(coalesce(first_at,?),?),last_at=max(coalesce(last_at,?),?) "
        "WHERE job_id IN (?,?)",
        (
            len(messages),
            stats.submitted,
            len(selected_ids),
            stats.model_filtered,
            stats.invalid_sources + stats.omitted_parts,
            counts.added,
            counts.revised,
            counts.merged,
            summaries,
            stats.limited,
            messages[0].at,
            messages[0].at,
            messages[-1].at,
            messages[-1].at,
            job["id"],
            request[0] if request else None,
        ),
    )
    conn.execute(
        "UPDATE evidence SET processed=1,summary_id=NULL WHERE job_id=?", (job["id"],)
    )
    finish(conn, job)
    return count


def retry(conn: sqlite3.Connection, job_id: int, config: Config) -> None:
    """Recheck capacity, live admission, pause status and age before explicit retry."""
    job = conn.execute(
        "SELECT kind FROM jobs WHERE id=? AND state='failed'", (job_id,)
    ).fetchone()
    if not job:
        raise ValueError("该任务不可重试")
    if job[0] in ("extract", "instant"):
        rows = conn.execute(
            "SELECT * FROM evidence WHERE job_id=? AND processed=0", (job_id,)
        ).fetchall()
        if pending_count(conn) + len(rows) > config["queue_limit"]:
            raise ValueError("活跃队列已满")
        if not rows or any(
            not Identity.from_row(row).can_capture(config)
            or (
                row["capture_scope"] == "session"
                and not (row["conversation_id"] and row["source_session_id"])
            )
            or row["at"] < cutoff(config, time.time())
            or conn.execute(
                "SELECT 1 FROM pauses WHERE owner_id=?", (row["owner_id"],)
            ).fetchone()
            for row in rows
        ):
            raise ValueError("来源已过期、暂停或不再允许采集")
    if job[0] == "instant" and not config["instant_llm"]:
        conn.execute("UPDATE jobs SET kind='extract' WHERE id=?", (job_id,))
    if not conn.execute(
        "UPDATE jobs SET state='pending',ready_at=?,updated_at=?,attempts=0,error='' "
        "WHERE id=? AND state='failed'",
        (time.time(), time.time(), job_id),
    ).rowcount:
        raise ValueError("该任务不可重试")
