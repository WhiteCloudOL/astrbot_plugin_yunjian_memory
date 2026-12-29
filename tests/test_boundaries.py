"""Authorization, identity, time and queue regression scenarios."""

import asyncio
import sqlite3
import time
from dataclasses import replace

import pytest

from yun import queue
from yun.access import Access, Identity
from yun.backup import Backups
from yun.config import DEFAULTS
from yun.db import Database
from yun.maintenance import inspect_storage
from yun.records import checked, erase, remember, rescope, source
from yun.schema import VERSION
from yun.write import local_extract, manual

ME = Identity("qq", "instance-a", "bot", "rain", "1001", "", "c1", "origin")
NOW = int(time.time()) - 600


def save(c, who=ME, note="我喜欢喝奶茶", key="1", at=NOW, scope="persona_user"):
    """Capture a real local proposal with its source."""
    ref = source(c, who, key, note, at, processed=True)
    draft = local_extract([ref])[0]
    return remember(c, who, draft, DEFAULTS, now=at, scope=scope)


def visible(conn, access):
    """Compare SQL prefiltering with live authorization on the same rows."""
    where, args = access.sql()
    sql = {
        r[0] for r in conn.execute(f"SELECT m.id FROM memories m WHERE {where}", args)
    }
    final = {
        r["id"] for r in conn.execute("SELECT * FROM memories") if access.allows(r)
    }
    assert sql == final
    return sql


async def test_disconnect_during_settings_save_does_not_split_host_and_workers(
    tmp_path,
):
    """After dispatch, persistence and worker replacement form one critical operation."""
    from types import SimpleNamespace

    from yun.config import nested, validate, version
    from yun.service import Memory

    class Native(dict):
        async def save_config_async(self, updated):
            self.update(updated)
            saving.cancel()
            await asyncio.sleep(0)
            return True

    config = Native(nested(DEFAULTS))
    service = Memory(SimpleNamespace(), config, tmp_path)
    await service.open()
    try:
        expected = {**service.config, "model_timeout": 31}
        saving = asyncio.create_task(
            service.configure(expected, version(service.config))
        )
        with pytest.raises(asyncio.CancelledError):
            await saving
        assert service.ready
        assert (
            validate(config, native=True)
            == service.config
            == service.provider.config
            == expected
        )
    finally:
        await service.close()


async def test_failed_startup_never_exposes_ready_storage_or_workers(
    tmp_path, monkeypatch
):
    """A failed plugin load may not get a separate host unload callback."""
    from types import SimpleNamespace

    from yun.service import Memory

    mem = Memory(SimpleNamespace(), {}, tmp_path)
    start = mem.scheduler.start

    async def interrupted():
        await start()
        raise OSError("interrupted startup")

    monkeypatch.setattr(mem.scheduler, "start", interrupted)
    try:
        with pytest.raises(OSError, match="interrupted startup"):
            await mem.open()
        assert not mem.ready and not mem.scheduler._tasks
        with pytest.raises(RuntimeError):
            await mem.db.read(lambda c: c.execute("SELECT 1").fetchone())
    finally:
        await mem.close()


async def test_cancelled_backup_holds_the_lock_until_snapshot_and_rotation_complete(
    db, monkeypatch
):
    """The next retention pass must never race a detached snapshot writer."""
    import threading

    service = Backups(db, DEFAULTS)
    copying = asyncio.Event()
    loop = asyncio.get_running_loop()
    resume = threading.Event()
    original = service._copy

    def blocked(c):
        loop.call_soon_threadsafe(copying.set)
        resume.wait(3)
        return original(c)

    monkeypatch.setattr(service, "_copy", blocked)
    saving = asyncio.create_task(service.create())
    await copying.wait()
    saving.cancel()
    listing = asyncio.create_task(service.list())
    try:
        await asyncio.sleep(0)
        assert not saving.done()
    finally:
        resume.set()
        completed, rows = await asyncio.gather(saving, listing, return_exceptions=True)
    assert isinstance(completed, asyncio.CancelledError)
    assert len(rows) == 1 and rows == await service.list()


async def test_integrity_snapshots_follow_writes_and_still_report_missing_indexes(db):
    assert await inspect_storage(db, None, repair=False) == "ok"
    mid = await db.write(save)
    assert await inspect_storage(db, None, repair=False) == "ok"
    statement = (
        "DELETE FROM recall_memory_fts WHERE rowid=?"
        if db.fts
        else "DELETE FROM recall_memory_terms WHERE doc=?"
    )
    await db.write(lambda conn: conn.execute(statement, (mid,)).rowcount)
    assert await inspect_storage(db, None, repair=False) == "发现索引偏差"


async def test_conversation_handoff_and_exact_identity_boundaries(db):
    def exercise(c):
        across = save(c)
        session = save(c, key="2", scope="session")
        new = replace(ME, conversation_id="c2", source_session_id="origin2")
        assert visible(c, Access(new, DEFAULTS)) == {across}
        assert visible(c, Access(ME, DEFAULTS)) == {across, session}
        for field in (
            "persona_id",
            "platform_id",
            "adapter_id",
            "bot_id",
        ):
            principal = replace(ME, **{field: "other"})
            assert not visible(c, Access(principal, DEFAULTS))
        for key, value in [
            ("deny_users", ["1001"]),
            ("allow_users", ["other"]),
            ("isolated_sessions", ["origin"]),
        ]:
            assert not visible(c, Access(new, {**DEFAULTS, key: value}))
        assert visible(
            c, Access(ME, {**DEFAULTS, "isolated_sessions": ["origin"]})
        ) == {session}
        return across

    mid = await db.write(exercise)
    epoch = 1
    access = Access(ME, DEFAULTS, current=lambda: epoch, epoch=epoch)
    assert await db.read(lambda c: visible(c, access))
    epoch += 1
    with pytest.raises(ValueError):
        await db.read(lambda c: checked(c, access, mid))


async def test_authorized_sharing_does_not_share_private_evidence(db):
    guest = replace(ME, user_id="other", group_id="room")
    author = replace(ME, group_id="room")
    other_group = replace(ME, group_id="another")
    sharing = {
        **DEFAULTS,
    }

    def exercise(c):
        own = save(c, scope="session")
        shared = save(c, author, "我们计划明天去露营", scope="group")
        assert visible(c, Access(guest, DEFAULTS)) == {shared}
        assert visible(c, Access(guest, sharing)) == {shared}
        assert not visible(c, Access(other_group, sharing))
        assert visible(c, Access(ME, sharing)) == {
            own,
            shared,
        }
        import json

        grants = {
            **sharing,
            "custom_rules": [json.dumps({"from": ME.principal, "to": guest.principal})],
        }
        rescope(c, checked(c, Access(ME, grants), own), "custom", grants)
        assert visible(c, Access(guest, grants)) == {shared}
        target = Access(guest, {**grants, "private_to_group": True})
        assert visible(c, target) == {own, shared}
        from yun.admin.library import detail

        for mid in (own, shared):
            assert "evidence" not in detail(c, target, mid, DEFAULTS)
        changed = replace(ME, platform_id="tg", user_id="204")
        bound = Access(changed, sharing, linked=[ME])
        selected = save(c, ME, "我喜欢吃苹果", key="2")
        assert visible(c, bound) == {selected}
        assert "evidence" not in detail(c, bound, selected, DEFAULTS)
        assert not c.execute(
            "SELECT 1 FROM evidence WHERE processed=1 AND text<>''"
        ).fetchone()

    await db.write(exercise)


async def test_late_extraction_does_not_overwrite_a_newer_correction(db):
    recent = await db.write(lambda c: save(c, ME, "我现在改喝咖啡", "2", NOW + 86400))
    await db.write(lambda c: save(c, ME, "我以前改喝奶茶", "1", NOW))
    rows = await db.read(
        lambda c: [
            dict(r) for r in c.execute("SELECT * FROM memories ORDER BY valid_from")
        ]
    )
    assert rows[-1]["id"] == recent
    assert rows[-1]["state"] == "active"
    assert rows[0]["valid_to"] == NOW + 86400
    assert rows[0]["state"] != "active"


async def test_ticket_revocation_during_extraction_and_recovery(db):
    config = {**DEFAULTS, "batch_messages": 2}
    for i, text in enumerate(["我喜欢喝奶茶", "我喜欢吃苹果"]):
        assert await db.write(
            lambda c, i=i, text=text: queue.capture(
                c, ME, str(i), text, NOW + i, config
            )
        )
    job = await db.write(lambda c: queue.claim(c, extraction=True, now=NOW + 5))
    drafts = [replace(d, model_reviewed=True) for d in local_extract(job["messages"])]
    await db.write(lambda c: erase(c, [], [m.id for m in job["messages"]]))
    assert not await db.write(lambda c: queue.commit_batch(c, job, drafts, config))
    assert not await db.read(lambda c: visible(c, Access(ME, config)))
    assert not await db.write(
        lambda c: queue.capture(c, ME, "1", "我喜欢吃苹果", NOW + 60, config)
    )


async def test_backup_restore_replays_deletions_and_preserves_unrelated_data(db):
    service = Backups(db, DEFAULTS)
    first = await db.write(save)
    keep = await db.write(lambda c: save(c, replace(ME, user_id="u2")))
    name = await service.create()
    await db.write(lambda c: erase(c, [first]))
    await service.restore(name)
    assert await db.read(lambda c: visible(c, Access(ME, DEFAULTS, admin=True))) == {
        keep
    }
    assert (
        await db.read(
            lambda c: c.execute("SELECT count(*) FROM evidence").fetchone()[0]
        )
        == 1
    )
    with pytest.raises(ValueError):
        await service.restore("../" + name)
    (service.folder / name).write_bytes(b"corrupt")
    with pytest.raises(ValueError):
        await service.restore(name)
    assert await db.read(lambda c: visible(c, Access(ME, DEFAULTS, admin=True))) == {
        keep
    }


async def test_restore_does_not_bring_back_an_expired_source_or_usage_history(db):
    now = time.time()
    past = now - 120 * 86400
    service = Backups(db, DEFAULTS)
    await db.write(lambda c: save(c, key="old", at=past))
    await db.write(
        lambda c: (
            c.execute(
                "INSERT INTO usage(at,task,persona_id) VALUES (?, 'recall','test')",
                (past,),
            ).rowcount
        ),
        changed=False,
    )
    name = await service.create()
    await service.restore(name)
    assert await db.read(
        lambda c: tuple(
            c.execute(
                "SELECT (SELECT count(*) FROM evidence),(SELECT count(*) FROM usage),"
                "(SELECT count(*) FROM memories)"
            ).fetchone()
        )
    ) == (0, 0, 1)


async def test_restore_cannot_reuse_a_live_memory_id_or_roll_back_model_usage(db):
    """A stale dashboard tab must not act on a new memory under an old ID."""
    service = Backups(db, DEFAULTS)
    name = await service.create()
    old = await db.write(lambda c: save(c, key="old"))
    await db.write(
        lambda c: (
            c.execute(
                "INSERT INTO usage(at,task,persona_id,calls) VALUES (?, 'extract','test',1)",
                (time.time(),),
            ).rowcount
        )
    )
    await service.restore(name)
    current = await db.write(lambda c: save(c, key="new", note="我喜欢喝白茶"))
    assert current > old
    assert (
        await db.read(lambda c: c.execute("SELECT sum(calls) FROM usage").fetchone()[0])
        == 1
    )


async def test_parallel_redelivery_single_commit_and_cold_restart(db):
    at = time.time()

    def push(conn):
        ref = source(conn, ME, "k", "我的猫叫晴晴", at, processed=True)
        return remember(conn, ME, manual(ref), DEFAULTS, now=at) if ref else 0

    accepted = await asyncio.gather(*(db.write(push) for _ in range(20)))
    assert sum(bool(x) for x in accepted) == 1
    await db.close()
    reopened = Database(db.directory)
    try:
        await reopened.open()
        results = await asyncio.gather(
            *(
                reopened.read(lambda c: visible(c, Access(ME, DEFAULTS)))
                for _ in range(20)
            )
        )
        assert all(ids == {max(accepted)} for ids in results)
    finally:
        await reopened.close()


async def test_new_schema_creation_is_atomic_and_incompatible_files_are_untouched(
    tmp_path, monkeypatch
):
    import yun.recall.schema as schema

    db = Database(tmp_path)
    real = schema.install

    def interrupted(c):
        real(c)
        raise RuntimeError("interrupted")

    try:
        with monkeypatch.context() as patch:
            patch.setattr(schema, "install", interrupted)
            with pytest.raises(RuntimeError, match="interrupted"):
                await db.open()
        c = sqlite3.connect(db.path)
        try:
            assert not c.execute(
                "SELECT name FROM sqlite_master WHERE name='memories'"
            ).fetchall()
            c.execute(f"PRAGMA user_version={VERSION - 1}")
            c.execute("CREATE TABLE sentinel(id INTEGER)")
            c.commit()
        finally:
            c.close()
        original = db.path.read_bytes()
        with pytest.raises(RuntimeError, match="Unsupported"):
            await db.open()
        assert original == db.path.read_bytes()
        assert not list(tmp_path.glob("before-*.sqlite3"))
    finally:
        await db.close()


async def test_dynamic_retrieval_modes_keep_one_store_and_respect_host_sessions(db):
    room = replace(ME, group_id="room", source_session_id="a:GroupMessage:room")
    peer = replace(room, user_id="peer", conversation_id="another")
    outsider = replace(peer, group_id="new", source_session_id="a:GroupMessage:new")

    def exercise(c):
        ordinary = save(c, room, scope="default")
        fixed = save(c, room, key="fixed", scope="session")
        other = save(c, ME, key="private", scope="default")
        foreign = replace(ME, persona_id="other")

        def get(who, scope, **kw):
            return visible(
                c,
                Access(
                    who,
                    {
                        **DEFAULTS,
                        "default_scope": scope,
                        **kw,
                    },
                ),
            )

        assert get(peer, "session") == {ordinary, fixed}
        assert get(replace(peer, source_session_id="separate"), "session") == set()
        assert get(replace(ME, conversation_id=""), "session") == {other}
        assert get(outsider, "session") == set()
        assert get(outsider, "persona_user") == {ordinary, other}
        assert get(outsider, "persona_user", deny_users=[room.user_id]) == set()
        assert get(outsider, "persona_user", deny_groups=["room"]) == {other}
        assert get(
            outsider, "persona_user", isolated_sessions=[room.source_session_id]
        ) == {other}
        assert get(
            peer, "persona_user", isolated_sessions=[room.source_session_id]
        ) == {ordinary, fixed}
        assert get(foreign, "user") == set()
        assert get(foreign, "persona_user") == set()
        assert get(outsider, "user") == set()
        for field in ("bot_id", "adapter_id", "platform_id"):
            assert not get(replace(room, **{field: "other"}), "persona_user")
        assert get(outsider, "persona_user") == {ordinary, other}
        assert c.execute("SELECT count(*) FROM memories").fetchone()[0] == 3

    await db.write(exercise)


async def test_scope_modes_own_cross_group_and_public_group_memory(db):
    room = replace(ME, group_id="r", source_session_id="a:GroupMessage:r")
    guest = replace(room, user_id="guest")
    elsewhere = replace(guest, group_id="s", source_session_id="a:GroupMessage:s")

    def exercise(c):
        own = save(c, guest, key="one", scope="default")
        same = save(c, room, key="two", scope="default")
        cross = save(c, elsewhere, key="three", scope="default")
        private = save(c, ME, key="four", scope="default")
        shared = save(c, room, key="public", scope="group")
        fixed = save(c, ME, key="fixed", scope="user")
        all_ids = {own, same, cross, private, shared}
        assert visible(c, Access(guest, DEFAULTS)) == all_ids
        assert visible(c, Access(guest, {**DEFAULTS, "default_scope": "user"})) == {
            own,
            cross,
            shared,
        }
        assert visible(c, Access(guest, {**DEFAULTS, "default_scope": "session"})) == {
            own,
            same,
            shared,
        }
        assert visible(c, Access(guest, {**DEFAULTS, "deny_users": [ME.user_id]})) == {
            own,
            cross,
        }
        assert visible(
            c,
            Access(
                guest, {**DEFAULTS, "isolated_sessions": [elsewhere.source_session_id]}
            ),
        ) == all_ids - {cross}
        assert fixed not in visible(c, Access(guest, DEFAULTS))
        assert (
            Access(guest, DEFAULTS).key
            != Access(guest, {**DEFAULTS, "default_scope": "user"}).key
        )

    await db.write(exercise)


async def test_plugin_target_is_a_filter_and_never_an_impersonated_account(db):
    guest = replace(ME, user_id="reader", source_session_id="private")
    sender = replace(ME, group_id="team", source_session_id="a:GroupMessage:team")
    ids = {"group_id": sender.group_id, "user_id": sender.user_id}

    def exercise(c):
        same = save(c, sender, scope="default")
        save(c, sender, scope="session", key="fixed")
        save(c, replace(sender, user_id="else"), scope="default", key="else")
        save(c, ME, scope="default", key="private")
        save(c, replace(sender, persona_id="sun"), scope="bot", key="foreign")
        assert same in visible(c, Access(guest, DEFAULTS))
        assert visible(c, Access(guest, DEFAULTS, target=ids)) == {same}
        for change in (
            {"default_scope": "user"},
            {"default_scope": "session"},
            {"isolated_sessions": [sender.source_session_id]},
            {"deny_groups": [sender.group_id]},
            {"deny_users": [sender.user_id]},
            {"deny_users": [guest.user_id]},
        ):
            assert not visible(c, Access(guest, {**DEFAULTS, **change}, target=ids))
        assert not visible(c, Access(guest, DEFAULTS, target=ids, paused=True))
        c.execute("INSERT INTO pauses VALUES(?,?)", (sender.owner, NOW))
        with pytest.raises(ValueError):
            checked(c, Access(guest, DEFAULTS, target=ids), same)

    await db.write(exercise)
