"""Durable bounded capture queue. Provider calls run outside all SQLite transactions."""

import sqlite3
import time
import uuid
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date

from .access import IDENTITY, Identity, digest
from .config import DEFAULTS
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
from .write import Draft, Message, batch_size, clean, collectible, trigger
from .write.quality import explicit_body, speaker_label
from .write.types import ExtractionStats

REVIEW_ERRORS = (
    "ReviewUnavailable",
    "ReviewTimeout",
    "ReviewContext",
    "ReviewProvider",
    "ReviewEmpty",
    "ReviewJSON",
    "ReviewSchema",
    "ReviewEvidence",
    "ReviewTruncated",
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
        Identity.from_row(row),
        row["label"],
        row["mention"],
        clock_known=bool(row["clock_known"]),
    )


def _bucket(who: Identity, config: Config) -> str:
    if config["auto_summary"] and not config["instant_llm"]:
        return who.window
    return who.thread


def _denied(
    conn: sqlite3.Connection, rows: Sequence[sqlite3.Row], config: Config | None
) -> list[int]:
    owners = {row["owner_id"] for row in rows}
    paused = {
        r[0]
        for r in conn.execute(
            f"SELECT owner_id FROM pauses WHERE owner_id IN ({','.join('?' for _ in owners)})",
            tuple(owners),
        )
    }
    denied = []
    for row in rows:
        who = Identity.from_row(row)
        if (
            who.owner != row["owner_id"]
            or who.thread != row["thread"]
            or row["bucket"] not in (who.thread, who.window)
            or who.owner in paused
            or (config and not who.can_capture(config))
        ):
            denied.append(row["id"])
    return denied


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

    A lease with failed attempts keeps its original retry budget.
    """
    recover(conn, now, config["extract_retries"])
    conn.execute(
        "DELETE FROM jobs WHERE kind IN ('instant','extract') AND state='pending' "
        "AND NOT EXISTS (SELECT 1 FROM evidence WHERE job_id=jobs.id AND processed=0)"
    )
    if provider_changed:
        # The previous provider's wait should not block the new one. Keep
        # attempts and terminal failures intact. Claim still enforces quotas.
        conn.execute(
            "UPDATE jobs SET ready_at=? WHERE state='pending' AND kind IN ('extract','instant') "
            f"AND ready_at>? AND error IN ('ProviderBackoff',{','.join('?' for _ in REVIEW_ERRORS)})",
            (now, now, *REVIEW_ERRORS),
        )
    if not config["instant_llm"]:
        conn.execute(
            "DELETE FROM jobs WHERE kind='instant' AND state='pending' AND attempts=0"
        )
        conn.execute(
            "UPDATE jobs SET kind='extract' WHERE kind='instant' AND state='pending'"
        )
    # Keep sealed jobs and their retry budgets intact. Only open inputs
    # follow a change in grouping mode.
    conn.execute(
        "INSERT OR IGNORE INTO window_inputs(evidence_id,bucket) "
        "SELECT id,thread FROM evidence WHERE processed=0"
    )
    opened = conn.execute(
        f"SELECT id,bucket,{','.join(IDENTITY)} FROM pending_window WHERE job_id IS NULL"
    ).fetchall()
    conn.executemany(
        "UPDATE window_inputs SET bucket=? WHERE evidence_id=?",
        (
            (bucket, r["id"])
            for r in opened
            if (bucket := _bucket(Identity.from_row(r), config)) != r["bucket"]
        ),
    )
    conn.execute("DELETE FROM buffers")
    conn.execute(
        "INSERT INTO buffers(thread,ready_at) SELECT DISTINCT bucket,? "
        "FROM pending_window WHERE job_id IS NULL",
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


def recover(
    conn: sqlite3.Connection,
    now: float,
    extract_retries: int = DEFAULTS["extract_retries"],
) -> None:
    """Retire exhausted leases on restart or cancellation without resetting attempts."""
    failed = conn.execute(
        "UPDATE jobs SET state='failed',error=CASE WHEN state='pending' AND error<>'' "
        "THEN error ELSE 'Interrupted' END,ticket='',updated_at=? "
        "WHERE state IN ('running','pending') AND attempts >= "
        "CASE WHEN kind IN ('extract','instant') THEN ? ELSE 3 END RETURNING error",
        (now, extract_retries + 1),
    )
    for error, count in Counter(r[0] for r in failed).items():
        _count_failure(conn, error, now, count)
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
            reasons = dict(
                conn.execute(
                    "SELECT reason,n FROM job_review WHERE job_id=?",
                    (report["job_id"],),
                )
            )
            if covered := reasons.pop("covered", 0):
                lines.append(f"来源重叠 {covered} 项")
            skipped = sum(reasons.values())
            if skipped:
                lines.append(f"核验跳过 {skipped} 项候选，详情见后台任务")
            if skipped < report["invalid"]:
                lines.append(f"历史核验计数 {report['invalid'] - skipped}")
            if report["filtered"]:
                lines.append(f"低于采信分 {report['filtered']} 项")
            if report["submitted"] and not (
                report["selected"]
                or report["filtered"]
                or report["invalid"]
                or report["added"]
                or report["merged"]
                or report["revised"]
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
        "SELECT * FROM pending_window WHERE bucket=? AND job_id IS NULL "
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
    delay = min(
        messages[-1].at + config["idle_seconds"],
        messages[0].at + (config["max_window_seconds"] or config["idle_seconds"]),
    )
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
    label: str = "",
    mention: str = "",
    clock_known: bool = True,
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
    if role == "assistant":
        parent = conn.execute(
            "SELECT 1 FROM evidence WHERE thread=? AND message_id=? AND role='user' AND uid=? AND at>=?",
            (
                who.thread,
                reply_to,
                digest(who.thread, link.key if link else reply_to, "user"),
                cutoff(config, at),
            ),
        ).fetchone()
        if not config["capture_replies"] or not parent:
            return False
    full = pending_count(conn) >= config["queue_limit"]
    message = None
    if not full:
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
            clock_known=clock_known,
            link=link,
        )
    if message is None:
        # Passive capture may precede provider selection. Complete only this
        # exact source, never redirect a resolved provider or an active lease.
        if role == "user" and provider and not config["extract_provider"]:
            updated = conn.execute(
                "UPDATE evidence SET provider=? WHERE uid=? AND message_id=? AND at=? "
                "AND text=? AND timezone=? AND provider='' AND processed=0 AND role='user' "
                "AND (job_id IS NULL OR EXISTS (SELECT 1 FROM jobs j "
                "WHERE j.id=evidence.job_id AND j.state='pending'))",
                (
                    provider[:256],
                    digest(who.thread, link.key if link else message_id, "user"),
                    message_id,
                    at,
                    clean(text),
                    zone,
                ),
            )
            if updated.rowcount:
                return False
        if full and progress is not None:
            progress.full = True
        return False
    bucket = _bucket(who, config)
    conn.execute(
        "INSERT INTO window_inputs(evidence_id,bucket,label,mention) VALUES (?,?,?,?)",
        (
            message.id,
            bucket,
            speaker_label(label, who.user_id) if role == "user" else "",
            mention,
        ),
    )
    if config["instant_llm"]:
        # Text and an existing caption from the same event enter one request.
        existing = conn.execute(
            "SELECT j.id FROM jobs j JOIN evidence e ON e.job_id=j.id "
            "WHERE e.thread=? AND e.message_id=? AND e.provider=? AND e.timezone=? AND j.kind='instant' "
            "AND j.state='pending' AND j.attempts=0 AND e.summary_id IS NULL LIMIT 1",
            (
                who.thread,
                reply_to if role == "assistant" else message_id,
                provider[:256],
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
        schedule(conn, bucket, at, config, progress=progress)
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
        # terminal failures and never overtaking a pending retry. A sealed
        # group window can survive a switch to individual jobs (or vice
        # versa), so serialize overlapping actors across the two buckets too.
        # Order by the indexed window key to stop on the first live row.
        # CROSS JOIN keeps the second check local to these actors, instead
        # of scanning all pending jobs for every eligible thread.
        which += (
            " AND NOT EXISTS (SELECT 1 FROM jobs prior WHERE prior.thread=jobs.thread AND prior.state='running') "
            "AND jobs.id=(SELECT e.job_id FROM window_inputs w JOIN evidence e ON e.id=w.evidence_id "
            "LEFT JOIN jobs j ON e.job_id=j.id "
            "WHERE w.bucket=jobs.thread AND e.processed=0 AND (e.job_id IS NULL OR j.state!='failed') "
            "ORDER BY w.evidence_id LIMIT 1) "
            "AND NOT EXISTS (SELECT 1 FROM evidence older CROSS JOIN jobs j ON j.id=older.job_id "
            "WHERE older.thread IN (SELECT thread FROM evidence WHERE job_id=jobs.id AND processed=0) "
            "AND older.processed=0 AND j.thread<>jobs.thread AND (j.state='running' "
            "OR (j.state='pending' AND older.id<(SELECT min(id) FROM evidence WHERE job_id=jobs.id))))"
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
        conn.execute("DELETE FROM job_review WHERE job_id=?", (job["id"],))
        rows = conn.execute(
            "SELECT * FROM pending_window WHERE job_id=? ORDER BY at,id",
            (job["id"],),
        ).fetchall()
        if not rows or any(r["bucket"] != job["thread"] for r in rows):
            conn.execute("DELETE FROM jobs WHERE id=?", (job["id"],))
            return None
        if config and job["kind"] == "extract" and len(rows) > 1:
            # Old sealed windows can exceed a new limit or span two providers.
            # Keep the retry budget and provider correction on both halves.
            size = batch_size([_message(r) for r in rows], config)
            if size < len(rows):
                tail = conn.execute(
                    "INSERT INTO jobs(kind,thread,attempts,created_at,updated_at,ready_at,error) "
                    "VALUES ('extract',?,?,?,?,?,?)",
                    (
                        job["thread"],
                        job["attempts"] - 1,
                        job["created_at"],
                        now,
                        now,
                        job["error"],
                    ),
                ).lastrowid
                conn.executemany(
                    "UPDATE evidence SET job_id=? WHERE id=?",
                    ((tail, r["id"]) for r in rows[size:]),
                )
                rows = rows[:size]
                conn.execute(
                    "UPDATE job_reports SET total=?,first_at=?,last_at=? WHERE job_id=?",
                    (size, rows[0]["at"], rows[-1]["at"], job["id"]),
                )
        job["identity"] = Identity.from_row(rows[0])
        job["messages"] = [_message(row) for row in rows]
        job["provider"] = rows[0]["provider"]
        job["linked"] = any(r["turn_id"] for r in rows)
        if denied := _denied(conn, rows, config):
            discard_fragments(conn, denied)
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
    """Release an unsent request without losing the previous retry instruction."""
    now = time.time()
    conn.execute(
        "UPDATE jobs SET state='pending',attempts=max(0,attempts-1),updated_at=?,ready_at=?,ticket='',"
        "error=CASE WHEN error='' THEN 'ProviderBackoff' ELSE error END "
        "WHERE id=? AND ticket=? AND state='running'",
        (now, now + max(1, min(3600, delay)), job["id"], job["ticket"]),
    )


def finish(
    conn: sqlite3.Connection,
    job: Row,
    error: str = "",
    *,
    config: Config | None = None,
    review: Mapping[str, int] | None = None,
) -> None:
    """Release a ticket with bounded backoff; failed jobs remain manually retryable."""
    max_attempts = (
        (config or DEFAULTS)["extract_retries"] + 1
        if job["kind"] in ("instant", "extract")
        else 3
    )
    state = "done"
    if error:
        # Replaying identical evidence cannot fix a context overflow.
        exhausted = error == "ReviewContext" or job["attempts"] >= max_attempts
        state = "failed" if exhausted else "pending"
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
            now + min(300, 5 ** min(job["attempts"], 4)),
            error,
            job["id"],
            job["ticket"],
        ),
    )
    if updated.rowcount and error and (messages := job.get("messages")):
        conn.execute(
            "INSERT INTO job_reports(job_id,total,first_at,last_at) VALUES(?,?,?,?) "
            "ON CONFLICT(job_id) DO UPDATE SET "
            "total=excluded.total,first_at=excluded.first_at,last_at=excluded.last_at",
            (job["id"], len(messages), messages[0].at, messages[-1].at),
        )
    if updated.rowcount and error and review:
        conn.execute("DELETE FROM job_review WHERE job_id=?", (job["id"],))
        conn.executemany(
            "INSERT INTO job_review(job_id,reason,n) VALUES(?,?,?)",
            (
                (job["id"], reason, n)
                for reason, n in review.items()
                if reason
                in {
                    "source",
                    "identity",
                    "number",
                    "time",
                    "state",
                    "topic",
                    "overlap",
                    "content",
                    "format",
                    "score",
                }
                and n > 0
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
        "SELECT e.* FROM jobs j JOIN pending_window e ON e.job_id=j.id AND e.bucket=j.thread "
        "WHERE j.id=? AND j.ticket=? AND j.state='running' AND j.thread=? ORDER BY e.at,e.id",
        (job["id"], job["ticket"], job["thread"]),
    ).fetchall()
    return (
        not _denied(conn, rows, config)
        and [_message(r) for r in rows] == job["messages"]
        and job["messages"][0].at >= cutoff(config, time.time())
    )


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
    messages: list[Message] = job["messages"]
    expected = {m.id: m for m in messages}
    rows = conn.execute(
        "SELECT * FROM pending_window WHERE job_id=? AND bucket=?",
        (job["id"], job["thread"]),
    ).fetchall()
    snapshot = {r["id"]: _message(r) for r in rows}
    current = set(snapshot)
    if denied := _denied(conn, rows, config):
        discard_fragments(conn, denied)
        return 0
    if snapshot != expected:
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
        schedule(conn, job["thread"], timestamp, config)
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
    window_ids = tuple(
        m.id
        for m in messages
        if m.role in {"user", "assistant"}
        and not (m.role == "user" and explicit_body(m.text) is not None)
    )
    for draft in drafts:
        origin = draft.origin_ids
        if (
            not origin
            or not current.issuperset(origin)
            or len(draft.text) > 2000
            or (draft.kind == "summary" and not config["auto_summary"])
        ):
            continue
        # A missing optional quotation with one valid reference produces a
        # context-only note for that speaker. Unlocated references still use
        # the entire submitted window. Neither form can authorize a slot.
        if draft.window_ids and (
            (
                origin != window_ids
                and not (
                    len(origin) == 1
                    and origin[0] in window_ids
                    and draft.kind == "episode"
                )
            )
            or draft.evidence_ids
            or draft.pinned
            or draft.kind not in {"episode", "summary"}
            or draft.subject not in {"context", "reported", "assistant", "dialogue"}
            or draft.attribute
            or draft.value
            or draft.entities
            or draft.plan_status
        ):
            continue
        # Source order, never model output order, determines attribution.
        parts = [m for m in messages if m.id in origin]
        ref = next((m for m in parts if m.role == "user"), parts[0])
        if draft.subject_name and (
            draft.subject_name not in draft.text
            or speaker_label(draft.subject_name, "") != draft.subject_name
            or (
                draft.subject == "reported"
                and not any(
                    m.role == "user" and draft.subject_name in m.text for m in parts
                )
            )
        ):
            continue
        who = ref.identity
        if who is None:
            continue
        joint = any(m.identity != who for m in parts)
        if joint and (
            not config["auto_summary"]
            or job["thread"] != who.window
            or draft.kind != "summary"
            or draft.subject
            not in {"interaction", "context", "dialogue", "reported", "assistant"}
            or draft.attribute
            or draft.value
            or draft.plan_status
            or draft.entities
            or draft.pinned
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
        roles = {expected[key].role for key in origin}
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
            or (draft.kind == "summary" and (len(set(origin)) < 2 or "image" in roles))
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
                and (
                    roles != {"user", "assistant"}
                    or (draft.kind != "summary" and not draft.window_ids)
                )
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
        if draft.window_ids:
            source_kind = "window"
        remember(
            conn,
            who,
            draft,
            config,
            source_kind=source_kind,
            joint_window=job["thread"] if joint else "",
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
        "INSERT INTO job_reports(job_id,total) VALUES(?,?) ON CONFLICT(job_id) DO UPDATE SET total=excluded.total",
        (job["id"], len(messages)),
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
            len(stats.rejected),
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
    if stats.rejected or stats.covered:
        reasons = stats.reasons
        if stats.covered:
            reasons["covered"] = stats.covered
        conn.executemany(
            "INSERT INTO job_review(job_id,reason,n) VALUES(?,?,?) "
            "ON CONFLICT(job_id,reason) DO UPDATE SET n=n+excluded.n",
            (
                (job_id, reason, n)
                for job_id in (job["id"], request[0] if request else None)
                if job_id is not None
                for reason, n in reasons.items()
            ),
        )
    conn.execute(
        "DELETE FROM window_inputs WHERE evidence_id IN (SELECT id FROM evidence WHERE job_id=?)",
        (job["id"],),
    )
    conn.execute(
        "UPDATE evidence SET processed=1,text='',summary_id=NULL WHERE job_id=?",
        (job["id"],),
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
    if (
        job[0] in ADMIN_JOBS
        and conn.execute(
            "SELECT 1 FROM jobs WHERE kind=? AND state IN ('pending','running')",
            (job[0],),
        ).fetchone()
    ):
        raise ValueError("已有同类后台任务正在等待或运行")
    if job[0] in ("extract", "instant"):
        rows = conn.execute(
            "SELECT * FROM pending_window WHERE job_id=?", (job_id,)
        ).fetchall()
        if pending_count(conn) + len(rows) > config["queue_limit"]:
            raise ValueError("活跃队列已满")
        if (
            not rows
            or _denied(conn, rows, config)
            or min(row["at"] for row in rows) < cutoff(config, time.time())
        ):
            raise ValueError("来源已过期、暂停或不再允许采集")
    if job[0] == "instant" and not config["instant_llm"]:
        conn.execute("UPDATE jobs SET kind='extract' WHERE id=?", (job_id,))
    if not conn.execute(
        "UPDATE jobs SET state='pending',ready_at=?,updated_at=?,attempts=0,"
        "error=CASE WHEN error IN ('ReviewEvidence','ReviewTruncated','ReviewSchema','ReviewJSON','ReviewEmpty') THEN error ELSE '' END "
        "WHERE id=? AND state='failed'",
        (time.time(), time.time(), job_id),
    ).rowcount:
        raise ValueError("该任务不可重试")


def retry_failed(conn: sqlite3.Connection, config: Config) -> tuple[int, int]:
    """Requeue failed work oldest-first within the current queue capacity."""
    ids = [
        row[0]
        for row in conn.execute(
            "SELECT id FROM jobs WHERE state='failed' ORDER BY created_at,id"
        )
    ]
    accepted = 0
    for ident in ids:
        try:
            retry(conn, ident, config)
        except ValueError:
            continue
        accepted += 1
    return accepted, len(ids) - accepted


def ignore_failed(
    conn: sqlite3.Connection, job_id: int | None = None
) -> tuple[int, int]:
    """Retire only terminal failures and their unprocessed evidence."""
    ids = [
        row[0]
        for row in conn.execute(
            "SELECT id FROM jobs WHERE state='failed' AND (? IS NULL OR id=?)",
            (job_id, job_id),
        )
    ]
    if job_id is not None and not ids:
        raise ValueError("该任务不可忽略")
    if not ids:
        return 0, 0
    evidence = [
        row[0]
        for ident in ids
        for row in conn.execute(
            "SELECT id FROM evidence WHERE job_id=? AND processed=0", (ident,)
        )
    ]
    removed = discard_fragments(conn, evidence) if evidence else 0
    conn.executemany(
        "DELETE FROM jobs WHERE id=? AND state='failed'", ((i,) for i in ids)
    )
    return len(ids), removed
