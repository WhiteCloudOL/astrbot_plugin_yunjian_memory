"""Project a bounded, traceable graph from current administrator-visible records."""

import json
import sqlite3
import time
from collections import defaultdict
from collections.abc import Sequence
from itertools import combinations

from ..access import BOUNDARY, IDENTITY, Access
from ..config import DEFAULTS
from ..recall import match_text
from ..records import Config, Row
from . import forms as f
from .library import state_sql

# The first speaker owns the record, not the whole event. Window-wide
# dependencies without cited turns serve erasure and ACLs only. In a
# dialogue, the recipient of a reply need not be one of the speakers.
PEOPLE = (
    "SELECT id,owner_id,user_id FROM memories m WHERE group_id='' OR (source NOT IN ('window','admin_window') "
    "AND (source<>'admin' OR NOT EXISTS (SELECT 1 FROM memories original "
    "WHERE original.family=m.family AND original.source='window'))) UNION ALL "
    "SELECT p.memory_id,p.owner_id,p.user_id FROM event_participants p "
    "JOIN memories v ON v.id=p.memory_id WHERE v.owner_id<>p.owner_id "
    "AND v.subject NOT IN ('context','assistant') AND (v.source IN ('summary','admin_summary') OR "
    "(v.source='admin' AND EXISTS (SELECT 1 FROM memories original "
    "WHERE original.family=v.family AND original.source='summary'))) "
    "AND (v.subject<>'dialogue' OR EXISTS (SELECT 1 FROM memories original "
    "WHERE original.family=v.family AND original.source='summary' AND "
    "(EXISTS (SELECT 1 FROM event_speakers s WHERE s.memory_id=original.id AND s.owner_id=p.owner_id) "
    "OR EXISTS (SELECT 1 FROM memory_evidence me JOIN evidence e ON e.id=me.evidence_id "
    "WHERE me.memory_id=original.id AND e.owner_id=p.owner_id AND e.role='user'))))"
)
_ROOM = (*BOUNDARY[:4], "group_id")
_ROOM_MATCH = " AND ".join(f"m.{k}=?" for k in _ROOM)
_EVENTS = ("summary", "episode", "important", "plan")


def _records(
    conn: sqlite3.Connection, access: Access, data: f.Graph, fts: bool, config: Config
) -> list[sqlite3.Row]:
    """Find matching events before limiting, including non-owning participants."""
    clause, args = access.sql()
    state, params = state_sql(config, time.time())
    clause += f" AND {state} IN ('active','fading','dormant')"
    args.extend(params)
    for field in ("persona_id", "group_id"):
        if value := getattr(data, field):
            clause += f" AND m.{field}=?"
            args.append(value)
    if data.user_id:
        clause += f" AND m.id IN (SELECT id FROM ({PEOPLE}) WHERE user_id=?)"
        args.append(data.user_id)
    if data.q:
        match, params = match_text(data.q, fts)
        clause += (
            f" AND ({match} OR m.group_id=? OR m.id IN (SELECT id FROM ({PEOPLE}) WHERE user_id=?) "
            "OR m.id IN (SELECT memory_id FROM entities WHERE name=? LIMIT 500) "
            f"OR EXISTS (SELECT 1 FROM ({PEOPLE}) a JOIN profiles b ON b.owner_id=a.owner_id "
            "WHERE a.id=m.id AND b.persona_id=m.persona_id AND (instr(b.name,?) OR instr(b.aliases,?))))"
        )
        args.extend([*params, *[data.q] * 5])
    if data.kind == "group":
        clause += " AND m.group_id<>''"
    elif data.kind and data.kind not in ("memory", "person"):
        clause += " AND (m.id IN (SELECT memory_id FROM entities WHERE kind=? ORDER BY memory_id DESC LIMIT 1000)"
        clause += (
            " OR m.kind IN ('episode','important','plan','summary'))"
            if data.kind == "event"
            else ")"
        )
        args.append(data.kind)

    focus = ""
    focus_args: list[object] = []
    priority = 0
    room: list[str] = []
    if data.focus.startswith("g:"):
        try:
            values = json.loads(data.focus[2:])
        except (ValueError, RecursionError) as exc:
            raise ValueError("无效的群聊节点") from exc
        if (
            not isinstance(values, list)
            or len(values) != len(_ROOM)
            or not all(
                isinstance(v, str)
                and 0 < len(v) <= 256
                and not any(ord(c) < 32 or 0xD800 <= ord(c) <= 0xDFFF for c in v)
                for v in values
            )
        ):
            raise ValueError("无效的群聊节点")
        room = values
        focus = " AND " + _ROOM_MATCH
        focus_args.extend(room)
    elif data.focus:
        parts = data.focus.split(":", 2)
        if len(parts) != 3:
            raise ValueError("无效的节点")
        key, kind, value = parts
        if key == "m" and kind == "memory" and value.isdigit() and len(value) <= 16:
            priority = int(value)
            focus = (
                " AND (m.id=? OR m.id IN (SELECT second_id FROM connections WHERE first_id=? "
                "UNION SELECT first_id FROM connections WHERE second_id=? "
                "UNION SELECT b.memory_id FROM entities a JOIN entities b ON a.name=b.name AND a.kind=b.kind "
                "JOIN memories ma ON ma.id=a.memory_id JOIN memories mb ON mb.id=b.memory_id "
                "WHERE a.memory_id=? AND ma.owner_id=mb.owner_id AND ma.persona_id=mb.persona_id "
                "AND ma.group_id=mb.group_id LIMIT 250) OR ("
                f"m.id IN (SELECT id FROM ({PEOPLE}) WHERE owner_id IN "
                f"(SELECT owner_id FROM ({PEOPLE}) WHERE id=?)) "
                "AND m.persona_id=(SELECT persona_id FROM memories WHERE id=?)))"
            )
            focus_args.extend([priority] * 6)
        elif key == "p":
            focus = f" AND m.id IN (SELECT id FROM ({PEOPLE}) WHERE owner_id=?) AND m.persona_id=?"
            focus_args.extend((kind, value))
        elif key == "e":
            origin, sep, name = value.partition(":")
            if not sep or not origin.isdigit() or len(origin) > 16 or not name:
                raise ValueError("无效的实体节点")
            focus = (
                " AND (m.owner_id,m.persona_id,m.group_id) IN "
                "(SELECT owner_id,persona_id,group_id FROM memories WHERE id=?) "
                "AND EXISTS (SELECT 1 FROM entities e WHERE e.memory_id=m.id AND e.name=? AND e.kind=?)"
            )
            priority = int(origin)
            focus_args.extend((priority, name, kind))
        else:
            raise ValueError("无法定位图谱节点")
    query = f" FROM memories m WHERE {clause}"
    order = (
        " ORDER BY "
        + ("(m.id=?) DESC," if priority else "")
        + "m.updated_at DESC,m.id DESC LIMIT ?"
    )
    rows = [
        row
        for row in conn.execute(
            "SELECT m.*" + query + focus + order,
            [*args, *focus_args, *([priority] if priority else []), data.limit * 2 + 1],
        )
        if access.allows(row)
    ]
    if priority and (not rows or rows[0]["id"] != priority):
        return []
    if not rows or data.group_id or priority:
        return rows
    # A busy group can occupy the entire recent slice. Use one extra indexed
    # lookup, including when expanding a room, to find older shared accounts.
    if not room:
        if len(rows) <= data.limit * 2:
            return rows
        seed = next(
            (
                r
                for r in rows
                if r["group_id"] and r["source"] not in ("window", "admin_window")
            ),
            None,
        )
        if not seed:
            return rows
        room = [seed[k] for k in _ROOM]
        query += focus
        args.extend(focus_args)
    ids = [
        r["id"]
        for r in rows[: data.limit]
        if r["source"] not in ("window", "admin_window")
        and r["subject"] != "assistant"
        and all(r[k] == v for k, v in zip(_ROOM, room, strict=True))
    ]
    if ids:
        # Only accounts already represented in the selected room can
        # introduce a record. Keep the newest witness for each other room.
        more = conn.execute(
            "SELECT m.*,max(m.updated_at) AS latest"
            + query
            + " AND "
            + " AND ".join(f"m.{k}=?" for k in _ROOM[:-1])
            + " AND m.group_id<>'' AND m.group_id<>? AND m.subject<>'assistant' "
            + f"AND m.id IN (SELECT id FROM ({PEOPLE}) WHERE owner_id IN "
            + f"(SELECT DISTINCT owner_id FROM ({PEOPLE}) WHERE id IN ({','.join('?' for _ in ids)}) LIMIT 64)) "
            + "GROUP BY m.group_id ORDER BY latest DESC,m.group_id LIMIT ?",
            [*args, *room, *ids, min(32, data.limit)],
        )
        known = {r["id"] for r in rows}
        rows.extend(r for r in more if r["id"] not in known and access.allows(r))
    return rows


def participants(
    conn: sqlite3.Connection, ids: Sequence[int]
) -> dict[int, list[sqlite3.Row]]:
    """Bind names and display hints to the selected records.

    Args:
        conn: Current dashboard read transaction.
        ids: Bounded list of previously authorized memory IDs.

    Returns:
        Distinct accounts for each record, with its owner first.
    """
    members: dict[int, list[sqlite3.Row]] = defaultdict(list)
    if not ids:
        return members
    for row in conn.execute(
        "SELECT a.id,a.owner_id,a.user_id,coalesce(nullif(p.name,''),"
        "substr(m.text,s.pos+1,s.width),a.user_id) AS name FROM "
        f"({PEOPLE}) a JOIN memories m ON m.id=a.id "
        "LEFT JOIN profiles p ON p.owner_id=a.owner_id AND p.persona_id=m.persona_id "
        "LEFT JOIN event_speakers s ON s.memory_id=a.id AND s.owner_id=a.owner_id "
        f"WHERE a.id IN ({','.join('?' for _ in ids)}) "
        "ORDER BY a.id,(m.owner_id=a.owner_id) DESC,a.owner_id",
        ids,
    ):
        members[row["id"]].append(row)
    return members


def graph(
    conn: sqlite3.Connection,
    access: Access,
    data: f.Graph,
    fts: bool,
    labels: dict[str, str] | None = None,
    *,
    config: Config = DEFAULTS,
) -> Row:
    """Render a bounded graph with evidence for every derived association.

    Args:
        conn: Database in the dashboard read transaction.
        access: Live administrator grant.
        data: Search filters and optional focus ID.
        fts: Whether SQLite full-text search is available.
        labels: Current display names keyed by stable persona ID.
        config: Effective decay policy for this snapshot.

    Returns:
        Display nodes, undirected links and a truncation indicator.
    """
    if not access.admin or not access.valid:
        raise PermissionError
    rows = _records(conn, access, data, fts, config)
    if not rows:
        return {"nodes": [], "edges": [], "truncated": False}
    ids = [r["id"] for r in rows]
    members = participants(conn, ids)
    tags: dict[int, list[sqlite3.Row]] = defaultdict(list)
    for tag in conn.execute(
        f"SELECT * FROM entities WHERE memory_id IN ({','.join('?' for _ in ids)})", ids
    ):
        tags[tag["memory_id"]].append(tag)

    # Preserve the focus, then sample rooms and joint events ahead of repetitive leaves.
    first: dict[tuple, int] = {}
    seen_in: dict[tuple, tuple[str, int]] = {}
    witnesses: set[int] = set()
    for row in rows:
        room = tuple(row[k] for k in _ROOM)
        first.setdefault(
            room if row["group_id"] else (*room, row["owner_id"]), row["id"]
        )
        if (
            row["group_id"]
            and row["subject"] != "assistant"
            and len(witnesses) < data.limit // 3
        ):
            for member in members[row["id"]]:
                prior, record = seen_in.setdefault(
                    (member["owner_id"], row["persona_id"]),
                    (row["group_id"], row["id"]),
                )
                if prior != row["group_id"]:
                    witnesses.update((record, row["id"]))
                    break
    representatives = set(first.values())
    anchor = ids[0]
    rows.sort(
        key=lambda r: (
            r["id"] != anchor,
            r["id"] not in witnesses,
            r["id"] not in representatives,
            len(members[r["id"]]) < 2,
        )
    )

    nodes: dict[str, Row] = {}
    edges: list[Row] = []
    entities: dict[tuple, str] = {}
    appearances: dict[tuple[str, str], list[int]] = defaultdict(list)
    events: dict[tuple[str, str], list[int]] = defaultdict(list)
    rooms: dict[str, dict[str, int]] = defaultdict(dict)
    displayed: list[int] = []
    truncated = False
    for row in rows:
        mid = row["id"]
        key = f"m:memory:{mid}"
        domain = tuple(row[k] for k in _ROOM)
        group = (
            "g:" + json.dumps(domain, ensure_ascii=False, separators=(",", ":"))
            if row["group_id"]
            else ""
        )
        actors = {f"p:{p['owner_id']}:{row['persona_id']}": p for p in members[mid]}
        free = data.limit - len(nodes) - 1 - int(bool(group) and group not in nodes)
        if free < 0 or (actors and free < 1 and not nodes.keys() & actors.keys()):
            truncated = True
            continue
        # Do not use the last slot for an orphaned record or an account
        # which no longer has an edge to the requested focus.
        if len(actors.keys() - nodes.keys()) > free:
            truncated = True
            if displayed:
                continue
            ordered = sorted(
                actors,
                key=lambda k: (k != data.focus, actors[k]["user_id"] != data.user_id),
            )
            actors = {k: actors[k] for k in ordered[:free]}
        displayed.append(mid)
        event = row["kind"] in _EVENTS and data.kind != "memory"
        nodes[key] = dict(
            id=key,
            kind="event" if event else "memory",
            memory_id=mid,
            label=row["text"][:32],
            detail=row["text"],
        )
        identity = {field: row[field] for field in IDENTITY}
        persona = (labels or {}).get(row["persona_id"], row["persona_id"])
        detail = f"{persona} · {row['platform_id']} · {row['adapter_id']}"
        if group:
            nodes.setdefault(
                group,
                dict(
                    id=group,
                    kind="group",
                    memory_id=None,
                    identity=identity,
                    label=f"群 {row['group_id']}",
                    detail=detail,
                ),
            )
            edges.append(
                dict(source=group, target=key, label="来源群聊", kind="origin")
            )
        for account, member in actors.items():
            if account not in nodes:
                nodes[account] = dict(
                    id=account,
                    kind="person",
                    memory_id=None,
                    identity={**identity, "user_id": member["user_id"]},
                    label=member["name"],
                    detail=detail,
                )
            edges.append(
                dict(
                    source=account,
                    target=key,
                    label="参与" if len(actors) > 1 else "来源",
                    kind="participant",
                )
            )
            if group:
                appearances[account, group].append(mid)
                if row["subject"] != "assistant":
                    rooms[account].setdefault(group, mid)
        # For large events the event itself connects all actors. Never
        # fabricate a quadratic clique or persist a social relationship.
        if 2 <= len(actors) and len(members[mid]) <= 8:
            for pair in combinations(sorted(actors), 2):
                events[pair].append(mid)
        for tag in tags[mid]:
            if data.kind and tag["kind"] != data.kind:
                continue
            index = (
                row["owner_id"],
                row["persona_id"],
                row["group_id"],
                tag["kind"],
                tag["name"],
            )
            entity = entities.setdefault(index, f"e:{tag['kind']}:{mid}:{tag['name']}")
            if entity not in nodes:
                if len(nodes) >= data.limit:
                    truncated = True
                    continue
                nodes[entity] = dict(
                    id=entity,
                    kind=tag["kind"],
                    memory_id=mid,
                    label=tag["name"][:32],
                    detail=tag["relation"],
                )
            edges.append(dict(source=key, target=entity, label=tag["relation"]))

    for (person, room_id), references in appearances.items():
        edges.append(
            dict(
                source=person,
                target=room_id,
                kind="appearance",
                label="群内记录",
                count=len(references),
                memory_ids=references[:3],
            )
        )
    for (left, right), references in events.items():
        edges.append(
            dict(
                source=left,
                target=right,
                kind="coevent",
                label="共同事件",
                count=len(references),
                memory_ids=references[:3],
            )
        )
    shared: set[tuple[str, str]] = set()
    for seen in rooms.values():
        # For an account in many rooms, use the focused (or latest) one
        # as a hub. Do not discard rooms past the direct-pair cutoff.
        ordered_rooms = sorted(seen, key=lambda k: k != data.focus)
        pairs = (
            combinations(ordered_rooms, 2)
            if len(seen) <= 8
            else ((ordered_rooms[0], other) for other in ordered_rooms[1:])
        )
        shared.update((min(a, b), max(a, b)) for a, b in pairs)
    for left, right in sorted(shared):
        via = [p for p, seen in rooms.items() if left in seen and right in seen]
        edges.append(
            dict(
                source=left,
                target=right,
                label="共同参与者",
                kind="shared",
                count=len(via),
                via=via[:3],
                memory_ids=[rooms[p][g] for p in via[:3] for g in (left, right)],
            )
        )
    marks = ",".join("?" for _ in displayed)
    for entry in conn.execute(
        f"SELECT * FROM connections WHERE first_id IN ({marks}) AND second_id IN ({marks}) LIMIT 250",
        [*displayed, *displayed],
    ):
        edges.append(
            dict(
                source=f"m:memory:{entry['first_id']}",
                target=f"m:memory:{entry['second_id']}",
                label=entry["reason"],
            )
        )
    return {"nodes": list(nodes.values()), "edges": edges, "truncated": truncated}
