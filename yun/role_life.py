"""Independent, revisioned role-owned facts submitted by registered plugins."""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import sqlite3
import time
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Annotated, Any, Literal
from urllib.parse import unquote

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .access import Access, digest
from .personas import catalog, reserved_default
from .prompts import MEMORY_REFERENCE
from .recall.query import _CALENDAR, analyze, date_followup
from .recall.text import count_tokens, terms
from .records import require_room
from .write.dates import calendar_zone
from .write.quality import clean, collectible

Key = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
Revision = Annotated[int, Field(ge=1, le=2**53 - 1)]
Stamp = Annotated[int, Field(ge=0, lt=253402300800)]
Identifier = Annotated[str, Field(min_length=1, max_length=256)]

_ROUTINE = re.compile(
    r"习惯|作息|经常|常常|通常|平时|时常|每(?:天|次|周|晚|早)"
    r"|(?<![非正异日])常(?=去|做|吃|喝|泡|用|看|听|在|玩|画|写|练)"
)
_FORTNIGHT = re.compile(r"(?:最近|近|这|过去)(?:两|二|2)周")
_GENERAL_QUESTION = re.compile(
    r"(?:教程|攻略|教学|科普|原理|多少钱|什么价|区别|优缺点|注意事项)"
    r"|(?:可以|能不能|可不可以|能否).{1,16}(?:吗|呢|[?？])"
    r"|为什么|为何|怎么(?:做|用|选|制作|处理)|如何.{2,20}[?？]?$"
)


class Role(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    persona_name: Identifier
    persona_key: Annotated[
        str,
        Field(pattern=r"^(?:stable:[0-9a-f]{64}|row:[0-9a-f]{64}|reserved:default)$"),
    ]
    source_world: Identifier
    scope: Literal["persona", "bot"]
    platform_id: Identifier | None = None
    adapter_id: Identifier | None = None
    bot_id: Identifier | None = None


class Fact(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    source_id: Key
    revision: Revision
    kind: Literal["event", "work", "diary"]
    visibility: Literal["character", "public"]
    occurred_at: Stamp
    start_at: Stamp | None = None
    end_at: Stamp | None = None
    timezone: Annotated[str, Field(min_length=1, max_length=80)]
    title: Annotated[str, Field(min_length=1, max_length=120)]
    summary: Annotated[str, Field(min_length=1, max_length=2000)]
    location: Annotated[str, Field(max_length=120)] = ""


def payload_digest(*parts: object) -> str:
    """Use the partner contract's canonical encoding."""
    return hashlib.sha256(
        json.dumps(
            parts,
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
            allow_nan=False,
        ).encode()
    ).hexdigest()


def parse_role(value: Mapping[str, Any]) -> Role:
    """Validate identifiers without interpreting them as a chat identity."""
    try:
        role = Role.model_validate(value)
    except ValidationError:
        raise ValueError("无效的角色来源") from None
    if clean(role.source_world) != role.source_world:
        raise ValueError("无效的角色来源")
    fields = role.model_dump()
    if any(
        isinstance(v, str) and (v != v.strip() or not v.isprintable())
        for v in fields.values()
    ):
        raise ValueError("无效的角色来源")
    accounts = (role.platform_id, role.adapter_id, role.bot_id)
    if (role.scope == "bot" and not all(accounts)) or (
        role.scope == "persona" and any(v is not None for v in accounts)
    ):
        raise ValueError("角色范围与账号字段不匹配")
    return role


def parse_fact(value: Mapping[str, Any]) -> Fact:
    """Validate a completed fact with explicit time and permitted visibility."""
    try:
        fact = Fact.model_validate(value)
    except ValidationError:
        raise ValueError("无效的角色生活事实") from None
    now = time.time()
    if (
        not calendar_zone(fact.timezone)
        or fact.occurred_at > now
        or fact.start_at is not None
        and fact.start_at > fact.occurred_at
        or fact.end_at is not None
        and (fact.end_at > now or fact.end_at < fact.occurred_at)
        or fact.kind == "event"
        and fact.end_at is None
    ):
        raise ValueError("只接受已经完成且时间可核验的事实")
    for text in (fact.title, fact.summary, fact.location):
        if text and (
            clean(text) != text
            or not collectible(text, "assistant")
            or re.search(
                r"(?i)(?:<\/?(?:system|assistant|user|developer)>|\[CQ:|https?://|\b(?:password|api[_ -]?key|access[_ -]?token)\b|(?:QQ号|手机号|身份证号|密码|令牌)[:：])",
                text,
            )
        ):
            raise ValueError("角色事实含有不允许保存的内容")
    if not fact.title.strip() or not fact.summary.strip():
        raise ValueError("角色事实缺少正文")
    return fact


def host_key(context: Any, name: str, records: list[Any] | None = None) -> str:
    """Independently derive the host identity used by Yunqi."""
    records = (
        list(getattr(getattr(context, "persona_manager", None), "personas", ()))
        if records is None
        else records
    )
    keys: list[tuple[str, str]] = []
    counts = Counter(str(getattr(r, "id", None)) for r in records)
    for row in records:
        label = str(getattr(row, "persona_id", ""))
        stable = getattr(row, "stable_id", None)
        number = getattr(row, "id", None)
        created = getattr(row, "created_at", None)
        if stable:
            key = "stable:" + payload_digest(str(stable))
        elif (
            number is not None
            and isinstance(created, datetime)
            and counts[str(number)] == 1
        ):
            key = "row:" + payload_digest(str(number), created.isoformat())
        elif reserved_default(context, label):
            key = "reserved:default"
        else:
            continue
        keys.append((label, key))
    matching = [key for label, key in keys if label == name]
    if (
        len(matching) != 1
        or sum(str(getattr(r, "persona_id", "")) == name for r in records) != 1
        or sum(key == matching[0] for _, key in keys) != 1
    ):
        raise ValueError("无法确认唯一宿主人格")
    return matching[0]


def account_live(context: Any, role: Role) -> bool:
    """Check the adapter's established local login; never make an online probe."""
    if role.scope == "persona":
        return True
    getter = getattr(context, "get_platform_inst", None)
    if not getter:
        return False
    adapter = getter(role.adapter_id)
    if adapter is None:
        return False
    meta = adapter.meta()
    status = getattr(adapter, "status", None)
    if (
        meta.id != role.adapter_id
        or meta.name != role.platform_id
        or (status is not None and getattr(status, "value", status) != "running")
    ):
        return False
    if meta.name == "webchat":
        return False
    if meta.name == "aiocqhttp":
        clients = getattr(getattr(adapter, "bot", None), "_wsr_api_clients", None)
        ids = [str(key) for key in clients] if isinstance(clients, Mapping) else []
    elif meta.name == "satori":
        logins = getattr(adapter, "logins", []) or []
        ids = [str((login.get("user") or {}).get("id") or "") for login in logins]
    else:
        field = {
            "weixin_oc": "account_id",
            "line": "destination",
            "qq_official": "appid",
            "qq_official_webhook": "appid",
        }.get(meta.name)
        ids = [
            str(getattr(adapter, k, "") or "")
            for k in ((field,) if field else ("bot_self_id", "self_id", "bot_open_id"))
        ]
    ids = list(
        {
            v
            for v in ids
            if v
            and v.casefold()
            not in {"unknown", "unknown_selfid", "none", "qq_official", "0"}
        }
    )
    return len(ids) == 1 and role.bot_id == ids[0]


@dataclass(frozen=True)
class Owner:
    slot: str
    marker: str


def verify_role(memory: Any, role: Role) -> Owner:
    """Resolve the current stable storage partition, including a concurrent rename."""
    if (
        not memory.ready
        or memory._bindings_dirty
        or host_key(memory.context, role.persona_name) != role.persona_key
        or memory.directory.host != catalog(memory.context)
        or not account_live(memory.context, role)
    ):
        raise ValueError("角色或账号归属已变化")
    slot = memory.directory.active.get(role.persona_name)
    marker = memory.directory.host.get(role.persona_name)
    if not slot or not marker:
        raise ValueError("角色尚未绑定")
    return Owner(slot, marker)


def install(conn: sqlite3.Connection) -> None:
    """Install schema 10 without rewriting any user memory."""
    conn.execute("""CREATE TABLE IF NOT EXISTS role_life(
        receipt TEXT PRIMARY KEY, caller TEXT NOT NULL, persona_id TEXT NOT NULL,
        host_key TEXT NOT NULL, persona_key TEXT NOT NULL, persona_name TEXT NOT NULL, source_world TEXT NOT NULL,
        source_id TEXT NOT NULL, revision INTEGER NOT NULL, digest TEXT NOT NULL,
        scope TEXT NOT NULL, platform_id TEXT, adapter_id TEXT, bot_id TEXT,
        kind TEXT NOT NULL, visibility TEXT NOT NULL, restricted INTEGER NOT NULL DEFAULT 0,
        occurred_at INTEGER NOT NULL, start_at INTEGER, end_at INTEGER, timezone TEXT NOT NULL,
        title TEXT NOT NULL, summary TEXT NOT NULL, location TEXT NOT NULL,
        state TEXT NOT NULL CHECK(state IN ('active','archived','revoked','deleted')),
        updated_at REAL NOT NULL,
        UNIQUE(caller,persona_id,source_world,source_id)
    )""")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS role_life_recall ON role_life(persona_id,host_key,state,occurred_at DESC)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS role_life_source ON role_life(caller,persona_key,source_world,source_id)"
    )
    conn.execute("""CREATE TABLE IF NOT EXISTS role_life_terms(
        term TEXT NOT NULL, receipt TEXT NOT NULL REFERENCES role_life(receipt) ON DELETE CASCADE,
        PRIMARY KEY(term,receipt)) WITHOUT ROWID""")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS role_life_term_receipt ON role_life_terms(receipt)"
    )
    conn.execute("""CREATE TRIGGER IF NOT EXISTS role_life_unindex AFTER UPDATE OF state ON role_life
        WHEN new.state<>'active' BEGIN DELETE FROM role_life_terms WHERE receipt=new.receipt; END""")


def index(conn: sqlite3.Connection, receipt: str) -> None:
    """Replace derived terms inside the fact's revision transaction."""
    conn.execute("DELETE FROM role_life_terms WHERE receipt=?", (receipt,))
    row = conn.execute(
        "SELECT title,summary,location FROM role_life WHERE receipt=? AND state='active'",
        (receipt,),
    ).fetchone()
    if row:
        conn.executemany(
            "INSERT INTO role_life_terms VALUES (?,?)",
            ((term, receipt) for term in terms(" ".join(row))),
        )


def _reply(row: sqlite3.Row, disposition: str) -> dict:
    return {
        "status": "ok",
        "disposition": disposition,
        "receipt": row["receipt"],
        "revision": row["revision"],
    }


def _stale() -> dict:
    return {"status": "stale", "reason": "stale_revision"}


def _conflict() -> dict:
    return {"status": "conflict", "reason": "revision_conflict"}


def write(
    conn: sqlite3.Connection,
    memory: Any,
    caller: str,
    role: Role,
    fact: Fact,
    owner: Owner,
) -> dict:
    """Commit exactly one revision or return the existing receipt."""
    if (
        verify_role(memory, role) != owner
        or not conn.execute(
            "SELECT 1 FROM persona_bindings WHERE slot=? AND host_key=?",
            (owner.slot, owner.marker),
        ).fetchone()
    ):
        return {"status": "unavailable", "reason": "role_changed"}
    row = conn.execute(
        "SELECT * FROM role_life WHERE caller=? AND persona_id=? AND source_world=? AND source_id=?",
        (caller, owner.slot, role.source_world, fact.source_id),
    ).fetchone()
    historical = conn.execute(
        "SELECT persona_id FROM role_life WHERE caller=? AND persona_key=? AND source_world=? AND source_id=?",
        (caller, role.persona_key, role.source_world, fact.source_id),
    ).fetchall()
    if any(r[0] != owner.slot for r in historical):
        return {"status": "unavailable", "reason": "role_changed"}
    payload = fact.model_dump()
    signature = payload_digest(
        role.persona_key,
        role.scope,
        role.platform_id,
        role.adapter_id,
        role.bot_id,
        payload,
    )
    if row:
        if (
            row["host_key"] != owner.marker
            or row["persona_key"] != role.persona_key
            or any(
                row[k] != getattr(role, k)
                for k in ("scope", "platform_id", "adapter_id", "bot_id")
            )
        ):
            return _conflict()
        if fact.revision < row["revision"]:
            return _stale()
        if row["state"] in ("deleted", "revoked"):
            return {"status": "unavailable", "reason": "withdrawn"}
        if fact.revision == row["revision"]:
            return (
                _reply(row, "duplicate") if row["digest"] == signature else _conflict()
            )
    require_room(conn, memory.config)
    data = {
        **payload,
        "digest": signature,
        "updated_at": time.time(),
        "persona_name": role.persona_name,
    }
    if row:
        if row["restricted"]:
            data["visibility"] = "character"
        conn.execute(
            f"UPDATE role_life SET {','.join(k + '=?' for k in data)} WHERE receipt=?",
            (*data.values(), row["receipt"]),
        )
        index(conn, row["receipt"])
        return {
            "status": "ok",
            "disposition": "updated",
            "receipt": row["receipt"],
            "revision": fact.revision,
        }
    data.update(
        receipt=secrets.token_urlsafe(24),
        caller=caller,
        persona_id=owner.slot,
        host_key=owner.marker,
        persona_key=role.persona_key,
        source_world=role.source_world,
        scope=role.scope,
        platform_id=role.platform_id,
        adapter_id=role.adapter_id,
        bot_id=role.bot_id,
        state="active",
    )
    conn.execute(
        f"INSERT INTO role_life ({','.join(data)}) VALUES ({','.join('?' for _ in data)})",
        tuple(data.values()),
    )
    index(conn, data["receipt"])
    return {
        "status": "ok",
        "disposition": "created",
        "receipt": data["receipt"],
        "revision": fact.revision,
    }


def revoke(
    conn: sqlite3.Connection, caller: str, role: Role, source_id: str, revision: int
) -> dict:
    """Withdraw an existing source, even when its former host identity is gone."""
    rows = conn.execute(
        "SELECT * FROM role_life WHERE caller=? AND persona_key=? AND source_world=? AND source_id=? AND scope=? AND platform_id IS ? AND adapter_id IS ? AND bot_id IS ?",
        (
            caller,
            role.persona_key,
            role.source_world,
            source_id,
            role.scope,
            role.platform_id,
            role.adapter_id,
            role.bot_id,
        ),
    ).fetchall()
    if len(rows) != 1:
        return {"status": "unavailable", "reason": "unknown_source"}
    row = rows[0]
    if revision < row["revision"]:
        return _stale()
    if revision == row["revision"]:
        return (
            _reply(row, "revoked")
            if row["state"] in ("revoked", "deleted")
            else _conflict()
        )
    state = "deleted" if row["state"] == "deleted" else "revoked"
    conn.execute(
        "UPDATE role_life SET state=?,revision=?,digest='',title='',summary='',location='',occurred_at=0,start_at=NULL,end_at=NULL,timezone='',updated_at=? WHERE receipt=?",
        (state, revision, time.time(), row["receipt"]),
    )
    return {
        "status": "ok",
        "disposition": "revoked",
        "receipt": row["receipt"],
        "revision": revision,
    }


def permitted_in_chat(memory: Any, access: Access) -> bool:
    """Require a live verified persona and the ordinary recipient grant."""
    if (
        not access.current_source_allowed()
        or not memory.config["plugin_api_enabled"]
        or access.identity.source_session_id in memory.config["isolated_sessions"]
    ):
        return False
    try:
        return (
            memory.directory.host == catalog(memory.context)
            and access.identity.persona_id in memory.directory.active.values()
        )
    except ValueError:
        return False


def context(
    conn: sqlite3.Connection,
    memory: Any,
    access: Access,
    query: str,
    budget: int,
    start: float | None = None,
    end: float | None = None,
    *,
    recent: Sequence[str] = (),
    excluded: frozenset[str] = frozenset(),
) -> str:
    """Retrieve role facts in their own context section using bounded local matching."""
    if budget < 24 or not permitted_in_chat(memory, access):
        return ""
    who = access.identity
    binding = conn.execute(
        "SELECT host_key,name FROM persona_bindings WHERE slot=?", (who.persona_id,)
    ).fetchone()
    if not binding or not binding[0]:
        return ""
    now = time.time()
    # A date-only follow-up inherits the question, never a time window in
    # the host's zone. Resolve the new period in each activity's local zone.
    if recent and (follow := date_followup(query, recent)):
        prior, period = follow
        query = (
            _CALENDAR.sub(period, prior, count=1)
            if _CALENDAR.search(prior)
            else period + prior
        )
    # A host persona can be renamed while its storage slot remains stable.
    # Strip only the active name and preserve an explicit third-party subject.
    name = binding[1]
    if name and query.startswith(name):
        tail = query[len(name) :]
        body = tail.lstrip(" ，,、：:")
        if re.match(r"的|今天|昨天|前天|最近|上次|刚才|在忙|忙什么|都做", body):
            query = "你" + body
        elif body != tail:
            query = body
    # A question about yesterday's setback and today's result spans both days.
    timeline = re.sub(
        r"昨天(?!\s*[至到~—])(?=.{1,48}(?:今天|后来|现在))",
        "昨天至今天",
        query,
        count=1,
    )
    timeline = re.sub(
        r"\b(today|yesterday)\b",
        lambda m: "今天" if m[0].lower() == "today" else "昨天",
        timeline,
        flags=re.I,
    )

    def local_plan(zone: str):
        return analyze(
            timeline,
            recent=(),
            now=now,
            limit=budget,
            explicit=True,
            start=None,
            end=None,
            zone=zone,
        )

    plan = local_plan(access.zone)
    # A prior suggestion can supply the topic of a question addressed to the
    # role. Neither a new suggestion nor a user's own project is a role fact.
    suggested = re.search(
        r"我(?:之前|上次|上回|当时|昨天|前天)?(?:建议|提议|推荐|提过的|提的)", query
    )
    addressed = bool(re.search(r"你|您|\b(?:you|your)\b", query, re.I))
    if (
        plan.speaker
        or plan.own_reply
        or plan.third_party
        or plan.named_subject
        or (not addressed and _GENERAL_QUESTION.search(query))
        or (
            plan.first_person
            and not (
                suggested
                and re.search(r"你|您", query)
                and re.search(
                    r"(?:试|做|用|看|采纳|尝试|完成|解决)(?:过|了|没|得|完|成)|怎么样|如何|进展",
                    query,
                )
            )
        )
        or re.search(
            r"(?:群主|群管理员|群友|他|她|对方)(?:的|在|今天|昨天|最近|做|写|画|去|自己)"
            r"|群(?:聊)?(?:里|内|中|号).{0,32}(?:有人|谁|大家|提过|说过|聊过|讨论|讲过|发过)"
            r"|(?:知道|告诉我|请问|教我|介绍一下)(?:怎么|如何)|(?:帮忙|帮我找).{0,12}(?:教程|攻略)"
            r"|(?:帮我|替我|给我)(?:写|画|做|生成|翻译|修改|整理|设计|分析|算|查)"
            r"|(?:下次|以后|不如你|^建议你)(?:你|再|可以|不妨|也|去){0,3}(?:试试|试一下|尝试|考虑)"
            r"|\b(?:his|her|their)\b",
            query,
            re.I,
        )
    ):
        return ""
    # The event interval, exact role and allowlist are applied before ranking.
    peers = memory.config["trusted_plugins"]
    sql = "persona_id=? AND host_key=? AND state='active' AND (scope='persona' OR (platform_id=? AND adapter_id=? AND bot_id=?))"
    # Arrival.bot_id includes the host configuration profile after an escaped
    # account ID. The wire bot scope describes the actual adapter login.
    raw_bot = unquote(who.bot_id.rsplit("@", 1)[0]) if "@" in who.bot_id else who.bot_id
    args = [
        who.persona_id,
        binding[0],
        who.platform_id,
        who.adapter_id,
        raw_bot,
    ]
    if peers:
        sql += f" AND caller IN ({','.join('?' for _ in peers)})"
        args.extend(peers)
    if who.group_id:
        sql += " AND visibility='public'"
    sql += " AND occurred_at<=? AND (end_at IS NULL OR end_at<=?)"
    args.extend((now, now))
    if start is not None:
        sql += " AND occurred_at>=?"
        args.append(start)
    if end is not None:
        sql += " AND occurred_at<?"
        args.append(end)
    # Only open check-ins can browse the timeline without a topic match.
    # A time word in a specific request is not an invitation to list activities.
    compact = re.sub(r"[\s，,。.!！?？]+", "", query)
    routine = bool(_ROUTINE.search(query))
    if "日记" in compact:
        sql += " AND kind='diary'"
    elif "作品" in compact:
        sql += " AND kind='work'"
    elif routine:
        sql += " AND kind='event'"
    else:
        # A diary timestamp dates the retrospective, not the events inside it.
        sql += " AND kind!='diary'"
    topics = _ROUTINE.sub(" ", _FORTNIGHT.sub(" ", query))
    features = {
        term for term in plan.specific.intersection(terms(topics)) if len(term) > 1
    } - {
        "试试",
        "尝试",
        "建议",
        "推荐",
        "采纳",
        "提议",
        "进展",
        "总算",
        "那只",
        "这只",
        "作品",
        "日记",
        "记里",
        "your",
        "have",
        "today",
        "yesterday",
    }
    browse = bool(
        re.fullmatch(
            r"(?:请问|说说|聊聊|我想知道|告诉我|看看|想看看|能说说)?"
            r"(?:今天|昨天|前天|最近|刚才|这几天|这两天|上次)?(?:你|您)(?:自己)?"
            r"(?:今天|昨天|前天|最近|刚才|这几天|这两天|上次|的|都|又|过得|在){0,4}"
            r"(?:(?:做|干|忙|忙些|完成|去)(?:了|过|些|了些)?(?:什么|啥|哪儿|哪里|哪些事)"
            r"|怎么样|如何|好吗|好不好|忙吗|近况|有什么新鲜事|有什么趣事|(?:是)?怎么过的"
            r"|(?:做了|有|有什么|有哪些|做了哪些|写的|写了|画的|做的)?(?:日记|作品|活动)(?:里有什么|怎么样|有哪些)?)"
            r"(?:了|吗|呢|呀|啊|嘛|吧|来着){0,3}",
            _CALENDAR.sub("今天", compact, count=1),
        )
        or re.fullmatch(
            r"(?:what (?:did you do|have you been up to)|how (?:are you|have you been))"
            r"(?: today| yesterday| lately| recently)?[.? !]*",
            query.strip(),
            re.I,
        )
    )
    if not browse and not features:
        return ""
    # Apply role-local calendar days before ranking. Explicit Unix bounds
    # above still apply, even when the host and role have different dates.
    local_window = routine or bool(_FORTNIGHT.search(query))
    if plan.start is not None or local_window:
        zones = conn.execute(
            "SELECT DISTINCT timezone FROM role_life WHERE " + sql, args
        ).fetchall()
        if not zones:
            return ""
        intervals = []
        for (name,) in zones:
            local = (
                plan if plan.start is None or name == access.zone else local_plan(name)
            )
            since = local.start or 0
            if local_window:
                today = datetime.fromtimestamp(now, calendar_zone(name)).replace(
                    hour=0, minute=0, second=0, microsecond=0
                )
                since = max(since, (today - timedelta(days=13)).timestamp())
            intervals.append("(timezone=? AND occurred_at>=? AND occurred_at<?)")
            args.extend((name, since, local.end if local.end is not None else now + 1))
        sql += " AND (" + " OR ".join(intervals) + ")"
    if browse:
        sql = f"SELECT r.* FROM role_life r WHERE {sql} ORDER BY occurred_at DESC,receipt LIMIT 128"
    else:
        # One common bigram such as "杯子" is insufficient for a detailed
        # project question. Each matching term occurs only once per receipt.
        minimum = min(len(features), 2) if suggested or len(features) > 2 else 1
        slots = ",".join("?" for _ in features)
        sql = f"""SELECT r.* FROM role_life r JOIN role_life_terms t USING(receipt)
            WHERE {sql} AND t.term IN ({slots})
            GROUP BY r.receipt HAVING count(*)>=?
            """
        args.extend((*sorted(features), minimum))
        # A bare topic can refer to the role. Do not silently discard a
        # different subject just because the trailing project terms match.
        if not addressed:
            leading = next(term for term in plan.words if term in features)
            sql += " AND max(t.term=?)"
            args.append(leading)
        sql += " ORDER BY count(*) DESC,r.occurred_at DESC,r.receipt LIMIT 128"
    header = (
        "【角色自身生活事实（subject=assistant，owner_kind=role，source_kind=partner_role_life）】\n"
        f"{MEMORY_REFERENCE}\n"
        "用自己的口吻说已知细节，区分准备、受阻和完成。别补写外观、去向或后续，"
        "勿据此推断谁提过建议、是否采纳、习惯或心情。"
    )
    lines = []
    days = set()
    for row in conn.execute(sql, args):
        if row["scope"] == "bot" and not account_live(
            memory.context,
            Role(
                persona_name=row["persona_name"],
                persona_key=row["persona_key"],
                source_world=row["source_world"],
                scope="bot",
                platform_id=row["platform_id"],
                adapter_id=row["adapter_id"],
                bot_id=row["bot_id"],
            ),
        ):
            continue
        when = datetime.fromtimestamp(
            row["occurred_at"], calendar_zone(row["timezone"])
        )
        if routine and when.date() in days:
            continue
        content = " ".join((row["title"], row["summary"], row["location"]))
        line = f"- {when.isoformat(timespec='minutes')} {row['kind']}：{content}"
        if excluded and digest(line[2:]) in excluded:
            continue
        # Truncating a fact can keep the intention and lose a negated outcome.
        if count_tokens("\n".join([header, *lines, line])) > budget:
            continue
        lines.append(line)
        days.add(when.date())
        if len(lines) == 4:
            break
    return "\n".join([header, *lines]) if lines else ""


def listing(
    conn: sqlite3.Connection,
    *,
    persona_id: str = "",
    caller: str = "",
    kind: str = "",
    q: str = "",
    after: str = "",
    limit: int = 20,
) -> dict:
    where = ["state IN ('active','archived')"]
    args: list[Any] = []
    for field, value in (
        ("persona_id", persona_id),
        ("caller", caller),
        ("kind", kind),
    ):
        if value:
            where.append(field + "=?")
            args.append(value)
    if q:
        where.append("instr(lower(title||' '||summary||' '||location), lower(?))>0")
        args.append(q)
    if after:
        stamp, sep, receipt = after.partition(":")
        if (
            not sep
            or not stamp.isdigit()
            or len(stamp) > 12
            or not re.fullmatch(r"[A-Za-z0-9_-]{32}", receipt)
        ):
            raise ValueError("角色事实分页标识无效")
        where.append("(occurred_at,receipt)<(?,?)")
        args.extend((int(stamp), receipt))
    rows = [
        dict(r)
        for r in conn.execute(
            "SELECT receipt,persona_id,caller,source_world,source_id,revision,scope,platform_id,adapter_id,bot_id,kind,visibility,occurred_at,start_at,end_at,timezone,title,summary,location,state,updated_at,coalesce((SELECT name FROM persona_bindings WHERE slot=role_life.persona_id AND host_key=role_life.host_key),persona_name||'（未绑定）') AS persona_name FROM role_life WHERE "
            + " AND ".join(where)
            + " ORDER BY occurred_at DESC,receipt DESC LIMIT ?",
            (*args, limit + 1),
        )
    ]
    for row in rows:
        row.update(
            subject="assistant", owner_kind="role", source_kind="partner_role_life"
        )
    return {
        "items": rows[:limit],
        "next_cursor": f"{rows[limit - 1]['occurred_at']}:{rows[limit - 1]['receipt']}"
        if len(rows) > limit
        else None,
        "sources": [
            r[0]
            for r in conn.execute(
                "SELECT DISTINCT caller FROM role_life WHERE state IN ('active','archived') ORDER BY caller LIMIT 1000"
            )
        ],
    }


def administer(
    conn: sqlite3.Connection,
    receipt: str,
    revision: int,
    updated_at: float,
    action: str,
) -> dict:
    row = conn.execute(
        "SELECT * FROM role_life WHERE receipt=? AND state IN ('active','archived')",
        (receipt,),
    ).fetchone()
    if not row or row["revision"] != revision or row["updated_at"] != updated_at:
        raise ValueError("角色事实已变化，请刷新")
    now = time.time()
    if action == "delete":
        conn.execute(
            "UPDATE role_life SET state='deleted',digest='',title='',summary='',location='',occurred_at=0,start_at=NULL,end_at=NULL,timezone='',updated_at=? WHERE receipt=?",
            (now, receipt),
        )
    elif action == "archive":
        conn.execute(
            "UPDATE role_life SET state='archived',updated_at=? WHERE receipt=?",
            (now, receipt),
        )
    elif action == "restore":
        conn.execute(
            "UPDATE role_life SET state='active',updated_at=? WHERE receipt=?",
            (now, receipt),
        )
        index(conn, receipt)
    elif action == "restrict":
        conn.execute(
            "UPDATE role_life SET visibility='character',restricted=1,updated_at=? WHERE receipt=?",
            (now, receipt),
        )
    else:
        raise ValueError("无效的角色事实操作")
    return {"message": "角色事实已更新"}
