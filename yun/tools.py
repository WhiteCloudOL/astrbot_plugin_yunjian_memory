"""Host-bound tools with a shared per-event call, time and output allowance."""

import asyncio
import re
import sqlite3
import time
from datetime import datetime
from typing import Any

from .access import Access, digest
from .chat import TURN, Turn
from .intake import EDIT, own_text, resolve, stamp
from .origin import WebOrigin
from .prompts import context_header
from .recall import count_tokens, truncate_tokens
from .records import checked
from .service import Memory
from .write import clean, lifecycle
from .write.dates import calendar_zone, local_time
from .write.quality import explicit_body


def _evidence(
    conn: sqlite3.Connection, access: Access, mid: int, revision: int, config: dict
) -> str:
    record = checked(conn, access, mid)
    now = time.time()
    if (
        record["revision"] != revision
        or not access.allows_raw(record)
        or lifecycle(record, now, config)
        in {"superseded", "expired", "archived", "deleted"}
    ):
        return ""
    clause, args = access.raw_sql("e")
    rows = conn.execute(
        "SELECT e.* FROM memory_evidence link JOIN evidence e ON link.evidence_id=e.id "
        f"WHERE link.memory_id=? AND {clause} AND e.at>=? "
        "AND NOT EXISTS (SELECT 1 FROM memory_evidence other JOIN memories m ON m.id=other.memory_id "
        "WHERE other.evidence_id=e.id AND (m.state IN ('deleted','expired','superseded') OR m.valid_to<=?)) "
        "ORDER BY e.at DESC LIMIT 2",
        [mid, *args, now - config["evidence_days"] * 86400, now],
    )
    labels = {
        "assistant": "我当时的回复",
        "image": "图片描述",
        "manual": "手动记录",
        "user": "对方当时说",
    }
    return "\n".join(
        f"【{labels[r['role']]}】【{local_time(r['at'], r['timezone']).isoformat(timespec='seconds')}】"
        + clean(r["text"])[:220]
        for r in reversed(list(rows))
        if r["role"] in labels and access.allows_raw(r)
    )


async def tool(
    memory: Memory,
    event: Any,
    action: str,
    argument: str = "",
    reference: str = "",
    current_speaker: bool = False,
    start: str = "",
    end: str = "",
    exclude_seen: bool = False,
    other_sessions: bool = False,
) -> str | None:
    """Serialize tools across all steps of one run and charge elapsed time on failure.

    Args:
        memory: Live plugin generation.
        event: Authenticated incoming event.
        action: Operation bound at registration.
        argument: Query or literal text to store.
        reference: Record already exposed by this turn's own search.
        current_speaker: Narrow authorized matches to the actual speaker.
        start: Inclusive event time as an ISO date or timestamp.
        end: Exclusive event time as an ISO date or timestamp.
        exclude_seen: Exclude previous results and injected records from this event.
        other_sessions: Restrict search to other windows for the same speaker and persona.

    Returns:
        A bounded result or None when the action or its evidence is unavailable.
    """
    turn = event.get_extra(TURN)
    if (
        not isinstance(turn, Turn)
        or not memory.ready
        or not memory.config.get("tool_" + action)
    ):
        return None
    total = memory.config["tool_ms"] / 1000
    if turn.elapsed >= total:
        return None
    try:
        async with asyncio.timeout(total - turn.elapsed), turn.lock:
            config = memory.config
            remaining = min(
                config["max_tokens"] - turn.used - turn.tool_tokens,
                config["tool_tokens"] - turn.tool_tokens,
            )
            if (
                turn.epoch != memory.epoch
                or turn.calls >= config["tool_calls"]
                or remaining < 24
                or turn.elapsed >= total
                or not memory.ready
            ):
                return None
            turn.calls += 1
            began = time.perf_counter()
            deadline = began + total - turn.elapsed
            try:
                async with asyncio.timeout(total - turn.elapsed):
                    return await _invoke(
                        memory,
                        event,
                        turn,
                        deadline,
                        remaining,
                        action,
                        argument,
                        reference,
                        current_speaker,
                        start,
                        end,
                        exclude_seen,
                        other_sessions,
                    )
            finally:
                turn.elapsed += time.perf_counter() - began
    except TimeoutError:
        memory.activity.mark("tool_timeout")
        return None
    except (ValueError, OverflowError):
        return None


async def _invoke(
    memory: Memory,
    event: Any,
    turn: Turn,
    deadline: float,
    remaining: int,
    action: str,
    argument: str,
    reference: str,
    current_speaker: bool,
    start: str,
    end: str,
    exclude_seen: bool,
    other_sessions: bool,
) -> str | None:
    config = memory.config
    if (
        not isinstance(argument, str)
        or type(current_speaker) is not bool
        or type(exclude_seen) is not bool
        or type(other_sessions) is not bool
        or not all(isinstance(t, str) and len(t) <= 40 for t in (start, end))
    ):
        return None
    value = clean(argument)
    if argument.strip() and not value:
        return None
    excluded = tuple(sorted(turn.seen)) if exclude_seen else ()
    marker = digest(
        action,
        "".join(value.casefold().split()),
        str(reference),
        current_speaker,
        other_sessions,
        start,
        end,
        excluded,
    )
    if marker in turn.queries:
        return None
    turn.queries.add(marker)
    who = await resolve(memory.context, event)
    if who.thread != turn.thread or turn.epoch != memory.epoch:
        return None
    access = await memory.access(who)
    if not access.valid or turn.epoch != memory.epoch:
        return None
    literal = own_text(
        event, memory.context.get_config(who.source_session_id).get("wake_prefix", ())
    )
    result = ""
    exposed: dict[int, int] = {}
    seen: set[int] = set()
    if action == "search" and (value or current_speaker or other_sessions):
        dates = [datetime.fromisoformat(v) if v else None for v in (start, end)]
        since, before = (
            v.replace(tzinfo=v.tzinfo or calendar_zone(access.zone)).timestamp()
            if v
            else None
            for v in dates
        )
        if since is not None and before is not None and since >= before:
            return None
        matched = await memory.recall(
            access,
            value[:400],
            explicit=True,
            provider=turn.provider,
            recent=memory.recent.get(who.thread, ()) if value else (),
            budget=remaining,
            tool=True,
            deadline=deadline,
            speaker=current_speaker,
            other_sessions=other_sessions,
            start=since,
            end=before,
            excluded=excluded,
        )
        lines = [context_header(config, "search").rstrip()]
        references = config["tool_update"] or config["tool_evidence"]
        for row in matched.get("selected", [])[:3]:
            prefix = f"[{row['id']}] " if references else ""
            fragment = truncate_tokens(row["rendered"], 150)
            if fragment != row["rendered"]:
                fragment += "…"
            line = prefix + fragment
            if count_tokens("\n".join([*lines, line])) <= remaining:
                lines.append(line)
                seen.add(row["id"])
                if references:
                    exposed[row["id"]] = row["revision"]
        result = "\n".join(lines) if len(lines) > 1 else "暂无可靠记忆"
    elif (
        action == "remember"
        and value
        and explicit_body(literal) == value
        and not who.group_id
    ):
        if not turn.remembered:
            web = WebOrigin.read(event)
            label = stamp(event)
            await memory.note(
                access,
                value,
                key=label.key,
                at=label.at,
                link=await web.bind(memory.context) if web else None,
            )
            turn.remembered = True
        result = "已记住"
    elif (
        action in ("update", "evidence")
        and str(reference).isdigit()
        and len(str(reference)) <= 16
        and not who.group_id
    ):
        mid = int(reference)
        if mid not in turn.exposed or not await memory.ledger.verify(memories=(mid,)):
            return None
        revision = turn.exposed[mid]
        if action == "update":
            match = EDIT.fullmatch(literal)
            old = await memory.db.read(lambda c: checked(c, access, mid))
            if match and match[1] == old["text"] and value == match[2]:
                web = WebOrigin.read(event)
                label = stamp(event)
                await memory.note(
                    access,
                    value,
                    previous_id=mid,
                    previous_revision=revision,
                    key=label.key,
                    at=label.at,
                    link=await web.bind(memory.context) if web else None,
                )
                result = "已修订"
        elif re.search(r"原文|原话|证据|逐字|quote|verbatim|evidence", literal, re.I):
            version = memory.db.version
            snippet = await memory.db.read(
                lambda c: _evidence(c, access, mid, revision, config)
            )
            if snippet and version == memory.db.version:
                heading = context_header(config, "evidence")
                if remaining <= count_tokens(heading) + 12:
                    return None
                result = heading + snippet.replace("<", "＜").replace(">", "＞")
    if (
        not result
        or (action in ("search", "evidence") and not access.valid)
        or time.perf_counter() >= deadline
    ):
        return None
    bounded = truncate_tokens(result, remaining)
    tokens = count_tokens(bounded)
    turn.tool_tokens += tokens
    turn.seen.update(seen)
    turn.exposed.update(exposed)
    memory.provider.defer("tool", who.persona_id, injected=tokens)
    return bounded
