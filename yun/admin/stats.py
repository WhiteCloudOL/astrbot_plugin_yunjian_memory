"""Read-only dashboard aggregates. No viewer action changes reinforcement or usage."""

import math
import sqlite3
import time
from collections import Counter
from datetime import date, datetime, timedelta

from ..access import IDENTITY, Access
from ..providers import TASKS
from ..recall.text import estimate_info
from ..records import Config, Row, present
from ..write import KINDS
from ..write.lifecycle import deadline_sql, retention_days
from . import forms as f
from .library import state_sql, visible_sql
from .network import PEOPLE


def jobs(
    conn: sqlite3.Connection, *, include_failures: bool = False, brief: bool = False
) -> list[Row]:
    """Read a bounded task history with safe failure categories."""
    selection = (
        "WHERE id IN (SELECT id FROM jobs ORDER BY updated_at DESC,id DESC LIMIT 5) "
        if brief
        else "WHERE id IN (SELECT id FROM jobs ORDER BY updated_at DESC,id DESC LIMIT 24) "
        "OR id IN (SELECT id FROM jobs WHERE state='running' ORDER BY updated_at DESC,id DESC LIMIT 16) "
        "OR id=(SELECT max(id) FROM jobs WHERE kind='summarize') "
        "OR id IN (SELECT id FROM jobs WHERE state='failed' ORDER BY updated_at DESC,id DESC LIMIT ?) "
    )
    results = [
        dict(r)
        for r in conn.execute(
            "SELECT id,kind,state,created_at,updated_at,ready_at,error,attempts,"
            "r.total,r.processed,r.submitted,r.selected,r.filtered,r.invalid,r.added,r.revised,r.merged,r.summaries,"
            "r.limited,r.first_at,r.last_at,"
            "CASE WHEN jobs.kind='summarize' THEN (SELECT count(*) FROM evidence e LEFT JOIN jobs w "
            "ON e.job_id=w.id WHERE e.summary_id=jobs.id AND (w.state IS NULL OR w.state!='failed')) "
            "WHEN jobs.kind IN ('extract','instant') AND jobs.state IN ('pending','running') "
            "THEN (SELECT count(*) FROM evidence e WHERE e.job_id=jobs.id AND e.processed=0) END AS remaining,"
            "CASE WHEN jobs.kind='summarize' THEN (SELECT count(*) FROM evidence e JOIN jobs w "
            "ON e.job_id=w.id WHERE e.summary_id=jobs.id AND w.state='failed') "
            "WHEN jobs.kind IN ('extract','instant') AND jobs.state='failed' "
            "THEN (SELECT count(*) FROM evidence e WHERE e.job_id=jobs.id AND e.processed=0) END AS failed "
            "FROM jobs LEFT JOIN job_reports r ON jobs.id=r.job_id "
            f"{selection}ORDER BY updated_at DESC,id DESC",
            () if brief else (128 if include_failures else 0,),
        )
    ]
    for row in results:
        if (
            row["total"] is None
            and row["kind"] in {"extract", "instant"}
            and row["state"] in {"pending", "running", "failed"}
        ):
            row["total"] = row["remaining"] or row["failed"] or 0
            row["processed"] = 0
    flagged = {
        row["id"]: row
        for row in results
        if row["submitted"] or row["invalid"] or row["error"]
    }
    if flagged:
        placeholders = ",".join("?" for _ in flagged)
        for job_id, reason, n in conn.execute(
            f"SELECT job_id,reason,n FROM job_review WHERE job_id IN ({placeholders})",
            tuple(flagged),
        ):
            if reason == "covered":
                flagged[job_id]["covered"] = n
            else:
                flagged[job_id].setdefault("review_counts", {})[reason] = n
    return results


def storage(conn: sqlite3.Connection) -> Row:
    """Measure the main database and the work waiting for processing."""
    size = (
        conn.execute("PRAGMA page_size").fetchone()[0]
        * conn.execute("PRAGMA page_count").fetchone()[0]
    )
    waiting = conn.execute(
        "SELECT count(*) FROM jobs WHERE state IN ('pending','running')"
    ).fetchone()[0]
    return {
        "db_bytes": size,
        "queue": waiting,
        "role_life": dict(
            conn.execute("SELECT state,count(*) FROM role_life GROUP BY state")
        ),
    }


def diagnostics(
    conn: sqlite3.Connection, config: Config, *, brief: bool = False
) -> Row:
    """Expose the latest integrity result without running a scan on every visit."""
    check = conn.execute(
        "SELECT value FROM maintenance WHERE key='integrity'"
    ).fetchone()
    info = check[0] if check else "尚未执行完整检查"
    failures = dict(
        conn.execute(
            "SELECT error,count(*) FROM jobs WHERE state='failed' GROUP BY error"
        )
    )
    warnings: list[str] = []
    if failures:
        reasons = {
            "ReviewEvidence": "候选来源或格式异常",
            "ReviewProvider": "模型请求失败",
            "ReviewContext": "提取上下文超限",
            "ReviewTimeout": "模型超时",
            "ReviewEmpty": "模型返回空正文",
            "ReviewJSON": "返回的 JSON 无法解析",
            "ReviewSchema": "提取格式有误",
            "ReviewTruncated": "模型输出截断",
            "Interrupted": "处理被中断",
        }
        categories: Counter[str] = Counter()
        for error, count in failures.items():
            categories[reasons.get(error, "其他原因")] += count
        detail = "、".join(f"{reason} {n} 项" for reason, n in categories.most_common())
        warnings.append(
            f"有 {sum(failures.values())} 个失败任务（{detail}），可在后台任务中重试或忽略"
        )
    if check and info != "ok":
        warnings.append(info)
    counts = dict(
        conn.execute(
            "SELECT coalesce(j.state,'open'),count(*) FROM evidence e LEFT JOIN jobs j "
            "ON j.id=e.job_id WHERE e.processed=0 GROUP BY coalesce(j.state,'open')"
        )
    )
    active = sum(counts.get(k, 0) for k in ("open", "pending", "running"))
    if active >= config["queue_limit"]:
        warnings.append("提取队列已满，新消息暂时无法采集")
    quota = conn.execute(
        "SELECT calls FROM quotas WHERE day=?", (date.today().isoformat(),)
    ).fetchone()
    exhausted = bool(
        config["daily_calls"] and quota and quota[0] >= config["daily_calls"]
    )
    if exhausted:
        warnings.append("今日模型请求配额已用完，待处理窗口将在配额恢复后继续")
    return {
        **storage(conn),
        "jobs": jobs(conn, include_failures=True, brief=brief),
        "counter": None if brief else estimate_info(),
        "failure_counts": []
        if brief
        else [
            dict(row)
            for row in conn.execute(
                "SELECT category,total,last_at FROM failure_counts ORDER BY last_at DESC"
            )
        ],
        "pending_evidence": sum(counts.values()),
        "window_counts": {
            **{k: counts.get(k, 0) for k in ("open", "pending", "running", "failed")},
            "active": active,
            "messages": min(config["batch_messages"], config["queue_limit"]),
            "chars": config["batch_chars"],
            "max_writes": config["extract_limit"],
            "windows": [
                dict(row)
                for row in conn.execute(
                    "SELECT count(*) AS size,sum(length(e.text)) AS chars,min(e.at) AS first_at,"
                    "count(DISTINCT CASE WHEN e.role='assistant' THEN 'self' ELSE e.owner_id END) AS speakers,"
                    "max(e.at) AS last_at,b.ready_at "
                    "FROM buffers b JOIN pending_window e ON e.bucket=b.thread "
                    "WHERE e.processed=0 AND e.job_id IS NULL AND e.summary_id IS NULL "
                    "GROUP BY b.thread ORDER BY b.ready_at,b.thread LIMIT 8"
                )
            ],
            "limit": config["queue_limit"],
            "quota_exhausted": exhausted,
            "paused": not config["auto_capture"] or not config["use_llm"],
        },
        "schema_version": conn.execute("PRAGMA user_version").fetchone()[0],
        "integrity": info,
        "warnings": warnings,
    }


def overview(
    conn: sqlite3.Connection,
    access: Access,
    config: Config,
    *,
    brief: bool = False,
    people_count: int | None = None,
) -> Row:
    """Read the current trend, totals, window status and source identities.

    Args:
        conn: Current read transaction.
        access: Authenticated dashboard administrator.
        config: Plugin settings for display and pending work.
        brief: Limit task history to the five rows visible on the home page.
        people_count: Previously counted accounts for the same grant and data version.

    Returns:
        Overview data with live job progress and usage counters.
    """
    if not access.admin or not access.valid:
        raise PermissionError
    now = datetime.now()
    clause, args = visible_sql(access, config, now.timestamp())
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
        "SELECT date(at,'unixepoch','localtime') day,count(*) recalls,sum(hits) hits,"
        "sum(injected) tokens,avg(elapsed_ms) latency_ms "
        "FROM usage WHERE task='recall' AND at>=? GROUP BY day",
        (start.timestamp(),),
    ):
        if r["day"] in days:
            days[r["day"]].update(
                {k: r[k] for k in ("recalls", "hits", "tokens", "latency_ms")}
            )
    state, params = state_sql(config, now.timestamp())
    future, forecast_args = state_sql(config, now.timestamp() + 30 * 86400)
    hist: Counter[str] = Counter()
    forecast: Counter[str] = Counter()
    for current, later, count in conn.execute(
        f"SELECT {state} AS projected, {future} AS later, count(*) "
        f"FROM memories m WHERE {clause} GROUP BY projected,later",
        [*params, *forecast_args, *args],
    ):
        hist[current] += count
        forecast[later] += count
    if people_count is None:
        people_count = conn.execute(
            f"SELECT count(*) FROM (SELECT 1 FROM ({PEOPLE}) a JOIN memories m ON m.id=a.id "
            f"WHERE {clause} GROUP BY a.owner_id,m.persona_id)",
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
        f"SELECT {','.join(IDENTITY)} FROM memories m WHERE {clause} ORDER BY updated_at DESC,id DESC LIMIT 600",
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
        **diagnostics(conn, config, brief=brief),
        **{k: hist.get(k, 0) for k in ("active", "fading", "dormant")},
        "deleting": forecast["deleted"],
        "fading_30d": forecast["fading"],
        "dormant_30d": forecast["dormant"],
        "total": sum(hist.values()),
        "people": people_count,
        "today_new": latest["new"],
        "today_hits": latest["hits"],
        "avg_tokens": perf[1] or 0,
        "latency_ms": perf[0] or 0,
        "cache_rate": perf[2] / perf[3] if perf[3] else None,
        "recent": recent,
        "identities": identities,
        # The authenticated overview may label the open windows in the
        # same read snapshot. Do not send identifiers to diagnostics.
        "default_scope": config["default_scope"],
        "commands_enabled": config["commands_enabled"],
        "max_tokens": config["max_tokens"],
        "retrieval_mode": config["mode"],
        "rerank_enabled": bool(config["rerank"] and config["rerank_provider"]),
        "window_sources": [
            dict(r)
            for r in conn.execute(
                f"SELECT {','.join('e.' + key for key in IDENTITY)} FROM buffers b "
                "JOIN pending_window e ON e.bucket=b.thread WHERE e.job_id IS NULL "
                "AND e.summary_id IS NULL GROUP BY b.thread ORDER BY b.ready_at,b.thread LIMIT 8"
            )
        ],
        "personas": personas,
        "trend": [{"day": day, **n} for day, n in days.items()],
    }


def lifecycle(
    conn: sqlite3.Connection, access: Access, config: Config, days: int
) -> Row:
    """Simulate future thresholds using the same half-life and cap as the writer."""
    if not access.valid or not access.admin:
        raise PermissionError
    now = time.time()
    clause, args = visible_sql(access, config, now)
    at = now + days * 86400
    state, params = state_sql(config, at)
    counts = dict(
        conn.execute(
            f"SELECT {state} AS projected,count(*) FROM memories m WHERE {clause} GROUP BY projected",
            [*params, *args],
        ).fetchall()
    )
    deadline, durations = deadline_sql(config)
    upcoming = [
        present(r, config, now)
        for r in conn.execute(
            f"SELECT m.*,({deadline}) AS deadline FROM memories m WHERE {clause} "
            "AND deadline<=? ORDER BY deadline,m.id LIMIT 12",
            [*durations, *args, at],
        )
        if access.allows(r)
    ]
    curves = []
    for kind in KINDS:
        base = config["half_" + kind]
        curves.append(
            {
                "kind": kind,
                "half_life": base,
                "fading_days": base,
                "dormant_days": base * 3,
                "retention_days": retention_days(kind, config),
            }
        )
    protected = [
        present(r, config)
        for r in conn.execute(
            f"SELECT m.* FROM memories m WHERE {clause} AND pinned=1 AND state NOT IN ('superseded','expired') "
            "AND (valid_to IS NULL OR valid_to>?) "
            "ORDER BY updated_at DESC LIMIT 30",
            [*args, now],
        )
        if access.allows(r)
    ]
    return {
        "curves": curves,
        "jobs": jobs(conn),
        "protected": protected,
        "upcoming": upcoming,
        "historical": counts.get("expired", 0) + counts.get("superseded", 0),
        "forecast": {
            **{k: counts.get(k, 0) for k in ("active", "fading", "dormant")},
            "deleting": counts.get("deleted", 0),
        },
    }


def usage(conn: sqlite3.Connection, data: f.Usage) -> Row:
    """Separate observed provider usage from local estimates and unavailable counters."""
    # Exclude legacy whole-chat telemetry from every aggregate.
    args: list = list(TASKS)
    where = ["task IN (" + ",".join("?" for _ in TASKS) + ")"]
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
            f"SELECT {formula},sum(cache_read) cache_read,sum(cache_miss) cache_miss,sum(cache_write) cache_write,"
            "sum(cache_hits) hits,sum(cache_checks) checks,coalesce(sum(1-success),0) failures,"
            f"coalesce(sum(degraded),0) degraded,coalesce(sum(calls),0) calls FROM usage WHERE {clause}",
            args,
        ).fetchone()
    )
    sources = [
        dict(r)
        for r in conn.execute(
            "SELECT task,sum(input) input,sum(output) output,sum(cache_read) cache_read,"
            "sum(cache_miss) cache_miss,sum(cache_write) cache_write,count(cache_read) reported,"
            "count(*) samples FROM usage "
            f"WHERE {clause} AND task IN ('extract','deep') GROUP BY task ORDER BY task",
            args,
        )
    ]
    for row in [raw, *sources]:
        measured = (row["cache_read"] or 0) + (row["cache_miss"] or 0)
        row["provider_cache_rate"] = (
            row["cache_read"] / measured
            if measured
            and row["cache_read"] is not None
            and row["cache_miss"] is not None
            else None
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
            "SELECT DISTINCT model FROM usage WHERE task IN ('extract','deep','embedding','rerank') AND model<>'' ORDER BY model LIMIT 100"
        )
    ]
    return {
        **raw,
        **storage(conn),
        "sources": sources,
        "estimate_source": estimate_info()["source"],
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
