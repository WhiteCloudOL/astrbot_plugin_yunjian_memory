"""Read-only dashboard aggregates. No viewer action changes reinforcement or usage."""

import math
import sqlite3
import time
from collections import Counter
from datetime import datetime, timedelta

from ..access import IDENTITY, Access
from ..providers import TASKS
from ..records import Config, Row, present
from ..write import KINDS
from . import forms as f


def jobs(conn: sqlite3.Connection) -> list[Row]:
    """Read a bounded task history with safe failure categories."""
    return [
        dict(r)
        for r in conn.execute(
            "SELECT id,kind,state,created_at,updated_at,error,attempts FROM jobs ORDER BY id DESC LIMIT 24"
        )
    ]


def storage(conn: sqlite3.Connection) -> Row:
    """Measure the main database and the work waiting for processing."""
    size = (
        conn.execute("PRAGMA page_size").fetchone()[0]
        * conn.execute("PRAGMA page_count").fetchone()[0]
    )
    waiting = conn.execute(
        "SELECT count(*) FROM jobs WHERE state IN ('pending','running')"
    ).fetchone()[0]
    return {"db_bytes": size, "queue": waiting}


def diagnostics(conn: sqlite3.Connection) -> Row:
    """Expose the latest integrity result without running a scan on every visit."""
    check = conn.execute(
        "SELECT value FROM maintenance WHERE key='integrity'"
    ).fetchone()
    info = check[0] if check else "尚未执行完整检查"
    failures = conn.execute(
        "SELECT count(*) FROM jobs WHERE state='failed'"
    ).fetchone()[0]
    warnings = (
        [f"有 {failures} 个失败任务，检查模型和磁盘空间后可重试。"] if failures else []
    )
    if check and info != "ok":
        warnings.append(info)
    return {
        **storage(conn),
        "jobs": jobs(conn),
        "schema_version": conn.execute("PRAGMA user_version").fetchone()[0],
        "integrity": info,
        "warnings": warnings,
    }


def overview(conn: sqlite3.Connection, access: Access, config: Config) -> Row:
    """Return a two-week daily trend, current state totals and real source identities."""
    if not access.admin or not access.valid:
        raise PermissionError
    clause, args = access.sql()
    now = datetime.now()
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    start = today - timedelta(days=13)
    days = {
        (start + timedelta(days=i)).date().isoformat(): {
            "new": 0,
            "recalls": 0,
            "hits": 0,
            "tokens": 0,
        }
        for i in range(14)
    }
    for r in conn.execute(
        f"SELECT date(created_at,'unixepoch','localtime') day,count(*) n FROM memories m "
        f"WHERE {clause} AND created_at>=? GROUP BY day",
        [*args, start.timestamp()],
    ):
        if r["day"] in days:
            days[r["day"]]["new"] = r["n"]
    for r in conn.execute(
        "SELECT date(at,'unixepoch','localtime') day,count(*) recalls,sum(hits) hits,sum(injected) tokens "
        "FROM usage WHERE task='recall' AND at>=? GROUP BY day",
        (start.timestamp(),),
    ):
        if r["day"] in days:
            days[r["day"]].update({k: r[k] for k in ("recalls", "hits", "tokens")})
    hist = dict(
        conn.execute(
            f"SELECT state,count(*) FROM memories m WHERE {clause} GROUP BY state",
            args,
        ).fetchall()
    )
    count = conn.execute(
        f"SELECT count(*) FROM (SELECT 1 FROM memories m WHERE {clause} GROUP BY owner_id,persona_id)",
        args,
    ).fetchone()[0]
    perf = conn.execute(
        "SELECT avg(elapsed_ms),avg(injected),sum(cache_hits),sum(cache_checks) FROM usage "
        "WHERE task='recall' AND at>=?",
        (today.timestamp(),),
    ).fetchone()
    recent = [
        present(row, config)
        for row in conn.execute(
            f"SELECT m.* FROM memories m WHERE {clause} ORDER BY updated_at DESC,id DESC LIMIT 7",
            args,
        )
        if access.allows(row)
    ]
    identities = []
    seen = set()
    for row in conn.execute(
        f"SELECT m.* FROM memories m WHERE {clause} ORDER BY updated_at DESC LIMIT 600",
        args,
    ):
        identity = tuple(row[k] for k in IDENTITY)
        if identity not in seen and access.allows(row):
            identities.append(dict(zip(IDENTITY, identity, strict=True)))
            seen.add(identity)
        if len(identities) >= 100:
            break
    personas = [
        r[0]
        for r in conn.execute(
            f"SELECT DISTINCT m.persona_id FROM memories m WHERE {clause} LIMIT 250",
            args,
        )
    ]
    latest = days[today.date().isoformat()]
    return {
        **diagnostics(conn),
        **{k: hist.get(k, 0) for k in ("active", "fading", "dormant", "archived")},
        "total": sum(hist.values()),
        "people": count,
        "today_new": latest["new"],
        "today_hits": latest["hits"],
        "avg_tokens": perf[1] or 0,
        "latency_ms": perf[0] or 0,
        "cache_rate": perf[2] / perf[3] if perf[3] else None,
        "recent": recent,
        "identities": identities,
        "personas": personas,
        "trend": [{"day": day, **n} for day, n in days.items()],
    }


def lifecycle(
    conn: sqlite3.Connection, access: Access, config: Config, days: int
) -> Row:
    """Simulate future thresholds using the same half-life and cap as the writer."""
    if not access.valid or not access.admin:
        raise PermissionError
    clause, args = access.sql()
    now = time.time()
    at = now + days * 86400
    counts: Counter[str] = Counter()
    upcoming = []
    curves = []
    for kind in KINDS:
        base = config["half_" + kind]
        curves.append(
            {
                "kind": kind,
                "half_life": base,
                "fading_days": base,
                "dormant_days": base * 3,
                "archive_days": base * 5,
            }
        )
        lifetime = "max(1,min(stability,?))*?"
        elapsed = f"(?-reinforced_at)/({lifetime})"
        query = (
            "SELECT CASE WHEN valid_to<=? THEN 'expired' WHEN manual_archive=1 THEN 'archived' "
            f"WHEN pinned=1 THEN 'active' WHEN {elapsed}>=5 THEN 'archived' "
            f"WHEN {elapsed}>=3 THEN 'dormant' WHEN {elapsed}>=1 THEN 'fading' ELSE 'active' END s, "
            f"count(*) n FROM memories m WHERE {clause} AND kind=? "
            "AND state NOT IN ('expired','superseded') GROUP BY s"
        )
        params = [at, config["max_stability"], base * 86400]
        for state, n in conn.execute(query, [at, *(params * 3), *args, kind]):
            counts[state] += n
        upcoming.extend(
            dict(r)
            for r in conn.execute(
                f"SELECT m.*,reinforced_at+{lifetime} AS deadline FROM memories m WHERE {clause} "
                "AND kind=? AND pinned=0 AND state IN ('active','fading','dormant') "
                "AND deadline>? AND deadline<=? AND (valid_to IS NULL OR valid_to>deadline) "
                "ORDER BY deadline LIMIT 12",
                [config["max_stability"], 5 * base * 86400, *args, kind, now, at],
            )
            if access.allows(r)
        )
    upcoming.sort(key=lambda r: r["deadline"])
    protected = [
        present(r, config)
        for r in conn.execute(
            f"SELECT m.* FROM memories m WHERE {clause} AND pinned=1 AND state NOT IN ('superseded','expired') "
            "ORDER BY updated_at DESC LIMIT 30",
            args,
        )
        if access.allows(r)
    ]
    return {
        "curves": curves,
        "jobs": jobs(conn),
        "protected": protected,
        "upcoming": [present(r, config) for r in upcoming[:12]],
        "forecast": {k: counts[k] for k in ("active", "fading", "dormant", "archived")},
    }


def usage(conn: sqlite3.Connection, data: f.Usage) -> Row:
    """Separate observed provider usage from local estimates and unavailable counters."""
    args = []
    where = ["1"]
    for name in ("persona_id", "task", "model"):
        if value := getattr(data, name):
            where.append(f"{name}=?")
            args.append(value)
    if data.start is not None:
        where.append("at>=?")
        args.append(data.start)
    if data.end is not None:
        where.append("at<?")
        args.append(data.end)
    clause = " AND ".join(where)
    keys = ("input", "output", "estimated_input", "estimated_output", "injected")
    sums = [f"coalesce(sum({k}),0) {k}" for k in keys]
    sums.extend(
        f"coalesce(sum(CASE WHEN task='{k}' THEN input+output+estimated_input+estimated_output ELSE 0 END),0) {k}"
        for k in ("embedding", "rerank", "extract", "deep")
    )
    formula = ",".join(sums)
    raw = dict(
        conn.execute(
            f"SELECT {formula},sum(cache_read) cache_read,sum(cache_miss) cache_miss,"
            "sum(cache_hits) hits,sum(cache_checks) checks,coalesce(sum(1-success),0) failures,"
            f"coalesce(sum(degraded),0) degraded,coalesce(sum(calls),0) calls FROM usage WHERE {clause}",
            args,
        ).fetchone()
    )
    trend = [
        dict(r)
        for r in conn.execute(
            f"SELECT date(at,'unixepoch','localtime') day,{formula} FROM usage WHERE {clause} "
            "GROUP BY day ORDER BY day",
            args,
        )
    ]
    latencies = sorted(
        r[0]
        for r in conn.execute(
            f"SELECT elapsed_ms FROM usage WHERE {clause} AND task='recall' ORDER BY at DESC LIMIT 50000",
            args,
        )
    )
    models = [
        r[0]
        for r in conn.execute(
            "SELECT DISTINCT model FROM usage WHERE model<>'' LIMIT 100"
        )
    ]
    return {
        **raw,
        **storage(conn),
        "cache_rate": raw["hits"] / raw["checks"] if raw["checks"] else None,
        **{
            f"p{p}": latencies[math.ceil(len(latencies) * p / 100) - 1]
            if latencies
            else 0
            for p in (50, 95, 99)
        },
        "trend": trend,
        "tasks": list(TASKS),
        "models": models,
    }
