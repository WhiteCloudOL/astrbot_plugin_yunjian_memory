"""Chat commands with owner-bound, expiring confirmation challenges."""

import json
import secrets
import sqlite3
import time
from typing import Any

from .access import Access, Identity, digest
from .chat import message_key, resolve
from .records import erase
from .service import Memory
from .write import clean

_ALIASES = {
    "help": "帮助",
    "status": "状态",
    "remember": "记住",
    "recall": "回忆",
    "list": "我的记忆",
    "forget": "忘记",
    "clear": "清空",
    "pause": "暂停",
    "resume": "恢复",
    "confirm": "确认",
    "stats": "统计",
    "backup": "备份",
    "summarize": "总结",
    "reindex": "重建索引",
    "maintain": "维护",
    "diagnose": "诊断",
}
_JOBS = {
    "备份": "backup",
    "总结": "summarize",
    "重建索引": "reindex",
    "维护": "maintain",
}
_HELP = (
    "云笺记忆 · /云笺 或 /yj\n"
    "记住 <内容>　回忆 <关键词>　我的记忆\n"
    "忘记 <关键词>　清空　状态　暂停　恢复\n"
    "删除需二次确认。群聊不显示私人原文。\n"
    "管理员可用 统计、备份、总结、重建索引、维护、诊断。"
)


def _challenge(conn: sqlite3.Connection, who: Identity, action: str, text: str) -> str:
    now = time.time()
    targets: dict[str, Any] = {}
    if action == "忘记":
        q = clean(text)
        if not q or len(q) > 100:
            raise ValueError("请输入要忘记的关键词（1–100 字）")
        args = (who.owner, who.persona_id, q)
        targets["memories"] = [
            row[0]
            for row in conn.execute(
                "SELECT uid FROM memories WHERE owner_id=? AND persona_id=? AND instr(text,?)>0 LIMIT 501",
                args,
            )
        ]
        targets["evidence"] = [
            row[0]
            for row in conn.execute(
                "SELECT uid FROM evidence WHERE owner_id=? AND persona_id=? AND instr(text,?)>0 LIMIT 501",
                args,
            )
        ]
        n, e = len(targets["memories"]), len(targets["evidence"])
        if n > 500 or e > 500:
            return "匹配范围过大，请使用更精确的关键词。"
        if not n and not e:
            return "没有找到你的相关记录。"
        description = (
            f"将删除当前人格下匹配的 {n} 条记忆和 {e} 条原文，以及关联历史版本。"
        )
    elif action == "清空":
        description = "将清空你在当前机器人下所有人格、会话和群聊的个人记忆、原文、档案及身份绑定。"
    else:
        description = "重建全文和向量索引可能消耗模型额度。"
    token = f"{secrets.randbelow(1000000):06d}"
    conn.execute(
        "DELETE FROM decisions WHERE owner_id=? OR expires<=?", (who.owner, now)
    )
    conn.execute(
        "INSERT INTO decisions VALUES(?,?,?,?,?,?)",
        (
            digest(who.thread, token),
            who.owner,
            who.thread,
            action,
            json.dumps(targets),
            now + 120,
        ),
    )
    return description + f"\n请在 2 分钟内发送 /云笺 确认 {token}"


def _confirm(conn: sqlite3.Connection, who: Identity, token: str, admin: bool) -> str:
    hashed = digest(who.thread, token)
    entry = conn.execute(
        "SELECT * FROM decisions WHERE token=? AND owner_id=? AND thread=? AND expires>?",
        (hashed, who.owner, who.thread, time.time()),
    ).fetchone()
    if not entry:
        raise ValueError("确认码无效或已过期，请重新发起操作")
    conn.execute("DELETE FROM decisions WHERE token=?", (hashed,))
    action = entry["action"]
    if action == "重建索引":
        if not admin:
            raise ValueError("仅管理员可执行此操作")
        return action
    if action == "清空":
        ids = [
            r[0]
            for r in conn.execute(
                "SELECT id FROM memories WHERE owner_id=?", (who.owner,)
            )
        ]
        refs = [
            r[0]
            for r in conn.execute(
                "SELECT id FROM evidence WHERE owner_id=?", (who.owner,)
            )
        ]
        conn.execute("DELETE FROM profiles WHERE owner_id=?", (who.owner,))
        conn.execute("DELETE FROM activity_days WHERE owner_id=?", (who.owner,))
    elif action == "忘记":
        data = json.loads(entry["targets"])
        ids, refs = [], []
        for table, selected in (("memories", ids), ("evidence", refs)):
            keys = data[table]
            if keys:
                selected.extend(
                    r[0]
                    for r in conn.execute(
                        f"SELECT id FROM {table} WHERE owner_id=? AND persona_id=? AND "
                        f"uid IN ({','.join('?' for _ in keys)})",
                        [who.owner, who.persona_id, *keys],
                    )
                )
    else:
        raise ValueError("未知操作")
    erase(conn, ids, refs)
    return "已彻底删除匹配的个人记录。旧备份会按保留期轮换，恢复时会排除这些记录。"


def _mine(conn: sqlite3.Connection, access: Access) -> str:
    where, args = access.sql()
    rows = conn.execute(
        f"SELECT m.* FROM memories m WHERE {where} AND owner_id=? "
        "AND state IN ('active','fading') AND (valid_to IS NULL OR valid_to>?) "
        "ORDER BY pinned DESC,updated_at DESC LIMIT 8",
        [*args, access.identity.owner, time.time()],
    )
    items = [f"· {r['text'][:100]}" for r in rows if access.allows(r)]
    return "最近的记忆\n" + "\n".join(items) if items else "暂时没有可显示的个人记忆。"


async def command(memory: Memory, event: Any, line: str) -> str:
    """Dispatch a bilingual memory command using only verified event attributes."""
    name, _, text = line.strip().partition(" ")
    name = _ALIASES.get(name.lower(), name)
    text = text.strip()
    if not name or name == "帮助":
        return _HELP
    if not memory.ready:
        return "云笺暂未就绪，请稍后再试。"
    if name in (*_JOBS, "统计", "诊断"):
        if not event.is_admin():
            return "该操作仅限 AstrBot 管理员。"
        if name in ("统计", "诊断"):
            total, waiting = await memory.db.read(
                lambda c: (
                    c.execute("SELECT count(*) FROM memories").fetchone()[0],
                    c.execute(
                        "SELECT count(*) FROM jobs WHERE state IN ('pending','running')"
                    ).fetchone()[0],
                )
            )
            index = await memory.engine.index_status()
            if name == "诊断":
                await memory.enqueue("check")
            return (
                f"当前共 {total} 条记录，后台 {waiting} 项任务。"
                f"全文检索{' FTS5' if memory.db.fts else ' 使用本地倒排'}，"
                f"向量进度 {index['indexed']}/{index['total']}。"
                + (
                    "已安排完整性检查，结果可在云笺管理页查看。"
                    if name == "诊断"
                    else ""
                )
            )
        if name != "重建索引":
            await memory.enqueue(_JOBS[name])
            return f"已安排{name}，可在管理页查看进度。"
    who = await resolve(memory.context, event)
    if name in ("暂停", "恢复"):
        await memory.pause(who, name == "暂停")
        return (
            "已暂停本账号的记忆采集和召回。原有记录仍保留。"
            if name == "暂停"
            else "已恢复本账号的记忆功能，仍遵循管理员的范围设置。"
        )
    if name in ("忘记", "清空", "确认", "重建索引"):
        if who.group_id:
            return "请在私聊中操作，以免公开个人信息或确认码。"
        if name != "确认":
            return await memory.db.write(
                lambda c: _challenge(c, who, name, text), changed=False
            )
        admin = event.is_admin()
        result = await memory.db.write(lambda c: _confirm(c, who, text, admin))
        memory.invalidate()
        if result == "重建索引":
            await memory.enqueue("reindex")
            return "已安排重建索引。"
        return result
    access = await memory.access(who)
    if name == "状态":
        return (
            "云笺正在运行。可用 /云笺 暂停 关闭个人采集和回忆。"
            if access.valid
            else "当前账号已暂停记忆或受范围限制。"
        )
    if not access.valid:
        return "当前账号已暂停或受范围限制，请检查 /云笺 状态。"
    if name == "记住":
        await memory.note(access, text, key=message_key(event))
        return "已记住并固定。"
    if name in ("回忆", "我的记忆") and who.group_id:
        return "群聊中不展示个人记忆，请在私聊中查看。"
    if name == "我的记忆":
        return await memory.db.read(lambda c: _mine(c, access))
    if name == "回忆":
        if not text:
            return "请在回忆后填写关键词。"
        result = await memory.recall(
            access,
            text[:768],
            explicit=True,
            active_recall=True,
            turn=digest(who.thread, message_key(event)),
        )
        items = result.get("selected", [])
        return (
            "\n".join(f"· {r['rendered'][:360]}" for r in items[:5])
            or "没有找到足够相关的记忆。"
        )
    return _HELP
