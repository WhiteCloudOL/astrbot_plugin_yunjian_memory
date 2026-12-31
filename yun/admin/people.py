"""Traceable profiles for account owners and verified event participants."""

import json
import math
import sqlite3
import time
from dataclasses import replace

from ..access import IDENTITY, Access, Identity, digest
from ..config import DEFAULTS
from ..records import Config, Row, present
from ..write import clean
from . import forms as f
from .library import state_sql, visible_sql
from .network import PEOPLE, participants
from .network import graph as graph


def _profile_snapshot(
    conn: sqlite3.Connection, who: Identity
) -> tuple[sqlite3.Row | None, str]:
    # Only persisted, editable fields affect this revision. Arriving messages
    # or a profile's changing familiarity cannot invalidate a user's draft.
    profile = conn.execute(
        "SELECT name,aliases,binding,link_revision FROM profiles WHERE owner_id=? AND persona_id=?",
        (who.owner, who.persona_id),
    ).fetchone()
    return profile, digest(
        who.owner, who.persona_id, tuple(profile) if profile else None
    )


def _card(
    conn: sqlite3.Connection,
    who: Identity,
    count: int,
    last: float,
    projection: tuple[str, list],
) -> Row:
    state, params = projection
    profile, version = _profile_snapshot(conn, who)
    recent = conn.execute(
        "SELECT value FROM memories m WHERE owner_id=? AND persona_id=? "
        "AND attribute IN ('profile.name','profile.address') AND polarity=1 "
        f"AND {state} IN ('active','fading') AND value<>'' AND valid_to IS NULL "
        "ORDER BY updated_at DESC LIMIT 1",
        (who.owner, who.persona_id, *params),
    ).fetchone()
    signals = conn.execute(
        "SELECT count(*) days, max(last_at) last_at FROM activity_days WHERE owner_id=? AND persona_id=?",
        (who.owner, who.persona_id),
    ).fetchone()
    # Drive each card from the account indexes, even for a single-persona store.
    occasions = conn.execute(
        f"SELECT count(*) FROM (SELECT 1 FROM ({PEOPLE}) a CROSS JOIN memories m ON m.id=a.id "
        "WHERE a.owner_id=? AND m.persona_id=? "
        f"AND {state} IN ('active','fading') AND kind IN ('important','relation','episode','plan','emotion','summary') "
        "AND confidence>=.7 LIMIT 12)",
        (who.owner, who.persona_id, *params),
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
        "profile_version": version,
        "count": count,
        "last_at": signals["last_at"] or last,
        "familiarity": round(familiar, 4),
    }


def people(
    conn: sqlite3.Connection, access: Access, data: f.People, config: Config = DEFAULTS
) -> Row:
    """Page by real identity, keeping same-nickname users and personas separate."""
    if not access.admin or not access.valid:
        raise PermissionError
    now = time.time()
    clause, args = visible_sql(access, config, now)
    projection = state_sql(config, now)
    if data.persona_id:
        clause += " AND m.persona_id=?"
        args.append(data.persona_id)
    # Resolve names after grouping. An account may have thousands of
    # memories, but its identity and aliases need checking only once.
    base = (
        "SELECT max(m.id) id,a.owner_id,a.user_id AS person_id,m.persona_id,count(*) n,max(m.updated_at) last "
        f"FROM ({PEOPLE}) a JOIN memories m ON m.id=a.id "
        f"WHERE {clause} GROUP BY a.owner_id,m.persona_id"
    )
    search = ""
    if data.q:
        state, params = projection
        search = (
            "LEFT JOIN profiles p ON c.owner_id=p.owner_id AND c.persona_id=p.persona_id "
            "WHERE instr(c.person_id,?) OR instr(p.name,?) OR instr(p.aliases,?) OR "
            "(c.owner_id,c.persona_id) IN (SELECT m.owner_id,m.persona_id FROM memories m "
            "WHERE m.attribute IN ('profile.name','profile.address') AND m.polarity=1 AND m.valid_to IS NULL "
            f"AND instr(m.value,?) AND {state} IN ('active','fading')) "
        )
        args.extend([data.q] * 4 + params)
    rows = conn.execute(
        f"WITH cards AS ({base}) SELECT m.*,c.person_id,c.n,c.last,count(*) OVER() total FROM cards c "
        f"JOIN memories m ON c.id=m.id {search}ORDER BY last DESC,c.id DESC,c.person_id LIMIT ? OFFSET ?",
        [*args, data.size, (data.page - 1) * data.size],
    ).fetchall()
    return {
        "items": [
            _card(
                conn,
                replace(Identity.from_row(r), user_id=r["person_id"]),
                r["n"],
                r["last"],
                projection,
            )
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
    now = time.time()
    clause, args = visible_sql(access, config, now)
    rows = [
        r
        for r in conn.execute(
            f"SELECT m.*,count(*) OVER() n FROM ({PEOPLE}) a CROSS JOIN memories m ON m.id=a.id "
            "WHERE a.owner_id=? AND m.persona_id=? "
            f"AND {clause} ORDER BY m.event_at DESC,m.id DESC LIMIT 160",
            (who.owner, who.persona_id, *args),
        )
        if access.allows(r)
    ]
    if not rows:
        raise ValueError("未找到人物记录")
    source = replace(Identity.from_row(rows[0]), user_id=who.user_id)
    state, params = state_sql(config, now)
    memories = [present(r, config, now) for r in rows]
    relations = [
        dict(r)
        for r in conn.execute(
            "SELECT e.* FROM entities e JOIN memories m ON m.id=e.memory_id "
            f"WHERE {clause} AND m.owner_id=? AND m.persona_id=? AND e.kind IN ('person','relation') "
            f"AND {state} IN ('active','fading') ORDER BY m.event_at DESC LIMIT 60",
            [*args, who.owner, who.persona_id, *params],
        )
    ]
    # A joint event is readable from each profile. Never copy another
    # participant's personal facts or attach an account by its display name.
    active = [
        r
        for r in memories
        if r["state"] in ("active", "fading", "dormant")
        and r["group_id"]
        and r["source"] in {"summary", "admin", "admin_summary"}
    ]
    peers = participants(conn, [r["id"] for r in active])
    shared: dict[str, Row] = {}
    for record in active:
        for member in peers[record["id"]]:
            if member["owner_id"] == who.owner:
                continue
            shared.setdefault(
                member["owner_id"],
                {
                    "memory_id": record["id"],
                    "kind": "person",
                    "name": member["name"],
                    "identity": {
                        **{k: record[k] for k in IDENTITY},
                        "user_id": member["user_id"],
                    },
                    "relation": "共同参与",
                },
            )
    history = [
        dict(r)
        for r in conn.execute(
            "SELECT day,count FROM activity_days WHERE owner_id=? AND persona_id=? ORDER BY day DESC LIMIT 90",
            (who.owner, who.persona_id),
        )
    ]
    return {
        "person": _card(
            conn, source, rows[0]["n"], rows[0]["updated_at"], (state, params)
        ),
        "graph_focus": f"p:{who.owner}:{who.persona_id}",
        "memories": memories,
        "relations": list(shared.values())[:24] + relations,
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
        data.profile_version is not None
        and _profile_snapshot(conn, who)[1] != data.profile_version
    ):
        raise ValueError("人物资料或绑定已变化，请刷新详情后重新确认")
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
        "INSERT INTO profiles(owner_id,persona_id,name,aliases,binding,platform_id,adapter_id,bot_id,user_id)"
        " VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(owner_id,persona_id) DO UPDATE SET "
        "name=excluded.name,aliases=excluded.aliases,binding=excluded.binding,platform_id=excluded.platform_id,adapter_id=excluded.adapter_id,bot_id=excluded.bot_id,user_id=excluded.user_id",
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
