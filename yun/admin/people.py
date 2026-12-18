"""Traceable profiles and bounded ego-graphs built only from authorized rows."""

import json
import math
import sqlite3
from collections import defaultdict

from ..access import IDENTITY, Access, Identity
from ..recall import match_text
from ..records import Config, Row, present
from ..write import clean
from . import forms as f


def _card(conn: sqlite3.Connection, who: Identity, count: int, last: float) -> Row:
    profile = conn.execute(
        "SELECT * FROM profiles WHERE owner_id=? AND persona_id=?",
        (who.owner, who.persona_id),
    ).fetchone()
    recent = conn.execute(
        "SELECT value FROM memories WHERE owner_id=? AND persona_id=? "
        "AND attribute IN ('profile.name','profile.address') AND polarity=1 "
        "AND state IN ('active','fading') AND value<>'' AND valid_to IS NULL "
        "ORDER BY updated_at DESC LIMIT 1",
        (who.owner, who.persona_id),
    ).fetchone()
    signals = conn.execute(
        "SELECT count(*) days, max(last_at) last_at FROM activity_days WHERE owner_id=? AND persona_id=?",
        (who.owner, who.persona_id),
    ).fetchone()
    occasions = conn.execute(
        "SELECT count(*) FROM (SELECT 1 FROM memories WHERE owner_id=? AND persona_id=? "
        "AND state IN ('active','fading') AND kind IN ('important','relation','episode','plan','emotion') "
        "AND confidence>=.7 LIMIT 12)",
        (who.owner, who.persona_id),
    ).fetchone()[0]
    # A hundred messages on one day have exactly the same day credit as one.
    familiar = 0.5 * (1 - math.exp(-min(30, signals["days"]) / 10)) + 0.45 * (
        1 - math.exp(-occasions / 5)
    )
    return {
        **{key: getattr(who, key) for key in IDENTITY},
        "name": (profile and profile["name"]) or (recent and recent[0]) or who.user_id,
        "aliases": json.loads(profile["aliases"]) if profile else [],
        "binding": profile["binding"] if profile else "",
        "count": count,
        "last_at": signals["last_at"] or last,
        "familiarity": round(familiar, 4),
    }


def people(conn: sqlite3.Connection, access: Access, data: f.People) -> Row:
    """Page by real identity, keeping same-nickname users and personas separate."""
    if not access.admin or not access.valid:
        raise PermissionError
    clause, args = access.sql()
    if data.persona_id:
        clause += " AND m.persona_id=?"
        args.append(data.persona_id)
    if data.q:
        clause += (
            " AND (instr(m.user_id,?) OR instr(p.name,?) OR instr(p.aliases,?) OR "
            "EXISTS (SELECT 1 FROM memories n WHERE n.owner_id=m.owner_id AND n.persona_id=m.persona_id "
            "AND n.attribute IN ('profile.name','profile.address') AND n.state IN ('active','fading') "
            "AND instr(n.value,?)))"
        )
        args.extend([data.q] * 4)
    base = (
        "SELECT max(m.id) id,count(*) n,max(m.updated_at) last FROM memories m "
        "LEFT JOIN profiles p ON m.owner_id=p.owner_id AND m.persona_id=p.persona_id "
        f"WHERE {clause} GROUP BY m.owner_id,m.persona_id"
    )
    rows = conn.execute(
        f"WITH cards AS ({base}) SELECT m.*,c.n,c.last,count(*) OVER() total FROM cards c "
        "JOIN memories m ON c.id=m.id ORDER BY last DESC,c.id DESC LIMIT ? OFFSET ?",
        [*args, data.size, (data.page - 1) * data.size],
    ).fetchall()
    return {
        "items": [
            _card(conn, Identity.from_row(r), r["n"], r["last"])
            for r in rows
            if access.allows(r)
        ],
        "total": rows[0]["total"] if rows else 0,
    }


def person(
    conn: sqlite3.Connection, access: Access, who: Identity, config: Config
) -> Row:
    """Project facts, relationships and activity from the profile's verified sources."""
    if not access.admin or not access.valid:
        raise PermissionError
    clause, args = access.sql()
    rows = [
        r
        for r in conn.execute(
            "SELECT m.*,count(*) OVER() n FROM memories m WHERE m.owner_id=? AND m.persona_id=? "
            f"AND {clause} ORDER BY m.event_at DESC,m.id DESC LIMIT 160",
            (who.owner, who.persona_id, *args),
        )
        if access.allows(r)
    ]
    if not rows:
        raise ValueError("未找到人物记录")
    source = Identity.from_row(rows[0])
    relations = [
        dict(r)
        for r in conn.execute(
            "SELECT e.* FROM entities e JOIN memories m ON m.id=e.memory_id "
            f"WHERE {clause} AND m.owner_id=? AND m.persona_id=? AND e.kind IN ('person','relation') "
            "AND m.state IN ('active','fading') ORDER BY m.event_at DESC LIMIT 60",
            [*args, who.owner, who.persona_id],
        )
    ]
    history = [
        dict(r)
        for r in conn.execute(
            "SELECT day,count FROM activity_days WHERE owner_id=? AND persona_id=? ORDER BY day DESC LIMIT 90",
            (who.owner, who.persona_id),
        )
    ]
    return {
        "person": _card(conn, source, rows[0]["n"], rows[0]["updated_at"]),
        "memories": [present(r, config) for r in rows],
        "relations": relations,
        "history": list(reversed(history)),
    }


def profile(
    conn: sqlite3.Connection, access: Access, data: f.Profile, config: Config
) -> Row:
    """Set names or a deliberate private identity link. Nicknames alone grant nothing."""
    if not access.admin or not access.valid:
        raise PermissionError
    if not data.confirm or any(
        s and clean(s) != s for s in (data.name, data.binding, *data.aliases)
    ):
        raise ValueError("请核对人物信息与身份绑定")
    who = data.identity.identity_value()
    if (
        data.binding
        and conn.execute(
            "SELECT count(*) FROM profiles WHERE binding=? AND persona_id=? AND owner_id<>?",
            (data.binding, who.persona_id, who.owner),
        ).fetchone()[0]
        >= 32
    ):
        raise ValueError("单个绑定最多包含 32 个身份")
    conn.execute(
        "INSERT OR REPLACE INTO profiles(owner_id,persona_id,name,aliases,binding,platform_id,adapter_id,bot_id,user_id)"
        " VALUES(?,?,?,?,?,?,?,?,?)",
        (
            who.owner,
            who.persona_id,
            data.name,
            json.dumps(list(dict.fromkeys(data.aliases)), ensure_ascii=False),
            data.binding,
            who.platform_id,
            who.adapter_id,
            who.bot_id,
            who.user_id,
        ),
    )
    return {"person": person(conn, access, who, config)["person"]}


def graph(
    conn: sqlite3.Connection,
    access: Access,
    data: f.Graph,
    fts: bool,
    labels: dict[str, str] | None = None,
) -> Row:
    """Load at most one neighborhood, using real record links and bounded entity lookups."""
    if not access.admin or not access.valid:
        raise PermissionError
    clause, args = access.sql()
    for key in ("user_id", "persona_id"):
        if value := getattr(data, key):
            clause += f" AND m.{key}=?"
            args.append(value)
    if data.q:
        match, params = match_text(data.q, fts)
        clause += f" AND ({match} OR m.user_id=? OR m.id IN (SELECT memory_id FROM entities WHERE name=? LIMIT 500))"
        args.extend([*params, data.q, data.q])
    if data.kind and data.kind not in ("memory", "person"):
        clause += " AND (m.id IN (SELECT memory_id FROM entities WHERE kind=? ORDER BY memory_id DESC LIMIT 1000)"
        clause += (
            " OR m.kind IN ('episode','important','plan'))"
            if data.kind == "event"
            else ")"
        )
        args.append(data.kind)
    if data.focus:
        parts = data.focus.split(":", 2)
        if len(parts) != 3:
            raise ValueError("无效的节点")
        key, kind, value = parts
        if key == "m" and value.isdigit() and len(value) <= 16:
            clause += (
                " AND (m.id=? OR m.id IN (SELECT second_id FROM connections WHERE first_id=? "
                "UNION SELECT first_id FROM connections WHERE second_id=? "
                "UNION SELECT b.memory_id FROM entities a JOIN entities b ON a.name=b.name AND a.kind=b.kind "
                "JOIN memories ma ON ma.id=a.memory_id JOIN memories mb ON mb.id=b.memory_id "
                "WHERE a.memory_id=? AND ma.owner_id=mb.owner_id AND ma.persona_id=mb.persona_id "
                "AND ma.group_id=mb.group_id LIMIT 250))"
            )
            args.extend([int(value)] * 4)
        elif key == "p":
            clause += " AND m.owner_id=? AND m.persona_id=?"
            args.extend((kind, value))
        elif key == "e":
            origin, sep, name = value.partition(":")
            if not sep or not origin.isdigit() or len(origin) > 16 or not name:
                raise ValueError("无效的实体节点")
            clause += (
                " AND (m.owner_id,m.persona_id,m.group_id) IN "
                "(SELECT owner_id,persona_id,group_id FROM memories WHERE id=?) "
                "AND EXISTS (SELECT 1 FROM entities e WHERE e.memory_id=m.id AND e.name=? AND e.kind=?)"
            )
            args.extend((int(origin), name, kind))
        else:
            raise ValueError("无法定位图谱节点")
    priority = 0
    if data.focus.startswith("m:"):
        priority = int(data.focus.split(":", 2)[2])
    rows = [
        r
        for r in conn.execute(
            f"SELECT m.* FROM memories m WHERE {clause} AND state NOT IN ('superseded','expired') "
            + (
                "ORDER BY (m.id=?) DESC, m.updated_at DESC "
                if priority
                else "ORDER BY m.updated_at DESC "
            )
            + "LIMIT ?",
            [*args, *([priority] if priority else []), data.limit + 1],
        )
        if access.allows(r)
    ]
    if not rows:
        return {"nodes": [], "edges": [], "truncated": False}
    ids = [r["id"] for r in rows]
    marks = ",".join("?" for _ in ids)
    tags = defaultdict(list)
    for e in conn.execute(f"SELECT * FROM entities WHERE memory_id IN ({marks})", ids):
        tags[e["memory_id"]].append(e)
    nodes: dict[str, Row] = {}
    edges: list[Row] = []
    entity_keys: dict[tuple, str] = {}
    truncated = len(rows) > data.limit

    def node(key: str, label: str, kind: str, mid: int | None, detail: str) -> None:
        nonlocal truncated
        if key in nodes:
            return
        if len(nodes) >= data.limit:
            truncated = True
            return
        nodes[key] = {
            "id": key,
            "kind": kind,
            "memory_id": mid,
            "label": label[:32],
            "detail": detail,
        }

    for row in rows:
        if len(nodes) >= data.limit:
            truncated = True
            break
        mid = row["id"]
        key = f"m:memory:{mid}"
        owner = f"p:{row['owner_id']}:{row['persona_id']}"
        is_event = row["kind"] in ("episode", "important", "plan")
        node(
            key,
            row["text"],
            "event" if is_event and data.kind != "memory" else "memory",
            mid,
            row["text"],
        )
        node(
            owner,
            row["user_id"],
            "person",
            None,
            f"{(labels or {}).get(row['persona_id'], row['persona_id'])} · {row['platform_id']}",
        )
        if owner in nodes:
            if row["platform_id"] == "aiocqhttp" and "identity" not in nodes[owner]:
                nodes[owner]["identity"] = {field: row[field] for field in IDENTITY}
            edges.append({"source": owner, "target": key, "label": "来源"})
        for tag in tags[mid]:
            if data.kind and tag["kind"] != data.kind:
                continue
            domain = (
                row["owner_id"],
                row["persona_id"],
                row["group_id"],
                tag["kind"],
                tag["name"],
            )
            entity = entity_keys.setdefault(
                domain, f"e:{tag['kind']}:{mid}:{tag['name']}"
            )
            node(entity, tag["name"], tag["kind"], mid, tag["relation"])
            if entity in nodes:
                edges.append(
                    {"source": key, "target": entity, "label": tag["relation"]}
                )
    for entry in conn.execute(
        f"SELECT * FROM connections WHERE first_id IN ({marks}) AND second_id IN ({marks}) LIMIT 250",
        [*ids, *ids],
    ):
        first, second = (
            f"m:memory:{entry['first_id']}",
            f"m:memory:{entry['second_id']}",
        )
        if first in nodes and second in nodes:
            edges.append({"source": first, "target": second, "label": entry["reason"]})
    return {"nodes": list(nodes.values()), "edges": edges, "truncated": truncated}
