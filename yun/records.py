"""Transactional source capture, consolidation and time-versioned facts."""

import sqlite3
import time
import uuid
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass, replace
from datetime import date
from typing import Any
from urllib.parse import unquote

from . import topics
from .access import Access, Identity, digest, participant_sql, visibility
from .origin import HostTurn, onebot_address
from .recall.schema import index_memory
from .write import (
    KINDS,
    Draft,
    Message,
    activity,
    clean,
    decide,
    dedup_key,
    half_life,
    lifecycle,
    reinforce,
)

type Config = Mapping[str, Any]
type Row = dict[str, Any]
PLAN_STATES = ("", "pending", "completed", "cancelled", "unknown")
ENTITY_KINDS = ("person", "event", "place", "project", "topic", "relation")
LIVE = "state NOT IN ('superseded','expired','deleted')"


def composite_sql(alias: str) -> str:
    """Match notes whose sources describe parts of one event, not alternatives."""
    if not alias.isidentifier():
        raise ValueError("Invalid alias")
    return (
        f"({alias}.kind='summary' OR {alias}.source IN "
        "('window','admin_window','admin_summary'))"
    )


def insert(conn: sqlite3.Connection, table: str, values: Row) -> int:
    """Insert an internally constructed row. No keys come from model or client objects."""
    if table not in {"memories", "evidence", "usage"} or not all(
        k.isidentifier() for k in values
    ):
        raise ValueError("Invalid record")
    cursor = conn.execute(
        f"INSERT INTO {table} ({','.join(values)}) VALUES ({','.join('?' for _ in values)})",
        list(values.values()),
    )
    return int(cursor.lastrowid or 0)


def require_room(conn: sqlite3.Connection, config: Config) -> None:
    """Reserve headroom for destructive operations when storage is nearly full."""
    pages = conn.execute("PRAGMA page_count").fetchone()[0]
    free = conn.execute("PRAGMA freelist_count").fetchone()[0]
    size = conn.execute("PRAGMA page_size").fetchone()[0]
    if (pages - free) * size >= config["storage_mb"] * 1024 * 1024 * 0.96:
        raise ValueError("数据库容量接近上限，请先清理或调整容量")


def source(
    conn: sqlite3.Connection,
    who: Identity,
    message_id: str,
    text: str,
    at: float,
    *,
    role: str = "user",
    reply_to: str = "",
    provider: str = "",
    processed: bool = False,
    zone: str = "",
    clock_known: bool = True,
    link: HostTurn | None = None,
) -> Message | None:
    """Persist a sanitized fragment once, even across redelivery or deletion.

    Args:
        conn: Serialized database writer.
        who: Verified platform principal.
        message_id: Platform ID or a generated local identifier.
        text: One user fragment or image caption.
        at: Capture timestamp in seconds.
        role: Trusted source label.
        reply_to: Optional referenced platform message ID.
        provider: Resolved provider instance at capture time.
        zone: AstrBot calendar zone at admission, if available.
        clock_known: Whether the source has a verified timestamp.
        processed: Whether this is an immediate manual record.
        link: Verified WebChat user history row for this source, if available.

    Returns:
        A reference for the extractor or None for a repeated or rejected fragment.
    """
    text = clean(text)
    if (
        not text
        or role not in ("user", "image", "manual", "assistant")
        or not 0 < len(message_id) <= 256
    ):
        return None
    thread = who.thread
    uid = digest(
        thread, link.key if link else message_id, "user" if role == "manual" else role
    )
    address = ""
    if who.platform_id == "aiocqhttp":
        address = onebot_address(
            who.adapter_id,
            who.bot_id,
            who.group_id,
            who.user_id,
            reply_to if role == "assistant" else message_id,
        )
        if (
            address
            and conn.execute(
                "SELECT 1 FROM erasures WHERE kind='onebot' AND key=?", (address,)
            ).fetchone()
        ):
            return None
    if conn.execute(
        "SELECT 1 FROM evidence WHERE uid=? UNION ALL "
        "SELECT 1 FROM erasures WHERE kind='evidence' AND key=? UNION ALL "
        "SELECT 1 FROM memory_sources WHERE uid=? LIMIT 1",
        (uid, uid, uid),
    ).fetchone():
        return None
    ref = insert(
        conn,
        "evidence",
        {
            **asdict(who),
            "owner_id": who.owner,
            "thread": thread,
            "uid": uid,
            "message_id": message_id,
            "turn_id": link.turn_id if link else "",
            "sender": unquote(who.bot_id.partition("@")[0])
            if role == "assistant"
            else who.user_id,
            "text": "" if processed else text,
            "at": at,
            "timezone": zone,
            "clock_known": int(clock_known),
            "role": role,
            "reply_to": reply_to[:256],
            "provider": provider[:256],
            "processed": int(processed),
        },
    )
    if link:
        conn.execute(
            "INSERT INTO turn_links VALUES (?,?,?)",
            (uid, link.history_id, link.origin_hash),
        )
    if address:
        conn.execute("INSERT OR REPLACE INTO onebot_links VALUES (?,?)", (uid, address))
    if role == "assistant":
        return Message(
            ref,
            text,
            at,
            role,
            reply_to,
            provider,
            message_id,
            zone,
            clock_known=clock_known,
        )
    conn.execute(
        "INSERT INTO activity_days VALUES(?,?,?,1,?) "
        "ON CONFLICT(owner_id,persona_id,day) DO UPDATE SET count=count+1,last_at=max(last_at,excluded.last_at)",
        (who.owner, who.persona_id, date.fromtimestamp(at).isoformat(), at),
    )
    return Message(
        ref,
        text,
        at,
        role,
        reply_to,
        provider,
        message_id,
        zone,
        clock_known=clock_known,
    )


def present(row: Mapping[str, Any], config: Config, now: float | None = None) -> Row:
    """Expose calculated activity without exposing internal identifiers or hashes."""
    record = dict(row)
    now = time.time() if now is None else now
    for key in (
        "uid",
        "family",
        "audience",
        "owner_id",
        "_participant",
        "last_round",
        "dedup_key",
        "manual_archive",
    ):
        record.pop(key, None)
    record["pinned"] = bool(record["pinned"])
    record["state"] = lifecycle(record, now, config)
    record["activity"] = activity(record, now, config)
    record["half_life"] = None if record["pinned"] else half_life(record, config)
    return record


def checked(conn: sqlite3.Connection, access: Access, memory_id: int) -> Row:
    """Reauthorize a memory by ID immediately before exposing or changing it."""
    where, args = access.sql()
    found = conn.execute(
        f"SELECT m.*,{participant_sql()} AS _participant FROM memories m WHERE m.id=? AND {where}",
        [access.identity.owner, memory_id, *args],
    ).fetchone()
    if found is None or not access.allows(found):
        raise ValueError("记录不存在或不可访问")
    return dict(found)


def strengthen(
    conn: sqlite3.Connection,
    row: Row,
    at: float,
    turn: str,
    reason: str,
    config: Config,
) -> None:
    """Record one independent user signal without rewarding passive views."""
    if not turn or row["last_round"] == turn:
        return
    change = reinforce(row, at, reason, config)
    if change:
        conn.execute(
            "UPDATE memories SET reinforced_at=?,stability=?,reinforcements=?,last_round=?,"
            "state=?,updated_at=max(updated_at,?) WHERE id=?",
            (
                change["reinforced_at"],
                change["stability"],
                change["reinforcements"],
                turn,
                change.get("state", row["state"]),
                at,
                row["id"],
            ),
        )


def retire_version(
    conn: sqlite3.Connection,
    old: Row,
    at: float,
    now: float,
    *,
    replacement: int | None = None,
) -> None:
    """Retire an old claim and the summaries that depended on it.

    Args:
        conn: Serialized writer in the caller's transaction.
        old: Previously authorized memory row.
        at: Validity boundary of the replacement.
        now: Time of the revision.
        replacement: Result of a merge that may share the same source IDs.
    """
    # Processed evidence expires before summaries. The durable source IDs
    # also cover a synopsis that never claimed a particular quoted fragment.
    # Two scenes sharing one turn are siblings, not revisions of each other.
    conn.execute(
        "UPDATE memories SET state='superseded',valid_to=?,updated_at=?,revision=revision+1 "
        "WHERE id=? OR (family IN ("
        " SELECT d.family FROM memory_sources a JOIN memory_sources b ON a.uid=b.uid"
        " JOIN memories f ON f.id=a.memory_id JOIN memories d ON d.id=b.memory_id"
        f" WHERE a.memory_id=? AND NOT {composite_sql('f')} AND {composite_sql('d')}"
        ") AND id IS NOT ? AND state NOT IN ('superseded','expired'))",
        (at, now, old["id"], old["id"], replacement),
    )


def _candidates(
    conn: sqlite3.Connection,
    who: Identity,
    audience: str,
    draft: Draft,
    key: str,
) -> Iterable[Row]:
    vals = (audience, who.owner, who.persona_id, who.group_id, who.source_session_id)
    guard = "persona_id=? AND group_id=? AND source_session_id=?"
    if draft.plan_status:
        # Both event summaries and structured plans can update a commitment.
        # Do not truncate before detecting ambiguous parallel occurrences.
        rows = conn.execute(
            "SELECT m.*,t.precision AS target_time FROM memories m "
            "LEFT JOIN memory_targets t ON t.memory_id=m.id "
            f"WHERE audience=? AND owner_id=? AND {guard} AND plan_status<>'' AND {LIVE} "
            "ORDER BY valid_from DESC,id DESC",
            vals,
        )
        return (dict(row) for row in rows)
    rows = conn.execute(
        f"SELECT * FROM memories WHERE audience=? AND owner_id=? AND {guard} AND dedup_key=? AND {LIVE} "
        "ORDER BY valid_from DESC,id DESC LIMIT 4",
        (*vals, key),
    )
    prior = {row["id"]: dict(row) for row in rows}
    if draft.attribute:
        rows = conn.execute(
            f"SELECT * FROM memories WHERE audience=? AND owner_id=? AND {guard} AND subject=? AND attribute=? AND {LIVE} "
            "ORDER BY valid_from DESC,id DESC LIMIT 32",
            (*vals, draft.subject, draft.attribute),
        )
        prior.update({row["id"]: dict(row) for row in rows})
    return prior.values()


@dataclass(slots=True)
class WriteCounts:
    """Count outcomes within one transaction. Report them only after commit."""

    added: int = 0
    revised: int = 0
    merged: int = 0


def remember(
    conn: sqlite3.Connection,
    who: Identity,
    draft: Draft,
    config: Config,
    *,
    scope: str | None = None,
    source_kind: str = "auto",
    joint_window: str = "",
    now: float | None = None,
    turn: str = "",
    previous: Row | None = None,
    counts: WriteCounts | None = None,
) -> int:
    """Commit an evidence-backed proposal within exactly one origin and audience.

    Args:
        conn: Writer with an open transaction.
        who: Originating identity, never derived from a generated claim.
        draft: Candidate verified against source text by the extraction policy.
        config: Current policy snapshot.
        scope: Explicit scope for a manual record.
        source_kind: A trusted service label.
        joint_window: Verified queue partition, for group events only.
        now: Processing time. Effective time is independent of processing time.
        turn: Digest of the original turn for reinforcement deduplication.
        previous: Current verified row when a user edits an existing record.
        counts: Optional transaction-local totals for operational logs.

    Returns:
        The surviving record ID, including when an exact duplicate is folded.
    """
    now = time.time() if now is None else now
    scope = scope or "default"
    if who.source_session_id in config["isolated_sessions"]:
        scope = "session"
    audience = who.audience(scope)
    text = clean(draft.text)
    if (
        not text
        or len(text) > 2000
        or draft.kind not in KINDS
        or draft.plan_status not in PLAN_STATES
    ):
        raise ValueError("正文不安全、过长或记忆类型无效")
    if draft.window_ids and (
        source_kind != "window"
        or draft.evidence_ids
        or previous
        or draft.pinned
        or not draft.model_reviewed
        or draft.attribute
        or draft.value
        or draft.entities
        or draft.plan_status
        or draft.kind not in {"episode", "summary"}
        or draft.subject not in {"context", "reported", "assistant", "dialogue"}
    ):
        raise ValueError("窗口概述不能覆盖个人资料或指定引用")
    origin = draft.origin_ids
    if not origin or (source_kind == "window") != bool(draft.window_ids):
        raise ValueError("缺少来源证据")
    refs = conn.execute(
        f"SELECT * FROM evidence WHERE id IN ({','.join('?' for _ in origin)})",
        origin,
    ).fetchall()
    if len(refs) != len(set(origin)):
        raise ValueError("来源证据已失效")
    members: set[tuple[str, str]] = set()
    if joint_window:
        if (
            not who.group_id
            or not who.conversation_id
            or not who.source_session_id
            or joint_window != who.window
            or not config["auto_summary"]
            or source_kind not in {"summary", "window"}
            or previous
            or draft.kind != "summary"
            or not draft.model_reviewed
            or draft.pinned
            or draft.attribute
            or draft.value
            or draft.plan_status
            or draft.entities
            or draft.subject
            not in {"interaction", "dialogue", "context", "reported", "assistant"}
            or len({r["job_id"] for r in refs}) != 1
            or any(
                r["processed"] or r["job_id"] is None or r["role"] == "image"
                for r in refs
            )
        ):
            raise ValueError("多人事件仅限同一群聊窗口的摘要")
        for row in refs:
            actor = Identity.from_row(row)
            if (
                actor.window != joint_window
                or actor.thread != row["thread"]
                or actor.owner != row["owner_id"]
            ):
                raise ValueError("来源不属于该窗口")
            members.add((actor.owner, actor.user_id))
        if (who.owner, who.user_id) not in members:
            raise ValueError("来源不属于该窗口")
    elif any(r["thread"] != who.thread for r in refs):
        raise ValueError("来源证据已失效")
    if previous:
        members.update(
            (r[0], r[1])
            for r in conn.execute(
                "SELECT owner_id,user_id FROM event_participants WHERE memory_id=?",
                (previous["id"],),
            )
        )
    zones = {r["timezone"] for r in refs}
    if len(zones) != 1:
        raise ValueError("同一条记忆的来源时区不一致")
    zone = zones.pop()
    effective = (
        draft.valid_from if draft.valid_from is not None else max(r["at"] for r in refs)
    )
    event_at = draft.event_at if draft.event_at is not None else effective
    draft = replace(draft, text=text, valid_from=effective, event_at=event_at)
    key = dedup_key(draft, zone=zone)
    if members:
        owners = {r["id"]: r["owner_id"] for r in refs}
        labels = sorted(
            (owners[eid], start, stop)
            for eid, start, stop in draft.speaker_spans
            if eid in owners
        )
        key = (
            digest(key, sorted(members), labels)
            if labels
            else digest(key, sorted(members))
        )
    topic_sources: dict[bytes, str] = {}
    if (
        draft.topic_links
        and draft.model_reviewed
        and not previous
        and source_kind in {"auto", "summary", "assistant"}
    ):
        verified = {
            r["id"]: r
            for r in refs
            if not r["processed"] and r["role"] in {"user", "assistant"}
        }
        for eid, term in draft.topic_links[:3]:
            if (ref := verified.get(eid)) and topics.contains(ref["text"], term):
                topic_sources[topics.fingerprint(term)] = ref["uid"]
        if topic_sources:
            key = digest(key, sorted(token.hex() for token in topic_sources))
    turn = turn or digest(who.thread, sorted(origin))
    obsolete, duplicate, related = [], None, []
    end = draft.valid_to
    historic = False
    family = ""
    if previous:
        prior = Identity.from_row(previous)
        if (
            prior.principal != who.principal
            or (
                previous["scope"] == "session"
                and prior.source_session_id != who.source_session_id
            )
            or lifecycle(previous, now, config) in {"superseded", "expired", "deleted"}
        ):
            raise ValueError("历史版本不可修改")
        if previous["valid_from"] > effective:
            raise ValueError("不能用旧消息修改新版本")
        obsolete.append(previous)
    else:
        plan_support = (
            "\n".join(r["text"] for r in refs if r["role"] == "user")
            if draft.plan_status
            and draft.model_reviewed
            and any(r["text"] for r in refs)
            else None
        )
        for old in _candidates(conn, who, audience, draft, key):
            if old["source"] in ("admin_summary", "admin_window"):
                continue
            if (old["source"] == "window") != bool(draft.window_ids):
                # A general synopsis cannot reinforce a verified statement,
                # inherit its quotations or make it dependent on this window.
                continue
            if (old["source"] == "image") != (source_kind == "image"):
                continue
            decision = decide(
                draft, old, zone=zone, candidate_key=key, plan_support=plan_support
            )
            if source_kind == "image" and decision != "duplicate":
                continue
            if decision == "duplicate":
                duplicate = old
            elif decision == "supersede":
                obsolete.append(old)
            elif decision == "historic":
                historic = True
                if end is None or old["valid_from"] < end:
                    end = old["valid_from"]
                    family = old["family"]
            if decision in {"historic", "related"} and len(related) < 6:
                related.append(old["id"])
    if historic or (end is not None and end <= now):
        duplicate = None
        obsolete.clear()
    if draft.plan_status and len(obsolete) > 1:
        # The new statement is valid, but picking one of several occurrences
        # would be guessing. Require fresh consent for the affected references.
        conn.executemany(
            "UPDATE memories SET revision=revision+1,updated_at=? WHERE id=?",
            ((now, old["id"]) for old in obsolete),
        )
        related.extend(old["id"] for old in obsolete[: 6 - len(related)])
        obsolete.clear()
    if obsolete:
        family = duplicate["family"] if duplicate else obsolete[0]["family"]
        for old in obsolete:
            if old["family"] != family:
                conn.execute(
                    "UPDATE memories SET family=? WHERE family=?",
                    (family, old["family"]),
                )
            retire_version(conn, old, effective, now)
    if duplicate:
        mid = duplicate["id"]
        strengthen(
            conn,
            duplicate,
            effective,
            turn,
            "remember" if draft.pinned else "mention",
            config,
        )
        if draft.pinned and not duplicate["pinned"]:
            conn.execute(
                "UPDATE memories SET pinned=1,importance=max(importance,?),revision=revision+1 WHERE id=?",
                (draft.importance, mid),
            )
    else:
        uid = uuid.uuid4().hex
        state = "expired" if end is not None and end <= now else "active"
        if historic:
            state = "superseded"
        # A human correction is not consent to unarchive a hidden record.
        manual_archive = bool(previous and previous.get("manual_archive"))
        if manual_archive and state == "active":
            state = "archived"
        # The original summary may be pruned while a human revision survives.
        # Keep the kind of attribution separate from the editable category.
        if previous and source_kind == "admin":
            if previous["source"] in ("window", "admin_window"):
                source_kind = "admin_window"
            elif previous["source"] in ("summary", "admin_summary"):
                source_kind = "admin_summary"
        mid = insert(
            conn,
            "memories",
            {
                **asdict(who),
                "owner_id": who.owner,
                "uid": uid,
                "family": family or uid,
                "scope": scope,
                "visibility": visibility(scope, who.group_id),
                "audience": audience,
                "text": text,
                "kind": draft.kind,
                "subject": draft.subject,
                "subject_name": draft.subject_name,
                "attribute": draft.attribute,
                "value": draft.value,
                "polarity": draft.polarity,
                "plan_status": draft.plan_status,
                "state": state,
                "manual_archive": int(manual_archive),
                "pinned": int(draft.pinned),
                "importance": draft.importance,
                "confidence": draft.confidence,
                "event_at": event_at,
                "created_at": now,
                "updated_at": now,
                "valid_from": effective,
                "valid_to": end,
                "reinforced_at": min(effective, now),
                "last_round": turn,
                "source": source_kind,
                "dedup_key": key,
                "supersedes": obsolete[0]["id"] if obsolete else None,
            },
        )
        index_memory(conn, mid, text)
        if (
            draft.target_time
            and draft.plan_status == "pending"
            and draft.model_reviewed
            and draft.evidence_ids
            and not previous
        ):
            conn.execute(
                "INSERT INTO memory_targets(memory_id,precision,zone) VALUES (?,?,?)",
                (mid, *draft.target_time),
            )
    if members:
        conn.executemany(
            "INSERT OR IGNORE INTO event_participants(memory_id,owner_id,user_id) VALUES (?,?,?)",
            ((mid, owner, user) for owner, user in members),
        )
        if (
            joint_window
            and source_kind == "summary"
            and draft.speaker_spans
            and not duplicate
        ):
            # The model can reference a speaker, but only the admitted source
            # can bind an account to a particular part of this summary.
            speakers = {r["id"]: r for r in refs if r["role"] == "user"}
            labels = dict(
                conn.execute(
                    f"SELECT evidence_id,label FROM window_inputs WHERE evidence_id IN ({','.join('?' for _ in origin)})",
                    origin,
                )
            )
            for eid, start, stop in draft.speaker_spans:
                ref = speakers.get(eid)
                if not ref or not 0 <= start < stop <= len(text):
                    continue
                if text[start:stop] not in (
                    labels.get(eid),
                    f"用户（{ref['user_id']}）",
                ):
                    continue
                conn.execute(
                    "INSERT OR IGNORE INTO event_speakers(memory_id,owner_id,pos,width,said_at) "
                    "VALUES(?,?,?,?,?)",
                    (mid, ref["owner_id"], start, stop - start, ref["at"]),
                )
    conn.executemany(
        "INSERT OR IGNORE INTO memory_evidence(memory_id,evidence_id) VALUES (?,?)",
        ((mid, eid) for eid in draft.evidence_ids),
    )
    conn.executemany(
        "INSERT OR IGNORE INTO memory_sources(memory_id,uid) VALUES (?,?)",
        ((mid, row["uid"]) for row in refs),
    )
    if previous and (
        source_kind in ("admin_window", "admin_summary")
        or previous["kind"] == draft.kind == "summary"
    ):
        # A revised synopsis can outlive its predecessor. Carry only the
        # revocation dependencies, never claim old quotations for new prose.
        conn.execute(
            "INSERT OR IGNORE INTO memory_sources SELECT ?,uid FROM memory_sources WHERE memory_id=?",
            (mid, previous["id"]),
        )
    if topic_sources:
        conn.executemany(
            "INSERT OR IGNORE INTO memory_topics(token,memory_id,uid) VALUES (?,?,?)",
            ((token, mid, uid) for token, uid in topic_sources.items()),
        )
    conn.executemany(
        "INSERT OR IGNORE INTO entities VALUES (?,?,?,?)",
        (
            (mid, name, kind, rel)
            for name, kind, rel in draft.entities[:24]
            if kind in ENTITY_KINDS
            and name
            and len(name) <= 120
            and len(rel) <= 120
            and clean(name) == name
            and clean(rel) == rel
        ),
    )
    conn.executemany(
        "INSERT OR IGNORE INTO connections VALUES (?,?,?)",
        (
            (min(mid, other), max(mid, other), "同一属性")
            for other in related[:6]
            if other != mid
        ),
    )
    if counts is not None:
        if duplicate:
            counts.merged += 1
        elif obsolete:
            counts.revised += 1
        else:
            counts.added += 1
    return mid


def rescope(
    conn: sqlite3.Connection,
    row: Row,
    scope: str,
    config: Config,
    *,
    restrict_history: bool = False,
) -> None:
    """Revoke past grants without implicitly publishing earlier private versions."""
    who = Identity.from_row(row)
    if who.source_session_id in config["isolated_sessions"] and scope != "session":
        raise ValueError("强制隔离的会话不可共享")
    new = who.audience(scope)
    if row["scope"] == scope and not restrict_history:
        return
    conn.execute(
        "INSERT OR REPLACE INTO erasures SELECT 'grant', uid||':'||audience, ? "
        "FROM memories WHERE family=?",
        (time.time(), row["family"]),
    )
    history = conn.execute(
        "SELECT * FROM memories WHERE family=? AND id<>?", (row["family"], row["id"])
    ).fetchall()
    for version in history:
        original = Identity.from_row(version)
        restricted = (
            "session"
            if (scope == "session" or version["scope"] == "session")
            and original.source_session_id
            else "persona_user"
        )
        conn.execute(
            "UPDATE memories SET audience=?,scope=?,visibility='private',revision=revision+1 "
            "WHERE id=?",
            (original.audience(restricted), restricted, version["id"]),
        )
    conn.execute(
        "UPDATE memories SET audience=?,scope=?,visibility=?,revision=revision+1,updated_at=? "
        "WHERE id=?",
        (
            new,
            scope,
            "private" if restrict_history else visibility(scope, who.group_id),
            time.time(),
            row["id"],
        ),
    )


def stage_erasure(
    conn: sqlite3.Connection,
    ids: Iterable[int],
    evidence_ids: Iterable[int] = (),
    *,
    replay: bool = False,
) -> None:
    """Compute the deletion closure for both preview and execution on a writer.

    Explicit raw targets also revoke facts derived from them. If a selected
    fact occurs in a longer summary, deleting that summary must not erase the
    unrelated sources that contributed to it.
    """
    for table in ("wipe", "fragments"):
        conn.execute(f"CREATE TEMP TABLE IF NOT EXISTS {table}(id INTEGER PRIMARY KEY)")
        conn.execute(f"DELETE FROM {table}")
    conn.execute(
        "CREATE TEMP TABLE IF NOT EXISTS wipe_profiles(owner_id TEXT, persona_id TEXT, "
        "PRIMARY KEY(owner_id,persona_id))"
    )
    conn.execute("DELETE FROM wipe_profiles")
    conn.executemany("INSERT OR IGNORE INTO wipe VALUES (?)", ((i,) for i in ids))
    conn.executemany(
        "INSERT OR IGNORE INTO fragments VALUES (?)", ((i,) for i in evidence_ids)
    )
    if not replay:
        conn.execute(
            "INSERT OR IGNORE INTO wipe SELECT m.id FROM memory_evidence l JOIN memories m ON m.id=l.memory_id "
            f"WHERE l.evidence_id IN fragments AND NOT {composite_sql('m')}"
        )
    conn.execute(
        "INSERT OR IGNORE INTO wipe SELECT id FROM memories WHERE family IN "
        "(SELECT family FROM memories WHERE id IN wipe)"
    )
    conn.execute(
        "INSERT OR IGNORE INTO fragments SELECT l.evidence_id FROM memory_evidence l "
        "JOIN memories m ON l.memory_id=m.id WHERE m.id IN wipe AND "
        f"(NOT {composite_sql('m')} OR NOT EXISTS (SELECT 1 FROM memory_evidence other "
        "WHERE other.evidence_id=l.evidence_id AND other.memory_id NOT IN wipe))"
    )
    # Use durable dependencies even after evidence retention. Only follow
    # fact -> synopsis edges. Following them backwards could erase unrelated
    # facts or summaries from other messages in the same conversation.
    conn.execute(
        "INSERT OR IGNORE INTO wipe SELECT id FROM memories WHERE family IN ("
        " SELECT m.family FROM memory_sources d JOIN memories m ON m.id=d.memory_id "
        f" WHERE {composite_sql('m')} AND d.uid IN ("
        "  SELECT uid FROM evidence WHERE id IN fragments "
        "  UNION SELECT s.uid FROM memory_sources s JOIN memories f ON f.id=s.memory_id "
        f"  WHERE f.id IN wipe AND NOT {composite_sql('f')}))"
    )
    conn.execute(
        "INSERT OR IGNORE INTO wipe_profiles SELECT p.owner_id,p.persona_id FROM profiles p "
        "WHERE (p.owner_id,p.persona_id) IN "
        "(SELECT owner_id,persona_id FROM memories WHERE id IN wipe) "
        "AND NOT EXISTS (SELECT 1 FROM memories m WHERE m.owner_id=p.owner_id "
        "AND m.persona_id=p.persona_id AND m.id NOT IN wipe)"
    )


def discard_fragments(
    conn: sqlite3.Connection, pending: Iterable[int] | None = None
) -> int:
    """Retire only unprocessed sources or finish an explicitly staged deletion.

    Args:
        conn: Serialized writer in the caller's transaction.
        pending: Pending IDs to retire. Omit only after staging a deletion.

    Returns:
        Number of removed fragments. Invalidating a lease keeps its other
        unprocessed members eligible for a fresh batch.
    """
    if pending is not None:
        conn.execute(
            "CREATE TEMP TABLE IF NOT EXISTS fragments(id INTEGER PRIMARY KEY)"
        )
        conn.execute("DELETE FROM fragments")
        conn.executemany(
            "INSERT OR IGNORE INTO fragments SELECT id FROM evidence WHERE id=? AND processed=0",
            ((i,) for i in pending),
        )
    now = time.time()
    conn.execute(
        "INSERT OR REPLACE INTO erasures SELECT 'evidence',uid,? FROM evidence WHERE id IN fragments",
        (now,),
    )
    # Invalidate leases containing a revoked source. A fresh window can return
    # to its buffer, but keep earlier failures, backoff and terminal states on
    # the surviving prefix. Otherwise a withdrawal silently grants more calls.
    affected = "SELECT job_id FROM evidence WHERE id IN fragments"
    conn.execute(
        "INSERT OR REPLACE INTO buffers SELECT DISTINCT bucket,? FROM pending_window "
        f"WHERE job_id IN ({affected}) "
        "AND processed=0 AND id NOT IN fragments",
        (now,),
    )
    conn.execute(
        f"DELETE FROM jobs WHERE id IN ({affected}) "
        "AND state IN ('running','pending','failed') AND ("
        " (error='' AND ((state='pending' AND attempts=0) OR (state='running' AND attempts=1))) OR "
        " NOT EXISTS (SELECT 1 FROM evidence WHERE job_id=jobs.id AND processed=0 "
        " AND id NOT IN fragments))"
    )
    conn.execute(
        "UPDATE jobs SET state='pending',ticket='',attempts=max(0,attempts-1),"
        f"updated_at=?,ready_at=? WHERE state='running' AND id IN ({affected})",
        (now, now),
    )
    conn.execute(
        "UPDATE job_reports SET (total,first_at,last_at)=("
        " SELECT count(*),min(at),max(at) FROM evidence WHERE job_id=job_reports.job_id "
        " AND processed=0 AND id NOT IN fragments) "
        f"WHERE job_id IN ({affected}) AND job_id IN "
        "(SELECT id FROM jobs WHERE state IN ('pending','failed'))"
    )
    conn.execute(
        "DELETE FROM buffers WHERE thread IN (SELECT bucket FROM pending_window WHERE id IN fragments) "
        "AND NOT EXISTS (SELECT 1 FROM pending_window e WHERE e.bucket=buffers.thread "
        "AND e.processed=0 AND e.job_id IS NULL AND e.id NOT IN fragments)"
    )
    conn.execute(
        "DELETE FROM turn_links WHERE uid IN (SELECT uid FROM evidence WHERE id IN fragments) "
        "AND NOT EXISTS (SELECT 1 FROM memory_sources s WHERE s.uid=turn_links.uid)"
    )
    conn.execute(
        "DELETE FROM onebot_links WHERE uid IN (SELECT uid FROM evidence WHERE id IN fragments) "
        "AND NOT EXISTS (SELECT 1 FROM memory_sources s WHERE s.uid=onebot_links.uid)"
    )
    removed = conn.execute("DELETE FROM evidence WHERE id IN fragments").rowcount
    conn.execute("DELETE FROM fragments")
    return removed


def erase_staged(conn: sqlite3.Connection) -> int:
    """Commit a staged deletion in its original transaction, retaining only tombstones."""
    now = time.time()
    conn.execute(
        "INSERT OR REPLACE INTO erasures SELECT 'memory',uid,? FROM memories WHERE id IN wipe",
        (now,),
    )
    conn.execute(
        "DELETE FROM decisions WHERE owner_id IN "
        "(SELECT owner_id FROM evidence WHERE id IN fragments "
        "UNION SELECT owner_id FROM memories WHERE id IN wipe)"
    )
    conn.execute(
        "DELETE FROM activity_days WHERE (owner_id,persona_id) IN "
        "(SELECT owner_id,persona_id FROM evidence WHERE id IN fragments "
        "UNION SELECT owner_id,persona_id FROM wipe_profiles)"
    )
    conn.execute("DELETE FROM profiles WHERE (owner_id,persona_id) IN wipe_profiles")
    conn.execute(
        "INSERT OR IGNORE INTO erasures SELECT 'evidence',uid,? FROM memory_sources "
        "WHERE memory_id IN wipe "
        "AND memory_id NOT IN (SELECT id FROM memories WHERE id IN wipe AND source IN ('window','admin_window')) "
        "AND NOT EXISTS (SELECT 1 FROM memory_sources other WHERE other.uid=memory_sources.uid "
        "AND other.memory_id NOT IN wipe)",
        (now,),
    )
    discard_fragments(conn)
    # The final attribution may outlive the raw message. Drop only addresses
    # with neither a retained receipt nor an independent surviving claim.
    for table in ("turn_links", "onebot_links"):
        conn.execute(
            f"DELETE FROM {table} WHERE uid IN ("
            " SELECT s.uid FROM memory_sources s WHERE s.memory_id IN wipe "
            " AND NOT EXISTS (SELECT 1 FROM evidence e WHERE e.uid=s.uid) "
            " AND NOT EXISTS (SELECT 1 FROM memory_sources other "
            " WHERE other.uid=s.uid AND other.memory_id NOT IN wipe))"
        )
    removed = conn.execute("DELETE FROM memories WHERE id IN wipe").rowcount
    for table in ("wipe", "wipe_profiles"):
        conn.execute(f"DELETE FROM {table}")
    return removed


def erase(
    conn: sqlite3.Connection, ids: Iterable[int], evidence_ids: Iterable[int] = ()
) -> int:
    """Erase full version families and derivatives, journaling revocations for restore."""
    stage_erasure(conn, ids, evidence_ids)
    return erase_staged(conn)
