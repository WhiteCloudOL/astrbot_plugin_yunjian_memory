"""Authorization, identity, time and queue regression scenarios."""

import asyncio
import sqlite3
import time
from dataclasses import asdict, replace

import pytest

from yun import queue
from yun.access import Access, Identity
from yun.backup import Backups
from yun.config import DEFAULTS
from yun.db import Database
from yun.maintenance import inspect_storage
from yun.records import checked, erase, insert, remember, rescope, source
from yun.schema import BASE, OPERATIONS, VERSION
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
            "user_id",
            "platform_id",
            "adapter_id",
            "bot_id",
            "group_id",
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

    def exercise(c):
        own = save(c)
        shared = save(c, author, "我们计划明天去露营", scope="group")
        assert visible(c, Access(guest, DEFAULTS)) == {shared}
        assert not visible(c, Access(other_group, DEFAULTS))
        assert visible(c, Access(ME, DEFAULTS)) == {own}
        assert visible(c, Access(ME, {**DEFAULTS, "group_to_private": True})) == {
            own,
            shared,
        }
        import json

        grants = {
            **DEFAULTS,
            "custom_rules": [json.dumps({"from": ME.principal, "to": guest.principal})],
        }
        rescope(c, checked(c, Access(ME, grants), own), "custom", grants)
        assert visible(c, Access(guest, grants)) == {shared}
        target = Access(guest, {**grants, "private_to_group": True})
        assert visible(c, target) == {own, shared}
        assert not target.allows_raw(checked(c, target, own))
        assert not target.allows_raw(checked(c, target, shared))
        changed = replace(ME, platform_id="tg", user_id="204")
        bound = Access(changed, DEFAULTS, linked=[ME])
        selected = save(c, ME, "我喜欢吃苹果", key="2")
        assert visible(c, bound) == {selected}
        assert not bound.allows_raw(checked(c, bound, selected))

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


async def test_v2_upgrade_preserves_support_and_never_guesses_host_turns(tmp_path):
    db = Database(tmp_path)
    c = sqlite3.connect(db.path)
    try:
        c.executescript(BASE + OPERATIONS + "PRAGMA user_version=2;")
        owner = {**asdict(ME), "owner_id": ME.owner}
        source_id = insert(
            c,
            "evidence",
            {
                **owner,
                "uid": "raw",
                "message_id": "original",
                "text": "我喜欢喝茶",
                "sender": ME.user_id,
                "at": NOW,
                "role": "user",
                "thread": ME.thread,
                "processed": 1,
            },
        )
        for uid, text in (("has-source", "我喜欢喝茶"), ("aged-out", "我喜欢游泳")):
            mid = insert(
                c,
                "memories",
                {
                    **owner,
                    "uid": uid,
                    "family": uid,
                    "scope": "persona_user",
                    "visibility": "private",
                    "audience": ME.audience("persona_user"),
                    "text": text,
                    "kind": "fact",
                    "importance": 0.7,
                    "confidence": 1,
                    "event_at": NOW,
                    "created_at": NOW,
                    "updated_at": NOW,
                    "valid_from": NOW,
                    "reinforced_at": NOW,
                    "source": "auto",
                    "dedup_key": uid,
                },
            )
            if uid == "has-source":
                c.execute("INSERT INTO memory_evidence VALUES (?,?)", (mid, source_id))
        c.executemany(
            "INSERT INTO jobs(kind,state,attempts,created_at,updated_at,ready_at,error) "
            "VALUES ('check',?,?,0,0,0,?)",
            [
                ("running", 2, ""),
                ("running", 3, ""),
                ("failed", 3, "private provider text"),
            ],
        )
        c.commit()
    finally:
        c.close()
    try:
        await db.open()
        assert len(list(tmp_path.glob("before-v2-*.sqlite3"))) == 1

        def verify(conn):
            assert conn.execute("PRAGMA user_version").fetchone()[0] == VERSION
            assert visible(conn, Access(ME, DEFAULTS)) == {1, 2}
            assert not conn.execute("SELECT 1 FROM turn_links").fetchone()
            assert conn.execute("SELECT turn_id FROM evidence").fetchone()[0] == ""
            assert dict(conn.execute("SELECT memory_id,uid FROM memory_sources")) == {
                1: "raw",
                2: "legacy:aged-out",
            }
            assert dict(conn.execute("SELECT id,state FROM jobs")) == {
                1: "pending",
                2: "failed",
                3: "failed",
            }
            assert dict(conn.execute("SELECT category,total FROM failure_counts")) == {
                "LegacyFailure": 1,
                "Interrupted": 1,
            }
            assert not conn.execute(
                "SELECT 1 FROM jobs WHERE error LIKE '%private%'"
            ).fetchone()
            assert not conn.execute("PRAGMA foreign_key_check").fetchall()

        await db.read(verify)
    finally:
        await db.close()


async def test_pre_scope_pending_window_cannot_inherit_a_broader_default(tmp_path):
    """An upgrade must preserve stored grants, constrain old queues and skip unknown windows."""
    old = Database(tmp_path)
    cfg = {**DEFAULTS, "default_scope": "user", "instant_llm": True}
    await old.open()
    try:

        def seed(c):
            save(c, scope="persona_user")
            save(c, note="我喜欢喝绿茶", key="secret", scope="session")
            assert queue.capture(c, ME, "later", "本周开始学习木雕", NOW, cfg)
            assert queue.capture(
                c,
                replace(ME, conversation_id=""),
                "missing",
                "今天计划去散步",
                NOW,
                cfg,
            )
            return [
                tuple(row) for row in c.execute("SELECT * FROM memories ORDER BY id")
            ]

        before = await old.write(seed)
    finally:
        await old.close()
    c = sqlite3.connect(old.path)
    try:
        c.executescript(
            "DROP TABLE persona_bindings; DROP INDEX evidence_persona;"
            "ALTER TABLE evidence DROP COLUMN capture_scope; PRAGMA user_version=6;"
        )
    finally:
        c.close()
    new = Database(tmp_path)
    await new.open()
    try:

        def verify(c):
            assert [
                tuple(row) for row in c.execute("SELECT * FROM memories ORDER BY id")
            ] == before
            now = time.time() + 1
            valid = queue.claim(c, extraction=True, config=cfg, now=now)
            [message] = valid["messages"]
            assert message.capture_scope == "session" and message.key == "later"
            assert queue.claim(c, extraction=True, config=cfg, now=now) is None
            [failed] = c.execute("SELECT id,error FROM jobs WHERE state='failed'")
            assert failed["error"] == "UnconfirmedWindow"
            with pytest.raises(ValueError):
                queue.retry(c, failed["id"], cfg)
            assert queue.pending_count(c) == 1
            assert list(c.execute("PRAGMA foreign_key_check")) == []

        await new.write(verify)
        assert len(list(tmp_path.glob("before-v6-*.sqlite3"))) == 1
    finally:
        await new.close()


async def test_migration_rollback_and_backup_before_revision_change(
    tmp_path, monkeypatch
):
    db = Database(tmp_path)
    c = sqlite3.connect(db.path)
    c.executescript(BASE)
    c.execute("PRAGMA user_version=1")
    c.execute("INSERT INTO pauses VALUES ('account',123)")
    c.commit()
    c.close()
    import yun.recall.schema as schema

    real = schema.install

    def interrupted(conn):
        real(conn)
        raise RuntimeError("interrupted")

    try:
        with monkeypatch.context() as patch:
            patch.setattr(schema, "install", interrupted)
            with pytest.raises(RuntimeError, match="interrupted"):
                await db.open()
        assert list(tmp_path.glob("before-v1-*.sqlite3"))
        c = sqlite3.connect(db.path)
        assert c.execute("PRAGMA user_version").fetchone()[0] == 1
        assert not c.execute(
            "SELECT name FROM sqlite_master WHERE name='usage'"
        ).fetchall()
        c.close()
        await db.open()
        assert (
            await db.read(lambda c: c.execute("SELECT at FROM pauses").fetchone()[0])
            == 123
        )
    finally:
        await db.close()
