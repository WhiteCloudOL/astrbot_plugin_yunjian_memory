"""Chat commands with owner-bound, expiring confirmation challenges."""

import json
import secrets
import sqlite3
import time
from typing import Any

from .access import Access, Identity, digest
from .admin.library import state_sql
from .intake import resolve, stamp
from .origin import WebOrigin
from .records import Config, erase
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
_HELP = """云笺记忆  ·  管理员指南
也可以用 {prefix}yj 或 {prefix}yunjian

记下与回忆
{prefix}云笺 记住 我喜欢喝乌龙茶
{prefix}云笺 回忆 乌龙茶
{prefix}云笺 我的记忆  ·  查看最近 8 条

管理自己的记忆
{prefix}云笺 状态  ·  查看采集和回忆设置
{prefix}云笺 暂停  ·  保留记录，暂停读写
{prefix}云笺 恢复  ·  重新启用记忆

整理记录  ·  仅限私聊
{prefix}云笺 忘记 乌龙茶  ·  先看匹配范围
{prefix}云笺 清空  ·  清除当前机器人下本人所有人格的记忆
删除前需在 2 分钟内发送确认码

回忆和查看列表请用私聊，群里不展示个人记忆

管理员工具
{prefix}云笺 统计  ·  记录数量与索引进度
{prefix}云笺 诊断  ·  检查数据完整性
{prefix}云笺 总结  ·  提前整理待处理消息
{prefix}云笺 总结 进度  ·  查看入库和筛选结果
{prefix}云笺 备份  ·  保存数据库快照
{prefix}云笺 维护  ·  更新记忆状态并清理到期记录
{prefix}云笺 重建索引  ·  私聊确认后执行"""


def _challenge(
    conn: sqlite3.Connection, who: Identity, action: str, text: str, prefix: str
) -> str:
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
                "SELECT uid FROM evidence WHERE owner_id=? AND persona_id=? AND instr(text,?)>0 AND processed=0 LIMIT 501",
                args,
            )
        ]
        n, e = len(targets["memories"]), len(targets["evidence"])
        if n > 500 or e > 500:
            return "匹配范围过大，请使用更精确的关键词"
        if not n and not e:
            return "没有找到你的相关记录"
        description = (
            f"将删除当前人格下匹配的 {n} 条记忆和 {e} 条暂存消息及关联的历史版本"
        )
    elif action == "清空":
        description = "将清空你在当前机器人下所有人格、会话和群聊的个人记忆、暂存消息、档案及身份绑定"
    else:
        description = "重建全文和向量索引可能消耗模型额度"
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
    return description + f"\n请在 2 分钟内发送以下指令确认\n{prefix}云笺 确认 {token}"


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
                "SELECT id FROM memories WHERE owner_id=? UNION SELECT memory_id "
                "FROM event_participants WHERE owner_id=?",
                (who.owner, who.owner),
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
    return "已彻底删除匹配的个人记录\n旧备份按保留期轮换，恢复时会排除这些记录"


def _mine(conn: sqlite3.Connection, access: Access, config: Config) -> dict[int, str]:
    where, args = access.sql()
    state, params = state_sql(config, time.time())
    rows = conn.execute(
        f"SELECT m.* FROM memories m WHERE {where} AND owner_id=? "
        f"AND ({state}) IN ('active','fading') "
        "ORDER BY pinned DESC,updated_at DESC LIMIT 8",
        [*args, access.identity.owner, *params],
    )
    labels = {
        "assistant": "【自身回复】",
        "dialogue": "【对话经过】",
        "reported": "【转述，未经本人确认】",
    }
    return {
        r["id"]: f"· {labels.get(r['subject'], '')}{r['text'][:100]}"
        for r in rows
        if access.allows(r)
    }


async def command(memory: Memory, event: Any, line: str) -> str | None:
    """Dispatch a bilingual memory command using only verified event attributes."""
    # Recheck on execution even if the host overrides a registered permission.
    if not memory.config["commands_enabled"]:
        return None
    if not event.is_admin():
        return "云笺命令仅限 AstrBot 管理员"
    name, _, text = clean(line).partition(" ")
    name = _ALIASES.get(name.lower(), name)
    text = text.strip()
    prefixes = memory.context.get_config(str(event.unified_msg_origin)).get(
        "wake_prefix", []
    )
    prefix = "/" if "/" in prefixes or not prefixes else prefixes[0]
    if not name or name == "帮助" or name not in _ALIASES.values():
        return _HELP.format(prefix=prefix)
    if not memory.ready:
        return "云笺暂未就绪，请稍后再试"
    if name in (*_JOBS, "统计", "诊断"):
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
                f"云笺记忆  ·  {name}\n记忆记录  {total} 条\n后台任务  {waiting} 项\n"
                f"全文检索  {'FTS5' if memory.db.fts else '本地倒排'}\n"
                f"向量进度 {index['indexed']}/{index['total']}"
                + (
                    "\n\n已安排完整性检查，可在设置与维护页查看结果"
                    if name == "诊断"
                    else ""
                )
            )
        if name == "总结":
            if text and text.lower() not in {"进度", "状态", "progress", "status"}:
                return f"发送 {prefix}云笺 总结 开始整理，或 {prefix}云笺 总结 进度 查看结果"
            message = await memory.summarize(start=not text)
            if not text and "排队" in message:
                message += f"\n发送 {prefix}云笺 总结 进度 查看入库结果"
            return message
        if name != "重建索引":
            await memory.enqueue(_JOBS[name])
            return f"已安排{name}，可在管理页查看进度"
    who = await resolve(memory, event)
    if name in ("暂停", "恢复"):
        await memory.pause(who, name == "暂停")
        return (
            f"已暂停本账号的采集和召回，原有记录仍保留\n发送 {prefix}云笺 恢复 可重新启用"
            if name == "暂停"
            else "已恢复本账号的记忆功能，仍遵循管理员的范围设置"
        )
    if name in ("忘记", "清空", "确认", "重建索引"):
        if who.group_id:
            return "请在私聊中操作，以免公开个人信息或确认码"
        if name != "确认":
            return await memory.db.write(
                lambda c: _challenge(c, who, name, text, prefix), changed=False
            )
        admin = event.is_admin()
        result = await memory.db.write(
            lambda c: _confirm(c, who, text, admin), on_commit=memory.invalidate
        )
        if result == "重建索引":
            await memory.enqueue("reindex")
            return "已安排重建索引"
        return result
    access = await memory.access(who)
    if name == "状态":
        if not access.valid:
            return "云笺记忆  ·  当前账号已暂停或受访问范围限制"
        cfg = memory.config
        collecting = who.can_capture(cfg)
        scope = (
            ("全量采集" if cfg["full_capture"] else "仅进入对话模型时采集")
            if collecting
            else "已关闭或不在采集范围"
        )
        mode = "即时 LLM" if cfg["instant_llm"] else "窗口 LLM"
        timing = (
            "逐条排队，后台判断"
            if cfg["instant_llm"]
            else f"满 {cfg['batch_messages']} 条、{cfg['batch_chars']} 字或空闲 {cfg['idle_seconds']} 秒，每窗最多写入 {cfg['extract_limit']} 条"
        )
        if not cfg["use_llm"]:
            mode, timing = "模型处理已暂停", "暂存至恢复处理或保留期届满"
        lines = ["云笺记忆  ·  当前会话", f"自动采集  {scope}"]
        if collecting:
            lines.extend(
                (
                    f"入库判断  {mode}",
                    f"处理时机  {timing}",
                    "自身回复  " + ("开启" if cfg["capture_replies"] else "关闭"),
                )
            )
        lines.append("聊天回忆  " + ("已开启" if cfg["max_tokens"] else "已关闭"))
        lines.append(f"\n{prefix}云笺 帮助  ·  查看用法")
        return "\n".join(lines)
    if not access.valid:
        return f"当前账号已暂停或受访问范围限制，请发送 {prefix}云笺 状态 查看"
    if name == "记住":
        if not text:
            return f"请写下你希望我记住的内容\n{prefix}云笺 记住 我喜欢喝乌龙茶"
        web = WebOrigin.read(event)
        label = stamp(event)
        await memory.note(
            access,
            text,
            key=label.key,
            at=label.at,
            link=await web.bind(memory.context) if web else None,
        )
        return "已记住并固定"
    if name in ("回忆", "我的记忆") and who.group_id:
        return "群聊中不展示个人记忆，请在私聊中查看"
    if name == "我的记忆":
        for attempt in range(2):
            version = memory.db.version
            items = await memory.db.read(
                lambda c, grant=access: _mine(c, grant, memory.config)
            )
            if not items:
                break
            if (
                await memory.ledger.verify(memories=tuple(items))
                and access.valid
                and version == memory.db.version
            ):
                return "最近的记忆\n" + "\n".join(items.values())
            if not attempt:
                access = await memory.access(who)
        return "暂时没有可显示的个人记忆"
    if name == "回忆":
        if not text:
            return f"请在回忆后填写关键词\n{prefix}云笺 回忆 乌龙茶"
        result = await memory.recall(
            access,
            text[:768],
            explicit=True,
            active_recall=True,
            turn=digest(who.thread, stamp(event).key),
        )
        items = result.get("selected", [])
        return (
            "\n".join(f"· {r['rendered'][:360]}" for r in items[:5])
            or "没有找到足够相关的记忆"
        )
    return f"请发送 {prefix}云笺 帮助 查看全部指令"
