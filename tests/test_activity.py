"""Guard transaction accuracy, message-level noise and plugin logging boundaries."""

import asyncio
import sqlite3
import threading
import time
from types import SimpleNamespace

import pytest

from yun import activity
from yun.access import Identity
from yun.config import DEFAULTS, nested
from yun.service import Memory

ORIGIN = Identity(
    "demo", "app", "bot", "secret-persona", "secret-account", "", "c", "s"
)


@pytest.fixture
async def observed(tmp_path, monkeypatch):
    recorded = asyncio.Event()

    class Sink:
        def info(self, template, *args):
            line = template % args
            assert "secret-" not in line and "乌龙茶" not in line
            info.append(line)
            recorded.set()

        def debug(self, template, *args):
            line = template % args
            assert "secret-" not in line and "乌龙茶" not in line
            debug.append(line)

    info, debug = [], []
    monkeypatch.setattr(activity, "logger", Sink())

    class Provider:
        def meta(self):
            return SimpleNamespace(id="fixture", model="stub")

        async def text_chat(self, **kwargs):
            return SimpleNamespace(
                role="assistant",
                completion_text='{"facts":[{"evidence":1,"quote":"我喜欢喝乌龙茶","note":"喜欢喝乌龙茶","kind":"preference","attribute":"preference.drink","value":"乌龙茶","importance":0.7,"confidence":0.9},{"evidence":2,"quote":"我喜欢吃苹果","note":"喜欢吃苹果","kind":"preference","attribute":"preference.food","value":"苹果","importance":0.7,"confidence":0.9}]}',
            )

    config = nested({**DEFAULTS, "batch_messages": 2, "extract_provider": "fixture"})
    del config["capture"]["activity_log"]
    memory = Memory(
        SimpleNamespace(get_all_providers=lambda: [Provider()]), config, tmp_path
    )
    await memory.open()
    try:
        yield memory, info, debug, recorded
    finally:
        await memory.close()


async def test_capture_is_not_a_write_and_one_batch_has_one_summary(observed):
    memory, info, debug, recorded = observed
    access = await memory.access(ORIGIN)
    assert await memory.capture(access, "a", "我喜欢喝乌龙茶")
    assert not info
    assert any("pending=1/2" in line for line in debug)
    assert await memory.capture(access, "b", "我喜欢吃苹果")
    async with asyncio.timeout(5):
        await recorded.wait()
    assert info == ["YunJian write source=automatic applied=2"]
    assert any("extract finished" in line for line in debug)
    info.clear()
    result = await memory.recall(
        access, "我喜欢喝什么？", explicit=True, active_recall=True
    )
    assert len(result["selected"]) == 1
    assert info == ["YunJian recall source=command hits=1"]


async def test_delayed_edit_cannot_renew_a_due_record_before_maintenance(observed):
    memory, info, _, _ = observed
    access = await memory.access(ORIGIN)
    now = time.time()
    created = now - (DEFAULTS["summary_days"] + 1) * 86400
    mid = await memory.note(access, "我喜欢喝乌龙茶", key="original")
    await memory.db.write(
        lambda c: (
            c.execute(
                "UPDATE memories SET kind='summary',pinned=0,created_at=?,reinforced_at=?,valid_from=? WHERE id=?",
                (created, created, created, mid),
            ).rowcount
        )
    )
    info.clear()
    with pytest.raises(ValueError, match="历史版本"):
        await memory.note(
            access, "我喜欢喝绿茶", key="delayed", previous_id=mid, at=now - 2 * 86400
        )
    assert not info
    assert (
        await memory.db.read(
            lambda c: c.execute("SELECT count(*) FROM memories").fetchone()[0]
        )
        == 1
    )


async def test_rolled_back_record_cannot_emit_success(observed):
    memory, info, _, _ = observed

    def fail_at_commit(conn):
        conn.execute(
            "CREATE TABLE guard (ref INTEGER REFERENCES memories(id) DEFERRABLE INITIALLY DEFERRED)"
        )
        conn.execute(
            "CREATE TRIGGER block AFTER INSERT ON memories BEGIN INSERT INTO guard VALUES(-1); END"
        )

    await memory.db.write(fail_at_commit)
    access = await memory.access(ORIGIN)
    with pytest.raises(sqlite3.IntegrityError):
        await memory.note(access, "我喜欢喝乌龙茶", key="a")
    assert not info
    assert not await memory.db.read(
        lambda c: c.execute("SELECT 1 FROM memories").fetchone()
    )


async def test_cancelled_awaiter_still_reports_a_committed_write_once(
    observed, monkeypatch
):
    memory, info, _, _ = observed
    access = await memory.access(ORIGIN)
    notify = []
    monkeypatch.setattr(memory.scheduler, "notify", notify.append)
    release = threading.Event()
    busy = threading.Event()

    def hold_writer(_):
        busy.set()
        assert release.wait(timeout=4)

    blocker = asyncio.create_task(memory.db.write(hold_writer, changed=False))
    try:
        assert await asyncio.to_thread(busy.wait, 2)
        task = asyncio.create_task(memory.note(access, "我喜欢喝乌龙茶", key="late"))
        await asyncio.sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert not info
    finally:
        release.set()
        await blocker
    await memory.db.write(lambda c: None, changed=False)
    assert (
        await memory.db.read(
            lambda c: c.execute("SELECT count(*) FROM memories").fetchone()[0]
        )
        == 1
    )
    assert info == ["YunJian write source=manual applied=1"]
    assert await memory.note(access, "我喜欢喝乌龙茶", key="late")
    assert len(info) == 1 and notify == ["vector"]


async def test_detailed_counts_merge_and_silent_mode_keeps_writing(observed):
    memory, info, debug, _ = observed
    memory.activity.level = "详细"
    for key in ("first", "repeat"):
        await memory.note(await memory.access(ORIGIN), "我喜欢喝乌龙茶", key=key)
    assert "added=1 revised=0 merged=0" in info[0]
    assert "added=0 revised=0 merged=1" in info[1]
    access = await memory.access(ORIGIN)
    result = await memory.recall(access, "晚安")
    memory.activity.recall("chat", result)
    assert len(info) == 2
    assert any("recall skipped" in line for line in debug)
    memory.activity.level = "关闭"
    info.clear()
    debug.clear()
    assert await memory.note(access, "我喜欢吃苹果", key="b")
    result = await memory.recall(
        await memory.access(ORIGIN), "我喜欢喝什么？", tool=True
    )
    assert result["selected"] and not info and not debug


async def test_cancelling_shutdown_does_not_cancel_a_registered_writer(db):
    release = threading.Event()
    started = threading.Event()
    committed = []

    def hold(conn):
        started.set()
        assert release.wait(timeout=4)
        return conn.execute("SELECT 1").fetchone()[0]

    write = asyncio.create_task(
        db.write(hold, on_commit=lambda: committed.append(True))
    )
    try:
        assert await asyncio.to_thread(started.wait, 2)
        closing = asyncio.create_task(db.close())
        await asyncio.sleep(0)
        closing.cancel()
        await asyncio.sleep(0)
    finally:
        release.set()
    with pytest.raises(asyncio.CancelledError):
        await closing
    assert await write == 1 and committed == [True]
    await db.close()


async def test_repeated_cancellation_cannot_release_the_restore_barrier(db):
    release = threading.Event()
    started = threading.Event()

    def hold(_):
        started.set()
        assert release.wait(timeout=4)

    restore = asyncio.create_task(db.exclusive(hold))
    try:
        assert await asyncio.to_thread(started.wait, 2)
        for _ in range(2):
            restore.cancel()
            await asyncio.sleep(0)
        assert not restore.done()
    finally:
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await restore
    assert await db.read(lambda c: c.execute("SELECT 1").fetchone()[0]) == 1
