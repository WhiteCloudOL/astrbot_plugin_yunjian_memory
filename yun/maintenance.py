"""Local consolidation in restartable, short transactions."""

import asyncio
import sqlite3
import time
from datetime import date
from typing import TYPE_CHECKING, Any

from .db import Database
from .queue import reap
from .recall.schema import check_indexes, rebuild_text
from .records import Config
from .write import Draft, decide, lifecycle

if TYPE_CHECKING:
    from .backup import Backups

_DAY = 86400


def _expire(conn: sqlite3.Connection, ids: list[int], now: float) -> None:
    if not ids:
        return
    # Retention applies to this version alone. Family erasure would cascade
    # through unrelated facts that happened to share a source window.
    marks = ",".join("?" for _ in ids)
    conn.execute(
        "INSERT OR IGNORE INTO erasures SELECT 'retention',uid,? FROM memories "
        f"WHERE id IN ({marks})",
        (now, *ids),
    )
    conn.execute(f"DELETE FROM memories WHERE id IN ({marks})", ids)


def purge_archives(conn: sqlite3.Connection, now: float) -> None:
    """Retire legacy archives atomically with index installation on startup."""
    while ids := [
        r[0]
        for r in conn.execute(
            "SELECT id FROM memories WHERE state='archived' LIMIT 384"
        )
    ]:
        _expire(conn, ids, now)


def retention_page(
    conn: sqlite3.Connection, last: int, now: float, config: Config
) -> int:
    """Project a bounded page and remove due rows, returning the resume ID."""
    rows = conn.execute(
        "SELECT id,kind,state,valid_to,reinforced_at,stability,pinned,plan_status,created_at "
        "FROM memories WHERE id>? ORDER BY id LIMIT 384",
        (last,),
    ).fetchall()
    updates, removed = [], []
    for record in rows:
        state = lifecycle(dict(record), now, config)
        if state == "deleted":
            removed.append(record["id"])
        elif state != record["state"]:
            updates.append((state, record["id"]))
    conn.executemany("UPDATE memories SET state=? WHERE id=?", updates)
    _expire(conn, removed, now)
    return rows[-1]["id"] if len(rows) == 384 else 0


def prune_retained_data(conn: sqlite3.Connection, now: float, config: Config) -> bool:
    """Prune one bounded page under the live policy, including on restore.

    Returns:
        Whether the caller should process another page before finishing.
    """
    if reap(conn, config, now):
        return True
    # Open and failed rows occupy capacity but must survive until their own
    # retention expires. Break equal platform timestamps by insertion order.
    cutoff = (now - config["evidence_days"] * _DAY, 0)
    excess = conn.execute(
        "SELECT at,id FROM evidence WHERE processed=1 ORDER BY at DESC,id DESC "
        "LIMIT 1 OFFSET max(0,?-(SELECT count(*) FROM evidence WHERE processed=0))",
        (config["evidence_limit"],),
    ).fetchone()
    if excess:
        cutoff = max(cutoff, (excess[0], excess[1]))
    removed = conn.execute(
        "DELETE FROM evidence WHERE id IN (SELECT id FROM evidence WHERE (at,id)<=(?,?) "
        "AND processed=1 ORDER BY at,id LIMIT 256)",
        cutoff,
    ).rowcount
    if removed == 256:
        return True
    conn.execute(
        "DELETE FROM turn_links WHERE NOT EXISTS(SELECT 1 FROM evidence e WHERE e.uid=turn_links.uid) "
        "AND NOT EXISTS(SELECT 1 FROM memory_sources s WHERE s.uid=turn_links.uid)"
    )
    conn.execute(
        "DELETE FROM onebot_links WHERE NOT EXISTS(SELECT 1 FROM evidence e WHERE e.uid=onebot_links.uid) "
        "AND NOT EXISTS(SELECT 1 FROM memory_sources s WHERE s.uid=onebot_links.uid)"
    )
    stats_cutoff = now - config["usage_days"] * _DAY
    if (
        conn.execute(
            "DELETE FROM usage WHERE id IN (SELECT id FROM usage WHERE at<? LIMIT 2000)",
            (stats_cutoff,),
        ).rowcount
        == 2000
    ):
        return True
    conn.execute("DELETE FROM decisions WHERE expires<=?", (now,))
    conn.execute(
        "DELETE FROM quotas WHERE day<?",
        (date.fromtimestamp(now - 3 * _DAY).isoformat(),),
    )
    conn.execute(
        "DELETE FROM activity_days WHERE day<?",
        (date.fromtimestamp(now - 365 * _DAY).isoformat(),),
    )
    conn.execute(
        "DELETE FROM jobs WHERE state='done' AND updated_at<?", (now - 7 * _DAY,)
    )
    conn.execute(
        "DELETE FROM profiles WHERE binding='' AND name='' AND aliases='[]' "
        "AND NOT EXISTS(SELECT 1 FROM memories m WHERE m.owner_id=profiles.owner_id "
        "AND m.persona_id=profiles.persona_id)"
    )
    return False


def _reconcile(
    conn: sqlite3.Connection, pairs: list[tuple[int, int, float]], config: Config
) -> None:
    # A high cosine alone can create a related-record link, never a merge.
    now = time.time()
    for i, j, score in pairs:
        items = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM memories WHERE id IN (?,?) AND state IN ('active','fading','dormant') "
                "AND valid_from<=? AND (valid_to IS NULL OR valid_to>?) ORDER BY valid_from,id",
                (i, j, now, now),
            )
        ]
        if len(items) != 2 or any(
            lifecycle(row, now, config) == "deleted" for row in items
        ):
            continue
        first, second = items
        if (
            first["owner_id"] != second["owner_id"]
            or first["audience"] != second["audience"]
            or first["persona_id"] != second["persona_id"]
            or first["group_id"] != second["group_id"]
            or first["source_session_id"] != second["source_session_id"]
            or first["kind"] != second["kind"]
        ):
            continue
        draft = Draft(
            second["text"],
            second["kind"],
            (),
            subject=second["subject"],
            attribute=second["attribute"],
            polarity=second["polarity"],
            value=second["value"],
            plan_status=second["plan_status"],
            event_at=second["event_at"],
            valid_from=second["valid_from"],
            valid_to=second["valid_to"],
        )
        decision = decide(draft, first, score, candidate_key=second["dedup_key"])
        if (
            decision == "duplicate"
            and first["source"] == second["source"] == "auto"
            and not first["pinned"]
            and not second["pinned"]
            and first["family"] == first["uid"]
            and second["family"] == second["uid"]
            and first["dedup_key"] == second["dedup_key"]
        ):
            conn.execute(
                "INSERT OR IGNORE INTO memory_evidence SELECT ?,evidence_id FROM memory_evidence "
                "WHERE memory_id=?",
                (second["id"], first["id"]),
            )
            conn.execute(
                "INSERT OR IGNORE INTO memory_sources SELECT ?,uid FROM memory_sources WHERE memory_id=?",
                (second["id"], first["id"]),
            )
            conn.execute(
                "INSERT OR IGNORE INTO memory_topics SELECT token,?,uid FROM memory_topics WHERE memory_id=?",
                (second["id"], first["id"]),
            )
            conn.execute(
                "INSERT OR IGNORE INTO entities SELECT ?,name,kind,relation FROM entities "
                "WHERE memory_id=?",
                (second["id"], first["id"]),
            )
            conn.execute(
                "UPDATE memories SET state='superseded',valid_to=?,family=?,revision=revision+1,updated_at=? WHERE id=?",
                (second["valid_from"], second["family"], now, first["id"]),
            )
            conn.execute(
                "UPDATE memories SET revision=revision+1,updated_at=? WHERE id=?",
                (now, second["id"]),
            )
        elif decision == "related" and score >= 0.85:
            conn.execute(
                "INSERT OR IGNORE INTO connections VALUES (?,?,?)",
                (min(i, j), max(i, j), "语义近邻"),
            )


async def inspect_storage(db: Database, engine: Any, *, repair: bool) -> str:
    """Check SQLite and derivative indexes off the chat path, optionally repairing drift."""

    def check(conn: sqlite3.Connection) -> str:
        if (
            conn.execute("PRAGMA integrity_check(1)").fetchone()[0] != "ok"
            or conn.execute("PRAGMA foreign_key_check").fetchone()
        ):
            return "数据库或引用异常，请保留现场并核对备份"
        return "ok"

    result = await db.snapshot(check)
    if result == "ok":
        errors = await check_indexes(db)
        if any(errors.values()):
            result = "发现索引偏差"
            if repair:
                if any(v for k, v in errors.items() if not k.startswith("vector_")):
                    await rebuild_text(db)
                if any(v for k, v in errors.items() if k.startswith("vector_")):
                    await engine.rebuild()
                result = "已修复或已安排重建"
    await db.write(
        lambda c: (
            c.execute(
                "INSERT OR REPLACE INTO maintenance VALUES('integrity',?)", (result,)
            ).rowcount
        ),
        changed=False,
    )
    return result


async def maintain(
    db: Database, engine: Any, backups: "Backups", config: Config
) -> None:
    """Project lifecycle, consolidate a rotating sample and verify storage locally."""
    now = time.time()
    last = 0
    while True:
        last = await db.write(lambda c, pos=last: retention_page(c, pos, now, config))
        if not last:
            break
        await asyncio.sleep(0)
    cleaning = True
    while cleaning:
        cleaning = await db.write(lambda c: prune_retained_data(c, now, config))

    def sample(conn: sqlite3.Connection) -> list[int]:
        marker = conn.execute(
            "SELECT value FROM maintenance WHERE key='consolidated'"
        ).fetchone()
        start = int(marker[0]) if marker else 0
        ids = [
            r[0]
            for r in conn.execute(
                "SELECT id FROM memories WHERE id>? AND state='active' ORDER BY id LIMIT 20",
                (start,),
            )
        ]
        return ids

    version = db.version
    ids = await db.read(sample)
    pairs = []
    for mid in ids:
        if db.version != version:
            break
        pairs.extend(
            (mid, other, score) for other, score in await engine.neighbors(mid)
        )

    def apply(conn: sqlite3.Connection) -> None:
        # A foreground edit may have committed during any neighbor lookup.
        # Keep the old cursor in that case and retry this page next time.
        if db.version != version:
            return
        if pairs:
            _reconcile(conn, pairs, config)
        conn.execute(
            "INSERT OR REPLACE INTO maintenance VALUES('consolidated',?)",
            (str(ids[-1] if len(ids) == 20 else 0),),
        )

    await db.write(apply, changed=bool(pairs))
    await backups.prune()
    await inspect_storage(db, engine, repair=True)
    engine.prune()
