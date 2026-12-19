"""A persona binding can move. The stored actor and individual grants cannot."""

import shutil
import time
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from yun import queue
from yun.access import Identity
from yun.config import DEFAULTS, nested
from yun.personas import Directory, catalog, options
from yun.records import remember, source
from yun.service import Memory
from yun.write import manual

ORIGIN = Identity(
    "platform", "adapter", "bot@profile", "旧名", "reader", "group", "window", "session"
)
START = datetime(2026, 1, 1, tzinfo=UTC)


def _instance(path, *names, sharing=False):
    personas = [
        SimpleNamespace(persona_id=name, id=i + 1, created_at=START)
        for i, name in enumerate(names)
    ]
    context = SimpleNamespace(
        persona_manager=SimpleNamespace(personas=personas),
        get_all_providers=lambda: [],
    )
    return Memory(
        context,
        nested(
            {
                **DEFAULTS,
                "mode": "keyword",
                "use_llm": False,
                "shared_recall_restricted": not sharing,
            }
        ),
        path,
    )


def _snapshot(conn):
    return {
        table: list(map(tuple, conn.execute(f"SELECT * FROM {table} ORDER BY 1,2")))
        for table in (
            "memories",
            "evidence",
            "memory_sources",
            "memory_evidence",
            "profiles",
            "buffers",
        )
    }


async def test_rename_follows_a_stable_record_but_not_a_reused_id_or_name(db):
    host = _instance(db.directory, "旧名").context
    row = host.persona_manager.personas[0]

    def exercise(conn):
        directory = Directory.load(conn, catalog(host))
        msg = source(
            conn,
            ORIGIN,
            "before-rename",
            "喜欢鹤望兰",
            time.time(),
            role="manual",
            processed=True,
        )
        remember(conn, ORIGIN, manual(msg), DEFAULTS)
        stored = _snapshot(conn)
        assert directory.active == {"旧名": "旧名"}
        row.persona_id = "新名"
        row.created_at = START.replace(tzinfo=None)
        moved = Directory.load(conn, catalog(host))
        assert moved.active == {"新名": "旧名"}
        assert moved.labels["旧名"] == "新名"
        row.created_at += timedelta(microseconds=1)
        recreated = Directory.load(conn, catalog(host))
        assert recreated.active["新名"] != "旧名"
        assert recreated.labels["旧名"] == "新名（未绑定）"
        row.persona_id = "旧名"
        assert Directory.load(conn, catalog(host)).active["旧名"] != "旧名"
        assert stored == _snapshot(conn)
        host.persona_manager.personas.append(
            SimpleNamespace(id=row.id, created_at=row.created_at, persona_id="别名")
        )
        with pytest.raises(ValueError, match="冲突"):
            catalog(host)

    await db.write(exercise)


async def test_manual_move_rechecks_both_sides_and_preserves_grants_across_restore(
    tmp_path,
):
    mem = _instance(tmp_path, "旧名", "新名", sharing=True)
    target = replace(ORIGIN, persona_id="新名")
    await mem.open()

    async def preview():
        directory = await mem.sync_personas(refresh=True)
        items = {
            row["slot"]: row
            for row in await mem.db.read(lambda c: options(c, directory))
        }
        a, b = items["旧名"], items["新名"]
        assert a["pending"] == 1 and a["linked"] == 1
        return dict(
            source=a["slot"],
            target=b["slot"],
            source_version=a["version"],
            target_version=b["version"],
            confirm=True,
            keep_separate=False,
        )

    try:
        old = await mem.access(ORIGIN)
        other = await mem.access(target)
        await mem.note(old, "我喜欢桂花乌龙", key="one")
        assert await mem.capture(old, "queued", "我刚做完一块木雕")
        await mem.db.write(
            lambda c: (
                c.execute(
                    "INSERT INTO profiles(owner_id,persona_id,binding,platform_id,adapter_id,bot_id,user_id) "
                    "VALUES(?,?,?,?,?,?,?)",
                    (
                        ORIGIN.owner,
                        ORIGIN.persona_id,
                        "link",
                        ORIGIN.platform_id,
                        ORIGIN.adapter_id,
                        ORIGIN.bot_id,
                        ORIGIN.user_id,
                    ),
                ).rowcount
            )
        )
        stale = await preview()
        assert old.valid and other.valid
        await mem.note(other, "我喜欢茉莉花茶", key="two")
        with pytest.raises(ValueError, match="已变化"):
            await mem.rebind_persona({**stale, "keep_separate": True})
        move = await preview()
        with pytest.raises(ValueError, match="单独保留"):
            await mem.rebind_persona(move)
        assert old.valid and other.valid
        before = await mem.db.read(_snapshot)
        backup = await mem.backups.create()
        await mem.rebind_persona({**move, "keep_separate": True})
        assert before == await mem.db.read(_snapshot)
        assert not old.valid and not other.valid
        assert mem.directory.active["新名"] == "旧名"
        assert mem.directory.active["旧名"] not in ("旧名", "新名")
        assert mem.directory.labels["新名"] == "新名（未绑定）"
        with pytest.raises(ValueError, match="已变化"):
            await mem.rebind_persona({**move, "keep_separate": True})
        current = mem.directory
    finally:
        await mem.close()

    mem = _instance(tmp_path, "旧名", "新名", sharing=True)
    await mem.open()
    try:
        assert mem.directory == current
        # Startup rearms the timer. The worker recomputes the original idle
        # deadline from the last event on its first maintenance tick.
        await mem.db.write(lambda c: queue.tick(c, mem.config, time.time()))
        assert before == await mem.db.read(_snapshot)
        await mem.restore(backup)
        assert mem.directory == current
        after = await mem.db.read(_snapshot)
        assert (
            after["memories"] == before["memories"]
            and after["profiles"] == before["profiles"]
        )
        assert not after["buffers"] and len(after["evidence"]) == 2
        active = replace(target, persona_id=mem.directory.active["新名"])
        assert (
            "桂花乌龙"
            in (await mem.recall(await mem.access(active), "桂花乌龙", explicit=True))[
                "text"
            ]
        )
        assert not (
            await mem.recall(await mem.access(active), "茉莉花茶", explicit=True)
        )["text"]
        for shared in (
            replace(active, group_id="other", source_session_id="room2"),
            replace(active, group_id="", source_session_id="private"),
            replace(active, user_id="other"),
        ):
            assert (
                "桂花乌龙"
                in (
                    await mem.recall(
                        await mem.access(shared), "桂花乌龙", explicit=True
                    )
                )["text"]
            )
        for wrong in (
            replace(active, persona_id=mem.directory.active["旧名"]),
            replace(active, adapter_id="other"),
            replace(active, bot_id="other"),
        ):
            assert not (
                await mem.recall(await mem.access(wrong), "桂花乌龙", explicit=True)
            )["text"]
    finally:
        await mem.close()


async def test_copied_snapshot_cannot_inherit_an_unrelated_databases_bindings(tmp_path):
    first = _instance(tmp_path / "first", "旧名")
    second = _instance(tmp_path / "second", "旧名")
    await first.open()
    await second.open()
    try:
        await first.note(await first.access(ORIGIN), "喜欢喝茶", key="one")
        foreign = await first.backups.create()
        second.backups.folder.mkdir(exist_ok=True)
        shutil.copyfile(first.backups.folder / foreign, second.backups.folder / foreign)
        with pytest.raises(ValueError, match="当前记忆库"):
            await second.restore(foreign)
        assert not (await second.db.read(_snapshot))["memories"]
    finally:
        await first.close()
        await second.close()
