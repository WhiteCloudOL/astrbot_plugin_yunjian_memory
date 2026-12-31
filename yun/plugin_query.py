"""Read-only, exact-source queries for authenticated in-process integrations."""

import sqlite3
import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .access import IDENTITY, Access, Identity, digest, participant_sql
from .records import PLAN_STATES, Row
from .write.dates import weekend_only
from .write.lifecycle import lifecycle, retained_sql
from .write.types import KINDS

if TYPE_CHECKING:
    from .service import Memory


type Moment = Annotated[float, Field(ge=0, lt=253402300800, allow_inf_nan=False)]
type RecordId = Annotated[int, Field(gt=0, le=2**63 - 1)]
type Subject = Literal[
    "self", "context", "interaction", "image", "reported", "assistant", "dialogue"
]
MAX_PAGE = 20
PURPOSES = ("recall", "followup")
FIELDS = (
    "id",
    "revision",
    "text",
    "kind",
    "subject",
    "subject_name",
    "plan_status",
    "user_id",
    "group_id",
    "source_session_id",
    "conversation_id",
    "scope",
    "event_at",
    "valid_from",
    "valid_to",
)


class Range(BaseModel):
    """An inclusive lower bound and exclusive upper bound, in Unix seconds."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    start: Moment | None = None
    end: Moment | None = None


class Filters(BaseModel):
    """The caller can narrow an authorized set but cannot assign an audience."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    query: str = Field(default="", max_length=256)
    kinds: list[str] | None = Field(default=None, min_length=1, max_length=len(KINDS))
    subjects: list[Subject] | None = Field(default=None, min_length=1, max_length=7)
    plan_status: str | list[str] | None = Field(default=None)
    event_at: Range | None = None
    ids: list[RecordId] | None = Field(default=None, min_length=1, max_length=100)
    include_dormant: bool = False
    include_participation: bool = False
    include_timing: bool = False

    @classmethod
    def parse(cls, raw: Mapping[str, Any] | None) -> "Filters":
        """Validate a detached filter snapshot without echoing the request."""
        try:
            data = cls.model_validate({} if raw is None else dict(raw))
        except (TypeError, ValueError, ValidationError):
            raise ValueError("无效的记忆查询条件") from None
        statuses = (
            [data.plan_status]
            if isinstance(data.plan_status, str)
            else data.plan_status
        )
        interval = data.event_at
        if (
            "\x00" in data.query
            or any(k not in KINDS for k in data.kinds or ())
            or (
                statuses is not None
                and (
                    not 1 <= len(statuses) <= len(PLAN_STATES)
                    or any(s not in PLAN_STATES for s in statuses)
                )
            )
            or interval
            and (
                interval.start is None
                and interval.end is None
                or interval.start is not None
                and interval.end is not None
                and interval.start >= interval.end
            )
        ):
            raise ValueError("无效的记忆查询条件")
        return data


@dataclass(frozen=True, slots=True)
class Position:
    """Only the integration holding this opaque cursor may resume a page."""

    key: str
    ceiling: int
    event_at: float
    ident: int


@dataclass(frozen=True, slots=True)
class Result:
    """A transient summary and a fingerprint of its authorization dependencies."""

    item: Row
    signature: str
    owner: str
    guard: Row
    linked: tuple[Identity, ...]


async def read_page(
    memory: "Memory",
    access: Access,
    filters: Filters,
    key: str,
    limit: int,
    cursor: Position | None = None,
) -> tuple[list[Result], Position | None]:
    """Filter before pagination and revalidate WebChat sources before disclosure.

    Args:
        memory: Active plugin storage.
        access: Current grant with its exact source predicates.
        filters: Validated restrictions.
        key: Cursor scope, including the requesting identity and filters.
        limit: Requested page length.
        cursor: Last returned key and initial high-water mark.

    Returns:
        At most one page and an optional continuation. No hit or reinforcement
        counters change. No model is contacted.
    """
    who = access.identity
    now = time.time()
    if cursor is not None and cursor.key != key:
        raise ValueError("游标与本次查询不匹配")
    if not access.valid:
        return [], None
    version = memory.db.version
    clause, args = access.sql()
    retained, params = retained_sql(memory.config, now)
    clause += f" AND {retained}"
    args.extend(params)
    clause += " AND m.state IN ('active','fading','dormant') AND m.valid_from<=? AND (m.valid_to IS NULL OR m.valid_to>?)"
    args.extend([now, now])
    last_key = (cursor.event_at, cursor.ident) if cursor else None
    ceiling = cursor.ceiling if cursor else None
    if filters.query.strip():
        clause += " AND instr(lower(m.text),lower(?))>0"
        args.append(filters.query.strip())
    for field, values in (
        ("id", filters.ids),
        ("kind", filters.kinds),
        ("subject", filters.subjects),
        ("plan_status", filters.plan_status),
    ):
        if values is None:
            continue
        subset = [values] if isinstance(values, str) else values
        clause += f" AND m.{field} IN ({','.join('?' for _ in subset)})"
        args.extend(subset)
    if period := filters.event_at:
        if period.start is not None:
            clause += " AND m.event_at>=?"
            args.append(period.start)
        if period.end is not None:
            clause += " AND m.event_at<?"
            args.append(period.end)
    allowed = {"active", "fading"}
    if filters.include_dormant:
        allowed.add("dormant")

    def select(conn: sqlite3.Connection) -> tuple[list[Row], int]:
        maximum = (
            ceiling
            if ceiling is not None
            else conn.execute("SELECT coalesce(max(id),0) FROM memories").fetchone()[0]
        )
        result = []
        # A live lifecycle projection can exclude any number of stored rows.
        # Iterate the SQLite cursor to fill the page *after* those checks.
        seek = " AND (m.event_at,m.id)<(?,?)" if last_key else ""
        for record in conn.execute(
            f"SELECT m.*,{participant_sql()} AS _participant FROM memories m "
            f"WHERE {clause} AND m.id<=?{seek} ORDER BY m.event_at DESC,m.id DESC",
            [who.owner, *args, maximum, *(last_key or ())],
        ):
            row = dict(record)
            if (
                not access.allows(row)
                or lifecycle(row, now, memory.config) not in allowed
            ):
                continue
            result.append(row)
            if len(result) > limit:
                break
        for row in result:
            mid = row["id"]
            deps = [
                r[0]
                for r in conn.execute(
                    "SELECT uid FROM memory_sources WHERE memory_id=? ORDER BY uid",
                    (mid,),
                )
            ]
            members = [
                (r[0], r[1])
                for r in conn.execute(
                    "SELECT owner_id,user_id FROM event_participants WHERE memory_id=? ORDER BY owner_id",
                    (mid,),
                )
            ]
            row["_members"] = members
            linked_revisions = []
            if row["owner_id"] != who.owner and any(
                other.owner == row["owner_id"] for other in access.linked_accounts
            ):
                linked_revisions = [
                    tuple(r)
                    for r in conn.execute(
                        "SELECT owner_id,link_revision FROM profiles WHERE persona_id=? AND owner_id IN (?,?) ORDER BY owner_id",
                        (who.persona_id, who.owner, row["owner_id"]),
                    )
                ]
            row["_signature"] = digest(
                *(
                    row[f]
                    for f in (
                        *IDENTITY,
                        "uid",
                        "revision",
                        "scope",
                        "audience",
                        "visibility",
                        "source",
                        "kind",
                        "subject_name",
                        "event_at",
                        "valid_from",
                        "valid_to",
                        "subject",
                        "plan_status",
                        "text",
                    )
                ),
                deps,
                members,
                linked_revisions,
            )
            if filters.include_participation:
                speech = conn.execute(
                    "SELECT said_at FROM event_speakers WHERE memory_id=? AND owner_id=?",
                    (mid, who.owner),
                ).fetchone()
                row["participation"] = {
                    "is_owner": row["owner_id"] == who.owner,
                    "is_participant": row["_participant"] == who.owner,
                    "said_at": speech[0] if speech else None,
                }
            if filters.include_timing:
                time_info = conn.execute(
                    "SELECT precision,zone FROM memory_targets WHERE memory_id=?",
                    (mid,),
                ).fetchone()
                # A stored representative Saturday is useful for searching,
                # but by itself cannot establish a follow-up deadline.
                if time_info and weekend_only(row["text"]):
                    time_info = None
                row["time_precision"] = time_info[0] if time_info else "unknown"
                row["target_time"] = (
                    {
                        "at": row["event_at"],
                        "precision": time_info[0],
                        "timezone": time_info[1],
                    }
                    if time_info
                    else None
                )
        return result, maximum

    rows: list[Row] = []
    while len(rows) <= limit:
        batch, ceiling = await memory.db.read(select)
        if not batch:
            break
        blocked: set[int] = set()
        ids = tuple(row["id"] for row in batch)
        verified = await memory.ledger.verify(memories=ids, blocked=blocked)
        if not access.valid or memory.db.version != version:
            raise StaleRead
        if not verified and not blocked:
            raise StaleRead
        rows.extend(row for row in batch if row["id"] not in blocked)
        if len(batch) <= limit:
            break
        last_key = (batch[-1]["event_at"], batch[-1]["id"])
    if not rows or ceiling is None:
        return [], None
    if not access.valid or memory.db.version != version:
        raise StaleRead
    finished = time.time()
    if any(
        lifecycle(r, finished, memory.config) not in allowed
        or finished < r["valid_from"]
        for r in rows
    ):
        raise StaleRead
    result = [
        Result(
            {
                k: row[k]
                for k in (*FIELDS, "participation", "time_precision", "target_time")
                if k in row
            },
            row["_signature"],
            row["owner_id"],
            {
                k: row[k]
                for k in (
                    *IDENTITY,
                    "owner_id",
                    "scope",
                    "visibility",
                    "audience",
                    "source",
                    "_participant",
                    "_members",
                )
            },
            access.linked_accounts,
        )
        for row in rows[:limit]
    ]
    last = result[-1].item
    next_page = (
        Position(key, ceiling, last["event_at"], last["id"])
        if len(rows) > limit
        else None
    )
    return result, next_page


class StaleRead(Exception):
    """The host or a concurrent writer changed a grant while reading a page."""
