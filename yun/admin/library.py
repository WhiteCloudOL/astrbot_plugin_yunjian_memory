"""Dashboard library queries and atomic, version-checked mutations."""

import hashlib
import json
import sqlite3
import time
import uuid
from collections.abc import Iterator
from dataclasses import replace

from ..access import IDENTITY, Access, Identity
from ..config import DEFAULTS
from ..recall import match_text
from ..records import (
    Config,
    Row,
    WriteCounts,
    checked,
    erase,
    erase_staged,
    present,
    remember,
    require_room,
    rescope,
    retire_version,
    source,
    stage_erasure,
)
from ..write import KINDS, Draft, clean, lifecycle, local_extract
from ..write.quality import speaker_label
from . import forms as f


def state_sql(config: Config, at: float, *, forecast: bool = False) -> tuple[str, list]:
    """Project the same lifecycle state as the memory drawer before pagination.

    Args:
        config: Validated lifetime settings.
        at: Observation or forecast time in seconds.
        forecast: Reevaluate automatic archives as the next maintenance run would.

    Returns:
        A SQL expression for the memories alias m and its bound parameters.
    """
    archive = "m.manual_archive=1" if forecast else "m.state='archived'"
    bases = " ".join(f"WHEN '{kind}' THEN ?" for kind in KINDS)
    # The number of complete half-lives selects
    # the state at 1, 3 and 5 without relying on SQLite math extensions.
    return (
        "CASE WHEN m.state IN ('expired','superseded','deleted') THEN m.state "
        "WHEN m.valid_to<=? THEN 'expired' "
        f"WHEN {archive} THEN 'archived' WHEN m.pinned=1 THEN 'active' "
        "ELSE CASE CAST(max(0.0,?-m.reinforced_at)/86400.0/"
        f"(max(1,min(m.stability,?))*(CASE m.kind {bases} END)) AS INTEGER) "
        "WHEN 0 THEN 'active' WHEN 1 THEN 'fading' WHEN 2 THEN 'fading' "
        "WHEN 3 THEN 'dormant' WHEN 4 THEN 'dormant' ELSE 'archived' END END",
        [at, at, config["max_stability"], *(config["half_" + kind] for kind in KINDS)],
    )


def filters(
    access: Access,
    request: f.Filters,
    config: Config = DEFAULTS,
    *,
    now: float | None = None,
) -> tuple[str, list]:
    """Bind the same administrator filters before vector ranking and pagination."""
    clause, args = access.sql()
    conditions = [clause]
    for key in (*IDENTITY, "kind", "scope", "visibility"):
        if value := getattr(request, key):
            if key == "user_id":
                conditions.append(
                    "(m.user_id=? OR EXISTS (SELECT 1 FROM event_participants p "
                    "WHERE p.memory_id=m.id AND p.user_id=?))"
                )
                args.extend((value, value))
                continue
            conditions.append(f"m.{key}=?")
            args.append(value)
    for value, expr in (
        (request.start, "event_at>=?"),
        (request.end, "event_at<?"),
        (request.pinned, "pinned=?"),
        (request.min_importance or None, "importance>=?"),
    ):
        if value is not None:
            conditions.append("m." + expr)
            args.append(value)
    if request.ids is not None:
        conditions.append(f"m.id IN ({','.join('?' for _ in request.ids) or 'NULL'})")
        args.extend(request.ids)
    if request.state == "superseded":
        conditions.append("m.state='superseded'")
    elif request.state:
        state, params = state_sql(config, time.time() if now is None else now)
        conditions.append(f"({state})=?")
        args.extend([*params, request.state])
    return " AND ".join(conditions), args


def listing(
    conn: sqlite3.Connection,
    access: Access,
    request: f.Filters,
    config: Config,
    *,
    fts: bool,
    semantic_ids: list[int] | None = None,
) -> Row:
    """Reapply all filters to live rows, keeping exact hits during indexing."""
    now = time.time()
    where, args = filters(access, request, config, now=now)
    if request.q:
        match, params = match_text(request.q, fts)
        if semantic_ids:
            marks = ",".join("?" for _ in semantic_ids)
            match = f"(m.id IN ({marks}) OR {match})"
            args.extend(semantic_ids)
        where += " AND " + match
        args.extend(params)
    total = conn.execute(
        f"SELECT count(*) FROM memories m WHERE {where}", args
    ).fetchone()[0]
    order = f"m.{request.sort} {request.order},m.id {request.order}"
    if semantic_ids:
        order = (
            "CASE m.id "
            + " ".join(f"WHEN ? THEN {i}" for i in range(len(semantic_ids)))
            + f" ELSE {len(semantic_ids)} END, "
            + order
        )
        args.extend(semantic_ids)
    rows = conn.execute(
        f"SELECT m.* FROM memories m WHERE {where} ORDER BY {order} LIMIT ? OFFSET ?",
        [*args, request.size, (request.page - 1) * request.size],
    )
    items = [present(r, config, now) for r in rows if access.allows(r)]
    return {"items": items, "total": total, "size": request.size, "page": request.page}


def detail(conn: sqlite3.Connection, access: Access, mid: int, config: Config) -> Row:
    """Collect linked memories and authorized version history for one drawer."""
    record = checked(conn, access, mid)
    clause, args = access.sql()
    versions = [
        present(r, config)
        for r in conn.execute(
            f"SELECT m.* FROM memories m WHERE {clause} AND m.family=? AND m.id<>? "
            "ORDER BY m.valid_from DESC,m.id DESC LIMIT 80",
            [*args, record["family"], mid],
        )
        if access.allows(r)
    ]
    entities = [
        dict(r)
        for r in conn.execute(
            "SELECT name,kind,relation FROM entities WHERE memory_id=? ORDER BY kind,name",
            (mid,),
        )
    ]
    related = [
        present(r, config)
        for r in conn.execute(
            "WITH neighbors(id) AS (SELECT second_id FROM connections WHERE first_id=? "
            "UNION SELECT first_id FROM connections WHERE second_id=? "
            "UNION SELECT b.memory_id FROM entities a JOIN entities b ON a.name=b.name AND a.kind=b.kind "
            "WHERE a.memory_id=? LIMIT 100) "
            f"SELECT m.* FROM memories m JOIN neighbors n ON n.id=m.id WHERE {clause} "
            "AND m.family<>? AND m.owner_id=? AND m.persona_id=? ORDER BY updated_at DESC LIMIT 12",
            [
                mid,
                mid,
                mid,
                *args,
                record["family"],
                record["owner_id"],
                record["persona_id"],
            ],
        )
        if access.allows(r)
    ]
    members = (
        conn.execute(
            "SELECT p.user_id,s.pos,s.width,s.said_at FROM event_participants p "
            "LEFT JOIN event_speakers s USING(memory_id,owner_id) "
            "WHERE p.memory_id=? ORDER BY p.user_id",
            (mid,),
        ).fetchall()
        if access.admin
        else []
    )
    return {
        "memory": present(record, config),
        "participants": [member[0] for member in members],
        "speakers": [
            {"user_id": uid, "label": record["text"][pos : pos + width], "said_at": ts}
            for uid, pos, width, ts in members
            if pos is not None
        ],
        "versions": versions,
        "related": related,
        "reason": record["reason"],
        "entities": entities,
    }


def save(
    conn: sqlite3.Connection,
    access: Access,
    item: f.Save,
    config: Config,
    *,
    importing: bool = False,
    imported_subject: str = "self",
    imported_name: str = "",
    counts: WriteCounts | None = None,
) -> Row:
    """Create an authored note or a new version, preserving real source attribution."""
    if not access.admin or not access.valid:
        raise PermissionError
    require_room(conn, config)
    who = item.identity.identity_value()
    old = checked(conn, access, item.id) if item.id else None
    if old and (old["revision"] != item.revision or Identity.from_row(old) != who):
        raise ValueError("来源身份或记录版本已变化，请刷新详情")
    if "scope" not in item.model_fields_set or (
        old is None and item.scope == "default"
    ):
        scope = (
            old["scope"]
            if old
            else (
                "session"
                if who.source_session_id in config["isolated_sessions"]
                else "default"
            )
        )
        item = item.model_copy(update={"scope": scope})
    if (
        item.scope not in ("session", "default") or (old and old["scope"] != item.scope)
    ) and not item.confirm:
        raise ValueError("调整共享范围前需要确认")
    if who.source_session_id in config["isolated_sessions"] and item.scope != "session":
        raise ValueError("该来源会话已强制隔离")
    if old and old["scope"] != item.scope:
        # An edited text may be shared deliberately. Never widen the old version.
        rescope(
            conn,
            old,
            "session" if old["scope"] == "session" else "persona_user",
            config,
            restrict_history=True,
        )
    now = time.time()
    msg = source(
        conn, who, uuid.uuid4().hex, item.text, now, role="manual", processed=True
    )
    if msg is None:
        raise ValueError("无法保存正文，请检查是否有敏感信息")
    known = local_extract([replace(msg, role="user")])
    base = (
        known[0]
        if len(known) == 1 and known[0].kind != "summary"
        else Draft(item.text, item.kind, (msg.id,))
    )
    # Human edits and portable imports must retain the original attribution.
    subject = old["subject"] if old else imported_subject if importing else base.subject
    label = old["subject_name"] if old else imported_name if importing else ""
    if (
        importing
        and label
        and (speaker_label(label, "") != label or label not in item.text)
    ):
        raise ValueError("当事人称呼应来自记忆正文")
    if subject in {"assistant", "reported", "dialogue"} or (
        old
        and conn.execute(
            "SELECT 1 FROM event_participants WHERE memory_id=?", (old["id"],)
        ).fetchone()
    ):
        if item.kind in {"profile", "preference", "relation", "plan"}:
            raise ValueError(
                "自身回复、他人转述和对话经过不能改为用户资料、偏好、关系或计划"
            )
        base = Draft(item.text, item.kind, (msg.id,), subject=subject)
    elif subject != "self":
        base = replace(base, subject=subject)
    tags = []
    for node in item.entities:
        if not clean(node.name) or (node.relation and not clean(node.relation)):
            raise ValueError("实体名称或关系包含不支持的内容")
        tags.append((node.name.strip(), node.kind, node.relation.strip()))
    # An edit with no entity field keeps the current graph, including merged
    # records that exceed the per-request limit. An explicit empty list clears it.
    entities = tuple(tags)
    if old is None and "entities" not in item.model_fields_set:
        entities = base.entities
    draft = replace(
        base,
        text=item.text,
        subject_name=label if label in item.text else "",
        kind=item.kind,
        evidence_ids=(msg.id,),
        valid_from=now,
        valid_to=None,
        importance=item.importance,
        pinned=item.pinned,
        confidence=1.0,
        event_at=item.event_at if item.event_at is not None else now,
        plan_status=(item.plan_status or "unknown")
        if item.kind == "plan"
        else (
            item.plan_status
            if item.kind in {"episode", "summary"} and subject == "interaction"
            else ""
        ),
        entities=entities,
    )
    mid = remember(
        conn,
        who,
        draft,
        config,
        scope=item.scope,
        now=now,
        previous=old,
        counts=counts,
        source_kind="import" if importing else "admin",
    )
    if old is not None and "entities" not in item.model_fields_set:
        conn.execute(
            "INSERT OR IGNORE INTO entities SELECT ?,name,kind,relation FROM entities WHERE memory_id=?",
            (mid, old["id"]),
        )
    return {"memory": present(checked(conn, access, mid), config)}


def load_items(
    conn: sqlite3.Connection,
    access: Access,
    data: f.Import,
    config: Config,
    *,
    counts: WriteCounts | None = None,
) -> Row:
    """Import at most 100 current authored records through the ordinary write policy."""
    if not data.confirm:
        raise ValueError("导入前需要确认")
    for portable in data.items:
        if portable.state not in {"active", "fading", "dormant"}:
            raise ValueError("导入只接受当前有效且未归档的记录")
        payload = portable.model_dump()
        identity = f.Origin(**{k: payload.pop(k) for k in IDENTITY})
        payload.pop("state")
        subject = payload.pop("subject")
        label = payload.pop("subject_name")
        item = f.Save(identity=identity, confirm=True, **payload)
        save(
            conn,
            access,
            item,
            config,
            importing=True,
            imported_subject=subject,
            imported_name=label,
            counts=counts,
        )
    return {"count": len(data.items)}


def _merge(
    conn: sqlite3.Connection,
    access: Access,
    rows: list[Row],
    text: str,
    config: Config,
    counts: WriteCounts | None,
) -> None:
    first = rows[0]
    memberships: dict[int, set[str]] = {}
    for mid, owner in conn.execute(
        f"SELECT memory_id,owner_id FROM event_participants WHERE memory_id IN ({','.join('?' for _ in rows)})",
        [r["id"] for r in rows],
    ):
        memberships.setdefault(mid, set()).add(owner)
    if len(rows) < 2 or any(
        row["subject"] != first["subject"]
        or (
            row["subject"] == "reported"
            and row["subject_name"] != first["subject_name"]
        )
        or memberships.get(row["id"]) != memberships.get(first["id"])
        or row["audience"] != first["audience"]
        or row["owner_id"] != first["owner_id"]
        or Identity.from_row(row).principal != Identity.from_row(first).principal
        or row["source_session_id"] != first["source_session_id"]
        for row in rows
    ):
        raise ValueError("合并需要至少两条同身份、同说话方和同范围的当前记录")
    item = f.Save(
        identity=f.Origin(**{key: first[key] for key in IDENTITY}),
        text=text,
        kind=first["kind"],
        scope=first["scope"],
        id=first["id"],
        revision=first["revision"],
        importance=max(r["importance"] for r in rows),
        pinned=any(r["pinned"] for r in rows),
        plan_status=first["plan_status"],
        event_at=first["event_at"],
        confirm=True,
    )
    new = save(conn, access, item, config, counts=counts)["memory"]["id"]
    # A mixed merge cannot turn an unattributed window into a quoted event.
    sources = {r["source"] for r in rows}
    if sources & {"window", "admin_window"}:
        conn.execute("UPDATE memories SET source='admin_window' WHERE id=?", (new,))
    elif sources & {"summary", "admin_summary"}:
        conn.execute("UPDATE memories SET source='admin_summary' WHERE id=?", (new,))
    if not first["manual_archive"] and any(r["manual_archive"] for r in rows):
        conn.execute(
            "UPDATE memories SET state='archived',manual_archive=1 WHERE id=?", (new,)
        )
    now = time.time()
    for record in rows:
        conn.execute(
            "INSERT OR IGNORE INTO memory_evidence SELECT ?,evidence_id FROM memory_evidence "
            "WHERE memory_id=?",
            (new, record["id"]),
        )
        conn.execute(
            "INSERT OR IGNORE INTO memory_sources SELECT ?,uid FROM memory_sources WHERE memory_id=?",
            (new, record["id"]),
        )
        if record["id"] != first["id"]:
            conn.execute(
                "INSERT OR IGNORE INTO entities SELECT ?,name,kind,relation FROM entities WHERE memory_id=?",
                (new, record["id"]),
            )
            conn.execute(
                "UPDATE memories SET family=? WHERE family=?",
                (first["family"], record["family"]),
            )
            retire_version(conn, record, now, now, replacement=new)


def batch(
    conn: sqlite3.Connection,
    access: Access,
    data: f.Batch,
    config: Config,
    *,
    counts: WriteCounts | None = None,
) -> Row:
    """Check every target before applying the first mutation of a batch."""
    if not access.admin or not access.valid:
        raise PermissionError
    if data.action in ("scope", "merge", "delete") and not data.confirm:
        raise ValueError("该操作需要明确确认")
    ids = list(dict.fromkeys(data.ids))
    rows = [checked(conn, access, i) for i in ids]
    if data.revisions is not None:
        versions = {row["id"]: row["revision"] for row in rows}
        if [versions[i] for i in data.ids] != data.revisions:
            raise ValueError("所选记忆已变化，请刷新列表后重新确认")
    now = time.time()
    if data.action == "delete":
        erase(conn, ids)
    elif any(
        lifecycle(row, now, config) in {"superseded", "expired", "deleted"}
        for row in rows
    ):
        raise ValueError("不能修改已失效的历史版本")
    elif data.action == "merge" and data.text:
        _merge(conn, access, rows, data.text, config, counts)
    else:
        for row in rows:
            match data.action:
                case "scope" if data.scope:
                    rescope(conn, row, data.scope, config)
                    continue
                case "importance" if data.importance is not None:
                    fields, params = "importance=?", [data.importance]
                case "pin" | "unpin":
                    fields, params = "pinned=?", [int(data.action == "pin")]
                case "archive":
                    fields, params = "state='archived',manual_archive=1", []
                case "restore":
                    if (
                        row["state"] != "archived"
                        and present(row, config, now)["state"] != "archived"
                    ):
                        raise ValueError("仅能恢复归档的记忆")
                    fields, params = (
                        "state='active',manual_archive=0,reinforced_at=?",
                        [now],
                    )
                case _:
                    raise ValueError("缺少操作参数")
            conn.execute(
                f"UPDATE memories SET {fields},updated_at=?,revision=revision+1 WHERE id=?",
                [*params, now, row["id"]],
            )
    return {"count": len(ids)}


def purge_options(
    conn: sqlite3.Connection, access: Access, data: f.PurgeOptions
) -> Row:
    """List exact selectable values without loading retained message bodies.

    Args:
        conn: Read-only dashboard connection.
        access: Current administrator grant.
        data: One allowlisted field, its peer constraints and a lexical cursor.

    Returns:
        Up to 60 distinct choices and an indication of further pages.
    """
    if not access.admin or not access.valid:
        raise PermissionError
    # Pydantic restricts both identifiers to the same closed set. Values,
    # including search text, are always bound as literal SQLite parameters.
    key = data.field
    filters = {k: v for k, v in data.filters.items() if k != key and v}
    clauses = [f"{key}>?", *(f"{k}=?" for k in filters)]
    args = [data.after, *filters.values()]
    if data.q:
        if key == "persona_id":
            clauses.append(
                "(instr(lower(persona_id),lower(?))>0 OR persona_id IN "
                "(SELECT slot FROM persona_bindings WHERE instr(lower(name),lower(?))>0))"
            )
            args.extend([data.q, data.q])
        else:
            clauses.append(f"instr(lower({key}),lower(?))>0")
            args.append(data.q)
    where = " AND ".join(clauses)
    selects = []
    parameters = []
    for order, table in enumerate(("memories", "evidence", "profiles", "participants")):
        if table == "profiles" and (
            "source_session_id" in filters or key == "source_session_id"
        ):
            continue
        fields = ",".join(
            f"'' AS {k}"
            if table == "profiles"
            and k in {"conversation_id", "group_id", "source_session_id"}
            else k
            for k in IDENTITY
        )
        if table == "participants":
            columns = ",".join(
                "p.user_id" if k == "user_id" else f"m.{k}" for k in IDENTITY
            )
            table = f"(SELECT {columns} FROM event_participants p JOIN memories m ON m.id=p.memory_id)"
        # Each table only needs its own first page for the merge.
        selects.append(
            f"SELECT * FROM (SELECT {fields},{order} AS priority FROM {table} WHERE {where} GROUP BY {key} ORDER BY {key} LIMIT 61)"
        )
        parameters.extend(args)
    rows = conn.execute(
        "WITH choices AS (" + " UNION ALL ".join(selects) + ") "
        f"SELECT *,min(priority) FROM choices GROUP BY {key} ORDER BY {key} LIMIT 61",
        parameters,
    ).fetchall()
    items = []
    for row in rows[:60]:
        item: Row = {"value": row[key]}
        if (
            key in {"user_id", "source_session_id"}
            and row["platform_id"] == "aiocqhttp"
        ):
            item["identity"] = {k: row[k] for k in IDENTITY}
        items.append(item)
    return {"items": items, "more": len(rows) > 60}


def purge(conn: sqlite3.Connection, access: Access, data: f.Purge) -> Row:
    """Preview and recheck an exact destructive scope, including unprocessed evidence."""
    if not access.admin or not access.valid:
        raise PermissionError
    if not any((data.user_id, data.persona_id, data.source_session_id)):
        raise ValueError("请至少指定用户、人格或来源会话")
    keys = [k for k in IDENTITY if getattr(data, k)]
    clause = " AND ".join(k + "=?" for k in keys)
    args = [getattr(data, k) for k in keys]
    memory_clause = " AND ".join(
        "(user_id=:user_id OR id IN (SELECT memory_id FROM event_participants WHERE user_id=:user_id))"
        if k == "user_id"
        else f"{k}=:{k}"
        for k in keys
    )

    def matching(sql: str, parameters: list[str] | dict[str, str]) -> Iterator[int]:
        # Start each cursor after stage_erasure creates the temporary tables.
        for row in conn.execute(sql, parameters):
            yield row[0]

    stage_erasure(
        conn,
        matching(
            f"SELECT id FROM memories WHERE {memory_clause}",
            dict(zip(keys, args, strict=True)),
        ),
        matching(f"SELECT id FROM evidence WHERE {clause}", args),
    )
    if not any((data.group_id, data.conversation_id, data.source_session_id)):
        conn.execute(
            "INSERT OR IGNORE INTO wipe_profiles SELECT owner_id,persona_id "
            f"FROM profiles WHERE {clause}",
            args,
        )
    fingerprint = hashlib.sha256(json.dumps([keys, args]).encode())
    # A transfer can change the person an administrator sees without
    # rewriting a single source. Require a fresh preview in that case.
    for row in conn.execute(
        "SELECT slot,name,host_key FROM persona_bindings WHERE slot IN ("
        "SELECT persona_id FROM memories WHERE id IN wipe UNION "
        "SELECT persona_id FROM evidence WHERE id IN fragments UNION "
        "SELECT persona_id FROM wipe_profiles) ORDER BY slot"
    ):
        fingerprint.update(json.dumps(tuple(row)).encode())
    report: Row = {}
    for key, sql in (
        ("count", "SELECT uid,revision FROM memories WHERE id IN wipe ORDER BY id"),
        (
            "evidence_count",
            "SELECT uid FROM evidence WHERE id IN fragments ORDER BY id",
        ),
        (
            "profile_count",
            "SELECT * FROM profiles WHERE (owner_id,persona_id) IN wipe_profiles "
            "ORDER BY owner_id,persona_id",
        ),
    ):
        report[key] = 0
        fingerprint.update(key.encode())
        for row in conn.execute(sql):
            report[key] += 1
            fingerprint.update(json.dumps(tuple(row)).encode())
    report["snapshot"] = fingerprint.hexdigest()
    if data.confirm:
        if any(getattr(data, key) != v for key, v in report.items()):
            raise ValueError("待删除内容已变化，请重新预览")
        erase_staged(conn)
    return report
