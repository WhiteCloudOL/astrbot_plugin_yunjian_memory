"""Host-bound tools with a shared per-event call, time and output allowance."""

import asyncio
import time
from datetime import datetime
from typing import Any

from .access import digest
from .chat import TURN, Turn
from .intake import EDIT, own_text, resolve, stamp
from .origin import WebOrigin
from .prompts import context_header
from .recall import count_tokens, truncate_tokens
from .records import checked
from .service import Memory
from .write import clean
from .write.dates import calendar_zone
from .write.quality import explicit_body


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
    group_id: str = "",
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
        other_sessions: Restrict search to other authorized AstrBot sessions.
        group_id: Only include this group within the existing read grant.

    Returns:
        A bounded result or None when the action or its evidence is unavailable.
    """
    turn = event.get_extra(TURN)
    if (
        not isinstance(turn, Turn)
        or not memory.ready
        or (action == "search" and turn.participant is None)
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
                        group_id,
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
    group_id: str,
) -> str | None:
    config = memory.config
    if type(group_id) is int and 0 < group_id < 10**20:
        group_id = str(group_id)
    if (
        not isinstance(argument, str)
        or type(current_speaker) is not bool
        or type(exclude_seen) is not bool
        or type(other_sessions) is not bool
        or not isinstance(group_id, str)
        or len(group_id) > 256
        or group_id != group_id.strip()
        or group_id in {"*", "%", "?"}
        or not group_id.isprintable()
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
        group_id,
        start,
        end,
        excluded,
        sorted(turn.role_seen) if exclude_seen else (),
    )
    if marker in turn.queries:
        return None
    turn.queries.add(marker)
    who = await resolve(memory, event)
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
    if action == "search" and (value or current_speaker or other_sessions or group_id):
        if turn.participant:
            if (
                other_sessions
                or (group_id and group_id != who.group_id)
                or (current_speaker and turn.participant != who.user_id)
            ):
                return None
            group_id = who.group_id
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
            recent=() if turn.participant else memory.recent.get(who.thread, ()),
            budget=remaining,
            tool=True,
            deadline=deadline,
            speaker=current_speaker,
            other_sessions=other_sessions,
            group_id=group_id,
            participant=turn.participant or "",
            question=literal,
            excluded_role=frozenset(turn.role_seen) if exclude_seen else frozenset(),
            start=since,
            end=before,
            excluded=excluded,
        )
        lines = [context_header(config, "search").rstrip()]
        references = config["tool_update"]
        for row in matched.get("selected", [])[:3]:
            prefix = f"[{row['id']}] " if references else ""
            # The engine already budgeted whole, attribution-bound lines.
            # A second prefix cut can strip a negation or a corrected outcome.
            line = prefix + row["rendered"]
            if count_tokens("\n".join([*lines, line])) <= remaining:
                lines.append(line)
                seen.add(row["id"])
                if references:
                    exposed[row["id"]] = row["revision"]
        if role := matched.get("role_context"):
            if count_tokens("\n".join([*lines, role])) <= remaining:
                lines.append(role)
                turn.role_seen.update(digest(line) for line in role.split("\n- ")[1:])
        result = "\n".join(lines) if len(lines) > 1 else "暂无可靠记忆"
        if matched.get("miss_reason") == "group_unresolved":
            result = "无法唯一确定来源群，请核实群号后用 group_id 查询"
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
        action == "update"
        and str(reference).isdigit()
        and len(str(reference)) <= 16
        and not who.group_id
    ):
        mid = int(reference)
        if mid not in turn.exposed or not await memory.ledger.verify(memories=(mid,)):
            return None
        revision = turn.exposed[mid]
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
            turn.remembered = True
            result = "已修订"

    if (
        not result
        or (action == "search" and not access.valid)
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
