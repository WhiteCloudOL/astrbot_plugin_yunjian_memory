"""Exercise destructive actions against the actual source graph and worker queue."""

import time
from dataclasses import replace

import pytest

from yun import queue
from yun.access import Access, Identity
from yun.admin import forms, library, people
from yun.backup import Backups
from yun.config import DEFAULTS
from yun.records import erase, remember, source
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
        assert queue.commit_batch(c, old, local_extract(old["messages"]), config) == 0
        queue.tick(c, config, time.time() + 90000)
        fresh = queue.claim(c, extraction=True, now=time.time() + 90001)
        assert fresh and [r.text for r in fresh["messages"]] == ["我喜欢吃苹果"]
        assert (
            queue.commit_batch(c, fresh, local_extract(fresh["messages"]), config) == 1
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
