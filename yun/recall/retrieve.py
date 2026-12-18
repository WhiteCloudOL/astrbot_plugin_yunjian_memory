"""Bounded recall paths and live revalidation shared by chat, tools and the lab."""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Mapping, Sequence
from typing import Any, NamedTuple

from ..access import Access
from ..write import clean, lifecycle
from .query import Query
from .text import normalize, terms


class Hit(NamedTuple):
    """An immutable reference suitable for a candidate cache. No chat text."""

    doc: int
    score: float
    evidence_id: int = 0


type Paths = dict[str, tuple[Hit, ...]]
type Where = tuple[str, list[Any]]
type Records = dict[int, dict[str, Any]]


def match_text(text: str, fts: bool, limit: int = 5000) -> Where:
    """Build an intersected, bounded keyword filter for the admin memory list.

    Args:
        text: Untrusted input converted to quoted literal terms.
        fts: Database's text indexing capability.
        limit: Maximum recent matching IDs considered for paging.

    Returns:
        SQL condition for table alias m and the bound values. Callers must
        separately apply authorization and all requested metadata filters.
    """
    query = text[:512].strip()
    if not query:
        return "(0)", []
    bound = min(50000, max(1, limit))
    tokens = terms(query)[:24]
    exact = (
        "SELECT id FROM (SELECT id,text FROM memories ORDER BY id DESC LIMIT ?) "
        "WHERE instr(lower(text),lower(?))>0"
    )
    if not tokens:
        return f"(m.id IN ({exact}))", [bound, query]
    if fts:
        expression = "tokens: (" + " AND ".join(f'"{word}"' for word in tokens) + ")"
        lookup = (
            "SELECT rowid FROM recall_memory_fts "
            "WHERE recall_memory_fts MATCH ? ORDER BY rowid DESC LIMIT ?"
        )
        parameters = [expression, bound]
    else:
        marks = ",".join("?" for _ in tokens)
        lookup = (
            "SELECT doc FROM recall_memory_terms "
            f"WHERE term IN ({marks}) GROUP BY doc HAVING count(*)=? "
            "ORDER BY doc DESC LIMIT ?"
        )
        parameters = [*tokens, len(tokens), bound]
    # Every exact Han substring is already covered by its intersected grams.
    # Also support fragments inside identifiers with a bounded literal scan.
    if re.search(r"[^\u3400-\u9fff\s]", query):
        return (
            f"(m.id IN (SELECT * FROM ({lookup}) UNION {exact} ORDER BY 1 DESC LIMIT ?))",
            [*parameters, bound, query, bound],
        )
    return f"(m.id IN ({lookup}))", parameters


def _text_path(
    conn: sqlite3.Connection,
    where: Where,
    query: Query,
    fts: bool,
    *,
    audiences: Sequence[str] | None,
    evidence: bool = False,
    summary: bool = False,
) -> tuple[Hit, ...]:
    clause, args = where
    label = "evidence" if evidence else "memory"
    table = f"recall_{label}_{'fts' if fts else 'terms'}"
    doc = "rowid" if fts else "doc"
    if evidence and not query.summaries_only:
        join = (
            f"CROSS JOIN evidence e ON e.id={table}.{doc} "
            "CROSS JOIN memory_evidence me ON me.evidence_id=e.id "
            "CROSS JOIN memories m ON m.id=me.memory_id "
        )
        extra = "e.id"
    else:
        join = f"CROSS JOIN memories m ON m.id={table}.{doc} "
        extra = "0"
    if summary:
        clause += " AND m.kind='summary'"
    elif not evidence:
        clause += " AND m.kind<>'summary'"
    scores: dict[int, tuple[float, int]] = {}
    words = query.words
    if (not words and not query.anchors) or audiences == ():
        return ()
    named = [terms(anchor)[:16] for anchor in query.anchors]
    identifiers = [word for word in words if any(ch.isdigit() for ch in word)]
    if fts:
        # Seek rare conjunctions before collecting a bounded recent disjunction.
        # Ranking a broad OR over the whole database punishes common Chinese words.
        if named:
            # Quoted titles are literal anchors. A broad OR would bury older hits.
            groups = [
                " OR ".join(
                    "(" + " AND ".join(f'"{word}"' for word in title) + ")"
                    for title in named
                )
            ]
        elif identifiers:
            groups = [" OR ".join(f'"{word}"' for word in identifiers)]
        else:
            groups = [" OR ".join(f'"{word}"' for word in words)]
            if len(words) > 1:
                groups.insert(0, " AND ".join(f'"{word}"' for word in words))
        filters = ""
        if audiences and len(audiences) <= 64:
            filters += (
                " AND partition: (" + " OR ".join(f'"{a}"' for a in audiences) + ")"
            )
        if summary:
            filters += ' AND category: "summary"'
        elif not evidence:
            filters += ' NOT category: "summary"'
        sql = (
            f"SELECT m.id,-bm25({table},1,0,0),{extra} FROM {table} {join}"
            f"WHERE {table} MATCH ? AND {clause} ORDER BY {table}.rowid DESC LIMIT 256"
        )
        for expr in groups:
            match = f"tokens: ({expr}){filters}"
            for memory_id, score, evidence_id in conn.execute(sql, (match, *args)):
                if score > scores.get(memory_id, (-1, 0))[0]:
                    scores[memory_id] = (score, evidence_id)
    else:
        sql = (
            f"SELECT m.id,{extra} FROM {table} {join} WHERE {table}.term=? "
            f"AND {clause} ORDER BY {table}.doc DESC LIMIT 96"
        )
        for word in dict.fromkeys((*words, *(w for title in named for w in title))):
            for memory_id, evidence_id in conn.execute(sql, (word, *args)):
                points, _ = scores.get(memory_id, (0, 0))
                scores[memory_id] = (points + 1, evidence_id)
    best = max((v[0] for v in scores.values()), default=1.0) or 1.0
    ranked = sorted(scores, key=lambda i: (scores[i][0], i), reverse=True)[:32]
    return tuple(Hit(i, scores[i][0] / best, scores[i][1]) for i in ranked)


def _entities(
    conn: sqlite3.Connection, where: Where, names: Sequence[str]
) -> tuple[Hit, ...]:
    if not names:
        return ()
    clause, args = where
    marks = ",".join("?" for _ in names)
    rows = conn.execute(
        "SELECT m.id,length(t.name) FROM entities t CROSS JOIN memories m "
        "ON m.id=t.memory_id WHERE "
        f"t.name COLLATE NOCASE IN ({marks}) AND {clause} LIMIT 128",
        (*names, *args),
    )
    lengths: dict[int, int] = {}
    for doc, size in rows:
        lengths[doc] = max(size, lengths.get(doc, 0))
    ranked = sorted(lengths, key=lambda i: (lengths[i], i), reverse=True)[:24]
    return tuple(Hit(i, min(1.0, 0.8 + lengths[i] / 24)) for i in ranked)


def primary(
    conn: sqlite3.Connection, query: Query, where: Where, fts: bool, access: Access
) -> Paths:
    """Probe local text, exact attribute, entity, calendar and plan indexes."""
    clause, args = where
    paths: Paths = {}

    def recent(
        limit: int,
        *,
        kinds: tuple[str, ...] = (),
        attribute: str = "",
        exclude_summary: bool = False,
    ) -> list[tuple[int, str, str]]:
        # A single ORDER BY across many scopes can scan a huge unrelated
        # audience. Bound work within each known partition before merging.
        scopes = access.audiences
        partitions = scopes if scopes and len(scopes) <= 16 else (None,)
        clock = "valid_from" if query.mention else "event_at"
        ranked = []
        for partition in partitions:
            for kind in kinds or ("",):
                restrictions = ""
                index = ""
                params = []
                if partition is not None:
                    restrictions += " AND m.audience=?"
                    params.append(partition)
                    index = " INDEXED BY " + (
                        "recall_audience_slot"
                        if attribute
                        else "recall_audience_kind"
                        if kind
                        else "recall_mentioned"
                        if query.mention
                        else "recall_audience_time"
                    )
                if kind:
                    restrictions += " AND m.kind=?"
                    params.append(kind)
                elif exclude_summary:
                    restrictions += " AND m.kind<>'summary'"
                if attribute:
                    restrictions += " AND m.attribute=?"
                    params.append(attribute)
                rows = conn.execute(
                    f"SELECT m.{clock},m.id,m.kind,m.plan_status FROM memories m{index} "
                    f"WHERE {clause}{restrictions} "
                    f"ORDER BY m.{clock} DESC,m.id DESC LIMIT ?",
                    (*args, *params, limit),
                )
                ranked.extend(tuple(row) for row in rows)
        ranked.sort(reverse=True)
        return [(doc, kind, status) for _, doc, kind, status in ranked[:limit]]

    if query.words or query.anchors:
        paths["全文"] = _text_path(conn, where, query, fts, audiences=access.audiences)
    if query.kinds or (not query.words and (query.explicit or query.historical)):
        kinds = tuple(k for k in query.kinds if k != "plan")
        if kinds or not query.kinds:
            rows = recent(
                40,
                kinds=(*kinds, "core", "fact") if kinds else (),
                exclude_summary=False,
            )
            hits = {
                doc: Hit(doc, 0.84 if kind in kinds else 0.62) for doc, kind, _ in rows
            }
            if query.mention and not query.words and not kinds:
                # Recaps concern what was said most recently, even when the
                # speaker described something that happened a long time ago.
                hits = {
                    doc: Hit(doc, 1.0 - index * 0.1)
                    for index, (doc, _, _) in enumerate(rows[:4])
                }
            if query.attribute:
                for doc, _, _ in recent(24, attribute=query.attribute):
                    hits[doc] = Hit(doc, 1.0)
            paths["事实"] = tuple(sorted(hits.values(), key=lambda h: -h.score)[:32])
    if query.words and (query.personal or query.complex or "relation" in query.kinds):
        names = dict.fromkeys(query.words)
        for segment in re.findall(r"[\u3400-\u9fff]{3,}", normalize(query.text)[:160]):
            for width in (3, 4, 5, 6, 8):
                for offset in range(len(segment) - width + 1):
                    names.setdefault(segment[offset : offset + width])
                    if len(names) >= 112:
                        break
                if len(names) >= 112:
                    break
        paths["实体"] = _entities(conn, where, tuple(names)[:112])
    if query.start is not None or query.end is not None:
        paths["时间"] = tuple(Hit(doc, 1.0) for doc, _, _ in recent(32))
    if "plan" in query.kinds:
        paths["约定"] = tuple(
            Hit(doc, 1.0 if status == "pending" else 0.78)
            for doc, _, status in recent(32, kinds=("plan",))
        )
    return paths


def secondary(
    conn: sqlite3.Connection,
    query: Query,
    where: Where,
    fts: bool,
    access: Access,
    anchors: tuple[int, ...],
) -> Paths:
    """Look for source evidence, session summaries, versions or one extra graph hop."""
    clause, args = where
    paths: Paths = {}
    if anchors:
        marks = ",".join("?" for _ in anchors)
        anchors = tuple(
            doc
            for (doc,) in conn.execute(
                f"SELECT m.id FROM memories m WHERE m.id IN ({marks}) AND {clause}",
                (*anchors, *args),
            )
        )
    raw, raw_args = access.raw_sql("e")
    owner, owner_args = access.raw_sql("m")
    roles = (
        "e.role='assistant'"
        if query.own_reply
        else "e.role IN ('user','manual','image','assistant')"
    )
    raw_where = (
        f"{clause} AND {owner} AND {raw} AND {roles}",
        [*args, *owner_args, *raw_args],
    )
    if not query.summaries_only and raw != "(0)" and owner != "(0)":
        originals = _text_path(
            conn,
            raw_where,
            query,
            fts,
            evidence=True,
            audiences=None if access.admin else (access.identity.owner,),
        )
        by_id = {h.doc: h for h in originals}
        if anchors:
            marks = ",".join("?" for _ in anchors)
            rows = conn.execute(
                "SELECT m.id,e.id FROM memory_evidence me "
                "JOIN evidence e ON e.id=me.evidence_id JOIN memories m ON m.id=me.memory_id "
                f"WHERE m.id IN ({marks}) AND {raw_where[0]} ORDER BY e.at DESC LIMIT 24",
                (*anchors, *raw_where[1]),
            )
            for doc, evidence_id in rows:
                by_id.setdefault(doc, Hit(doc, 0.55, evidence_id))
        paths["原文"] = tuple(by_id.values())
    if query.historical or query.raw or query.complex:
        summaries = _text_path(
            conn, where, query, fts, summary=True, audiences=access.audiences
        )
        if not summaries and anchors:
            marks = ",".join("?" for _ in anchors)
            summaries = tuple(
                Hit(doc, 0.67)
                for (doc,) in conn.execute(
                    f"SELECT m.id FROM memories m WHERE {clause} AND m.kind='summary' "
                    "AND (m.owner_id,m.persona_id,m.source_session_id,m.conversation_id) IN ("
                    "SELECT a.owner_id,a.persona_id,a.source_session_id,a.conversation_id FROM "
                    f"memories a WHERE a.id IN ({marks})) ORDER BY m.event_at DESC LIMIT 8",
                    (*args, *anchors),
                )
            )
        paths["摘要"] = summaries
    if anchors and (query.compare or query.complex or query.historical):
        marks = ",".join("?" for _ in anchors)
        paths["版本"] = tuple(
            Hit(doc, 0.94)
            for (doc,) in conn.execute(
                f"SELECT m.id FROM memories m INDEXED BY memory_family WHERE {clause} AND m.family IN "
                f"(SELECT a.family FROM memories a WHERE a.id IN ({marks})) "
                "ORDER BY m.valid_from DESC LIMIT 24",
                (*args, *anchors),
            )
        )
        if query.complex:
            names = tuple(
                name
                for (name,) in conn.execute(
                    f"SELECT DISTINCT name FROM entities WHERE memory_id IN ({marks}) LIMIT 12",
                    anchors,
                )
            )
            paths["关联"] = _entities(conn, where, names)
    return paths


def hydrate(
    conn: sqlite3.Connection,
    query: Query,
    access: Access,
    now: float,
    config: Mapping[str, Any],
    paths: Paths,
) -> Records:
    """Re-read and authorize each candidate and raw snippet in one database snapshot."""
    docs = {h.doc for hits in paths.values() for h in hits}
    if not docs or not access.valid:
        return {}
    clause, args = query.where(access, now)
    marks = ",".join("?" for _ in docs)
    # NOT INDEXED keeps rowid lookups available and prevents an audience
    # range scan for a large IN list of already bounded candidate IDs.
    rows = conn.execute(
        f"SELECT m.* FROM memories m NOT INDEXED WHERE m.id IN ({marks}) AND {clause}",
        (*docs, *args),
    )
    records = {}
    for row in rows:
        item = dict(row)
        if not access.allows(item):
            continue
        state = lifecycle(item, now, config)
        if state in {"superseded", "expired"} and not query.historical:
            continue
        if state == "archived" and not query.archive:
            continue
        if state == "deleted" or not (body := clean(item["text"])):
            continue
        item["text"] = body
        item["state"] = state
        records[row["id"]] = item
    evidence = {
        (h.evidence_id, h.doc) for h in paths.get("原文", ()) if h.doc in records
    }
    if evidence:
        raw, raw_args = access.raw_sql("e")
        eids = {eid for eid, _ in evidence}
        ids = ",".join("?" for _ in eids)
        if not query.historical:
            raw += (
                " AND NOT EXISTS (SELECT 1 FROM memory_evidence x JOIN memories old "
                "ON old.id=x.memory_id WHERE x.evidence_id=e.id AND "
                "(old.state IN ('deleted','expired','superseded') OR old.valid_to<=?))"
            )
            raw_args.append(now)
        rows = conn.execute(
            "SELECT e.*,me.memory_id FROM evidence e JOIN memory_evidence me "
            f"ON e.id=me.evidence_id WHERE e.id IN ({ids}) AND {raw} "
            "AND e.role IN ('user','manual','image','assistant') AND e.at>=?",
            (*eids, *raw_args, now - config.get("evidence_days", 60) * 86400),
        )
        for row in rows:
            doc = row["memory_id"]
            if (row["id"], doc) not in evidence or not access.allows_raw(row):
                continue
            if access.allows_raw(records[doc]) and (body := clean(row["text"])):
                if query.own_reply and row["role"] != "assistant":
                    continue
                records[doc]["_evidence"] = body
                records[doc]["_role"] = row["role"]
                records[doc]["_said_at"] = row["at"]
    return records
