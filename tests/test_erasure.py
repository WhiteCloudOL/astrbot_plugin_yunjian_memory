"""Exercise destructive actions against the actual source graph and worker queue."""

import sqlite3
import time
from contextlib import closing
from dataclasses import asdict, replace

import pytest

from yun import queue
from yun.access import Access, Identity
from yun.admin import forms, library, people
from yun.backup import Backups, _hash
from yun.config import DEFAULTS
from yun.ledger import revoke
from yun.maintenance import prune_retained_data
from yun.origin import HostTurn
from yun.records import erase, remember, source
from yun.schema import VERSION
from yun.write import Draft, local_extract

ME = Identity("qq", "instance", "bot", "rain", "1", "", "c1", "origin")
NOW = int(time.time()) - 600


def _fact(c, who, text, number=1, config=DEFAULTS):
    msg = source(c, who, str(number), text, NOW + number, processed=True)
    assert msg
    return remember(c, who, local_extract([msg])[0], config, now=NOW + number)


async def test_deleted_fact_cannot_remove_unrelated_sources_via_summary_or_restore(db):
    def capture(c):
        items, refs = [], []
        for i, text in enumerate(("我认识了小明", "我报名了绘画课", "我喜欢喝果汁")):
            src = source(c, ME, str(i), text, NOW + i, processed=True)
            refs.append(src.id)
            items.append(
                remember(
                    c, ME, Draft(text, "episode", (src.id,)), DEFAULTS, now=NOW + i
                )
            )
        remember(
            c,
            ME,
            Draft("我认识小明，还报了绘画课", "summary", tuple(refs)),
            DEFAULTS,
            now=NOW + 4,
        )
        return items, refs

    def remaining(c):
        return (
            [r[0] for r in c.execute("SELECT id FROM memories ORDER BY id")],
            [r[0] for r in c.execute("SELECT id FROM evidence ORDER BY id")],
        )

    backups = Backups(db, DEFAULTS)
    items, refs = await db.write(capture)
    backup = await backups.create()
    assert await db.write(lambda c: erase(c, items[:1], refs[:1])) == 2
    assert await db.read(remaining) == (items[1:], refs[1:])
    await backups.restore(backup)
    assert await db.read(remaining) == (items[1:], refs[1:])


async def test_restore_refuses_foreign_formats_without_mutating_the_live_store(db):
    backups = Backups(db, DEFAULTS)
    item = await db.write(lambda c: _fact(c, ME, "我喜欢喝咖啡"))
    snapshot = backups.folder / await backups.create()
    with closing(sqlite3.connect(snapshot)) as conn:
        conn.execute(f"PRAGMA user_version={VERSION - 1}")
    digest = _hash(snapshot)
    old = snapshot.rename(
        snapshot.with_name(snapshot.name.rsplit("-", 1)[0] + f"-{digest}.sqlite3")
    )
    assert await db.write(lambda c: erase(c, [item])) == 1
    with pytest.raises(ValueError, match="架构版本"):
        await backups.restore(old.name)
    assert _hash(old) == digest
    assert not await db.read(lambda c: c.execute("SELECT 1 FROM memories").fetchone())


@pytest.mark.parametrize("correct", [False, True])
async def test_derived_notes_follow_facts_after_source_retention(db, correct):
    """Short-lived evidence IDs cannot be required to retire a stale summary."""
    config = {**DEFAULTS, "evidence_days": 1}
    backups = Backups(db, config)

    def seed(c):
        old = _fact(c, ME, "我喜欢喝果汁", number=1)
        other = _fact(c, ME, "我喜欢吃苹果", number=2)
        refs = tuple(r[0] for r in c.execute("SELECT id FROM evidence ORDER BY id"))
        for window in (False, True):
            draft = Draft(
                "聊到果汁和苹果",
                "summary",
                () if window else refs,
                window_ids=refs if window else (),
                subject="context",
                model_reviewed=True,
            )
            remember(
                c, ME, draft, config, source_kind="window" if window else "summary"
            )
        return old, other

    old, other = await db.write(seed)
    snapshot = await backups.create()

    def retire(c):
        prune_retained_data(c, NOW + 86500, config)
        assert not c.execute("SELECT 1 FROM evidence").fetchone()
        if correct:
            _fact(c, ME, "我现在改喝咖啡", number=3)
            assert [
                r[0]
                for r in c.execute("SELECT state FROM memories WHERE kind='summary'")
            ] == ["superseded", "superseded"]
        else:
            assert erase(c, [old]) == 3
        assert c.execute("SELECT 1 FROM memories WHERE id=?", (other,)).fetchone()

    await db.write(retire)
    if not correct:
        await backups.restore(snapshot)
        assert await db.read(
            lambda c: [r[0] for r in c.execute("SELECT id FROM memories")]
        ) == [other]


async def test_erasing_last_claim_releases_only_unused_host_links(db):
    def verify(c):
        who = replace(ME, platform_id="aiocqhttp", bot_id="123@host", user_id="301")
        linked = source(
            c, ME, "w", "我会做甜品", NOW, link=HostTurn(1, "w", "hash"), processed=True
        )
        shared = source(c, who, "42", "我喝茶，也吃甜品", NOW, processed=True)
        ids = [
            remember(c, owner, Draft(text, "episode", (msg.id,)), DEFAULTS, now=NOW)
            for owner, msg, text in (
                (ME, linked, "会做甜品"),
                (who, shared, "喝茶"),
                (who, shared, "吃甜品"),
            )
        ]
        assert erase(c, ids[:2]) == 2
        assert not c.execute("SELECT 1 FROM turn_links").fetchone()
        assert c.execute("SELECT 1 FROM onebot_links").fetchone()
        assert not c.execute("SELECT 1 FROM evidence").fetchone()
        assert erase(c, ids[2:]) == 1
        assert not c.execute("SELECT 1 FROM onebot_links").fetchone()

    await db.write(verify)


async def test_editing_a_summary_does_not_retire_an_independent_overlapping_scene(db):
    def verify(c):
        refs = [
            source(c, ME, str(i), text, NOW + i, processed=True).id
            for i, text in enumerate(
                ("我报名了画展", "和小何逛画展后喝茶", "茶馆的茶很好喝")
            )
        ]
        scenes = [
            remember(
                c,
                ME,
                Draft(text, "summary", tuple(ids)),
                DEFAULTS,
                source_kind="summary",
            )
            for text, ids in (
                ("报名后和小何去了画展", refs[:2]),
                ("和小何喝茶，觉得茶馆不错", refs[1:]),
            )
        ]
        change = forms.Save(
            identity=forms.Origin(**asdict(ME)),
            id=scenes[0],
            revision=1,
            kind="summary",
            text="报名后和小何一起去了画展",
        )
        library.save(c, Access(ME, DEFAULTS, admin=True), change, DEFAULTS)
        assert (
            c.execute("SELECT state FROM memories WHERE id=?", (scenes[1],)).fetchone()[
                0
            ]
            == "active"
        )

    await db.write(verify)


@pytest.mark.parametrize("expired", [False, True])
async def test_withdrawn_summary_sources_also_retire_edits_after_retention(db, expired):
    def verify(c):
        cfg = {**DEFAULTS, "evidence_days": 1}
        refs = [
            source(c, ME, str(i), text, NOW + i, processed=True).id
            for i, text in enumerate(("我去看展了", "和小何喝茶"))
        ]
        key = c.execute("SELECT uid FROM evidence WHERE id=?", (refs[0],)).fetchone()[0]
        sibling = remember(c, ME, Draft("和小何喝茶", "episode", (refs[1],)), cfg)
        original = remember(
            c,
            ME,
            Draft("看展和喝茶", "summary", tuple(refs)),
            cfg,
            source_kind="summary",
        )
        change = forms.Save(
            identity=forms.Origin(**asdict(ME)),
            id=original,
            revision=1,
            kind="summary",
            text="看展后和小何一起喝茶",
        )
        library.save(c, Access(ME, cfg, admin=True), change, cfg)
        if expired:
            prune_retained_data(c, time.time() + 86405, cfg)
        assert revoke(c, [key]) == 2
        assert [r[0] for r in c.execute("SELECT id FROM memories")] == [sibling]

    await db.write(verify)


async def test_merging_facts_retires_derivatives_of_every_selected_fact(db):
    def verify(c):
        refs = [
            source(c, ME, str(i), text, NOW + i, processed=True).id
            for i, text in enumerate(("报名了画展", "准备坐地铁", "买了车票"))
        ]
        ids = [
            remember(c, ME, Draft(text, "episode", (eid,)), DEFAULTS)
            for text, eid in zip(("报名了画展", "准备坐地铁"), refs[:2], strict=True)
        ]
        remember(
            c,
            ME,
            Draft("准备坐地铁去买票", "summary", tuple(refs[1:])),
            DEFAULTS,
            source_kind="summary",
        )
        merge = forms.Batch(
            action="merge", ids=ids, text="报名画展后计划步行前往", confirm=True
        )
        library.batch(c, Access(ME, DEFAULTS, admin=True), merge, DEFAULTS)
        assert [
            r[0] for r in c.execute("SELECT text FROM memories WHERE state='active'")
        ] == [merge.text]

    await db.write(verify)


async def test_late_historic_versions_erased_as_one_family(db):
    def apply(c):
        current = _fact(c, ME, "我现在改喝咖啡", number=3)
        _fact(c, ME, "我以前改喝奶茶", number=1)
        assert (
            c.execute("SELECT count(DISTINCT family) FROM memories").fetchone()[0] == 1
        )
        assert erase(c, [current]) == 2
        assert not c.execute("SELECT * FROM evidence").fetchone()

    await db.write(apply)


async def test_partial_batch_cancellation_reschedules_the_unaffected_message(db):
    config = {**DEFAULTS, "batch_messages": 2}

    def revoke(c):
        for i, text in enumerate(("我喜欢喝奶茶", "我喜欢吃苹果")):
            assert queue.capture(c, ME, str(i), text, NOW + i, config)
        old = queue.claim(c, extraction=True, now=NOW + 5)
        erase(c, [], [old["messages"][0].id])
        assert (
            queue.commit_batch(
                c,
                old,
                [
                    replace(d, model_reviewed=True)
                    for d in local_extract(old["messages"])
                ],
                config,
            )
            == 0
        )
        queue.tick(c, config, time.time() + 90000)
        fresh = queue.claim(c, extraction=True, now=time.time() + 90001)
        assert fresh and [r.text for r in fresh["messages"]] == ["我喜欢吃苹果"]
        assert (
            queue.commit_batch(
                c,
                fresh,
                [
                    replace(d, model_reviewed=True)
                    for d in local_extract(fresh["messages"])
                ],
                config,
            )
            == 1
        )
        assert c.execute("SELECT text FROM memories").fetchone()[0] == "我喜欢吃苹果"

    await db.write(revoke)


async def test_new_isolation_does_not_merge_into_an_inaccessible_origin(db):
    isolated = {**DEFAULTS, "isolated_sessions": [ME.source_session_id]}
    other = replace(ME, source_session_id="new", conversation_id="c2")

    def write(c):
        old = _fact(c, ME, "我喜欢喝奶茶")
        current = _fact(c, other, "我喜欢喝奶茶", config=isolated)
        assert old != current
        assert Access(other, isolated).allows(
            c.execute("SELECT * FROM memories WHERE id=?", (current,)).fetchone()
        )

    await db.write(write)


async def test_dashboard_omitted_scope_is_neutral_on_create_and_edit(
    db,
):
    admin = Access(ME, DEFAULTS, admin=True)

    def exercise(c):
        narrow = {**DEFAULTS, "default_scope": "session"}
        broad = {**DEFAULTS, "default_scope": "user"}
        note = forms.Save(identity=forms.Origin(**asdict(ME)), text="周末练书法")
        original = library.save(c, admin, note, narrow)["memory"]
        assert original["scope"] == "default"
        edit = note.model_copy(
            update={
                "id": original["id"],
                "revision": original["revision"],
                "text": "周日练书法",
            }
        )
        revised = library.save(c, admin, edit, broad)["memory"]
        assert revised["scope"] == "default"
        assert {row[0] for row in c.execute("SELECT scope FROM memories")} == {
            "default"
        }
        with pytest.raises(ValueError, match="确认"):
            library.save(c, admin, note.model_copy(update={"scope": "user"}), broad)

    await db.write(exercise)


async def test_pending_only_purge_revalidates_the_preview_and_rejects_identity_switch(
    db,
):
    admin = Access(ME, DEFAULTS, admin=True)
    preview = forms.Purge(user_id="1")
    assert await db.write(
        lambda c: queue.capture(c, ME, "a", "我喜欢吃苹果", NOW, DEFAULTS)
    )
    result = await db.write(lambda c: library.purge(c, admin, preview), changed=False)
    assert result["count"] == 0 and result["evidence_count"] == 1
    confirm = forms.Purge(user_id="1", confirm=True, **result)
    assert await db.write(
        lambda c: queue.capture(c, ME, "b", "我喜欢喝奶茶", NOW, DEFAULTS)
    )
    with pytest.raises(ValueError, match="重新预览"):
        await db.write(lambda c: library.purge(c, admin, confirm))
    with pytest.raises(PermissionError):
        await db.write(lambda c: library.purge(c, Access(ME, DEFAULTS), preview))
    assert (
        await db.read(
            lambda c: c.execute("SELECT count(*) FROM evidence").fetchone()[0]
        )
        == 2
    )


async def test_graph_keeps_same_named_contacts_in_separate_origin_domains(db):
    admin = Access(ME, DEFAULTS, admin=True)

    def draw(c):
        for who in (ME, replace(ME, user_id="2")):
            msg = source(c, who, "1", "我和小林一起去钓鱼", NOW, processed=True)
            draft = Draft(
                msg.text, "episode", (msg.id,), entities=(("小林", "person", "同伴"),)
            )
            remember(c, who, draft, DEFAULTS, now=NOW)
        graph = people.graph(c, admin, forms.Graph(), db.fts)
        ids = [n["id"] for n in graph["nodes"] if n["label"] == "小林"]
        assert len(set(ids)) == 2
        for key in ids:
            local = people.graph(c, admin, forms.Graph(focus=key), db.fts)
            assert len([n for n in local["nodes"] if n["id"].startswith("p:")]) == 1

    await db.write(draw)
