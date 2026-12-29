"""Integration query boundaries against real SQLite lifecycle and source rows."""

import time
from dataclasses import replace
from types import SimpleNamespace

import pytest

from yun.access import Access, Identity
from yun.config import DEFAULTS
from yun.ledger import Ledger
from yun.plugin_query import Filters, read_page
from yun.records import erase, remember, source
from yun.write import Draft


async def test_followup_rechecks_withdrawal_committed_while_read_returns(
    db, monkeypatch
):
    ledger = Ledger(None, db, lambda: None)
    read = db.read

    async def stale_snapshot(fn):
        snapshot = await read(fn)
        monkeypatch.setattr(db, "read", read)
        ledger.withdraw("request")
        await ledger.flush()
        return snapshot

    monkeypatch.setattr(db, "read", stale_snapshot)
    assert not await ledger.current("confirmation", "request")
    restarted = Ledger(None, db, lambda: None)
    assert not await restarted.current("confirmation", "request")
    assert await restarted.current("confirmation", "unrelated")


async def test_exact_source_and_dynamic_lifecycle_precede_keyset_pagination(
    db, monkeypatch
):
    now = int(time.time()) - 10
    who = Identity(
        "test", "demo", "self", "rain", "u1", "", "c1", "demo:FriendMessage:u1"
    )
    other = replace(who, user_id="u2", source_session_id="demo:FriendMessage:u2")
    access = Access(who, DEFAULTS, target={"user_id": who.user_id})
    service = SimpleNamespace(
        db=db, config=DEFAULTS, ledger=Ledger(None, db, lambda: None)
    )

    def add(c, owner, body, age=1):
        at = now - age * 86400
        item = source(c, owner, body, body, at, processed=True)
        assert item is not None
        draft = Draft(
            body,
            "plan",
            (item.id,),
            event_at=now + 86400,
            plan_status="pending",
            model_reviewed=True,
            target_time=("day", "Asia/Shanghai"),
        )
        return remember(c, owner, draft, DEFAULTS, now=at)

    def setup(c):
        first = add(c, who, "计划给朋友制作相框")
        second = add(c, who, "准备周六去爬山")
        age = int(DEFAULTS.get("half_plan") or 30) * 4
        sleeping = add(c, who, "打算补习外语", age)
        add(c, other, "计划写一篇日记")
        return first, second, sleeping

    first, second, sleeping = await db.write(setup)
    options = {
        "kinds": ["plan"],
        "subjects": ["self"],
        "plan_status": "pending",
        "event_at": {"start": now + 86400, "end": now + 86401},
        "include_timing": True,
    }
    spec = Filters.parse(options)
    head, cursor = await read_page(service, access, spec, "a", 1)
    assert cursor and [r.item["id"] for r in head] == [second]
    assert head[0].item["target_time"] == {
        "at": now + 86400,
        "precision": "day",
        "timezone": "Asia/Shanghai",
    }
    await db.write(lambda c: add(c, who, "决定报名绘画课"))
    tail, end = await read_page(service, access, spec, "a", 1, cursor)
    assert not end and [r.item["id"] for r in tail] == [first]
    here = Filters.parse(
        {**options, "include_dormant": True, "ids": [first, second, sleeping]}
    )
    all_rows, _ = await read_page(service, access, here, "b", 5)
    assert [r.item["id"] for r in all_rows] == [sleeping, second, first]
    weekend = await db.write(lambda c: add(c, who, "计划下周末上午十点去看展"))
    [period], _ = await read_page(
        service, access, Filters.parse(options | {"ids": [weekend]}), "weekend", 1
    )
    assert (
        period.item["target_time"] is None
        and period.item["time_precision"] == "unknown"
    )
    assert period.item["event_at"] == now + 86400
    await db.write(lambda c: erase(c, [weekend]))
    for restriction in [
        {"kinds": ["profile"]},
        {"plan_status": ["completed", "cancelled"]},
        {"subjects": ["reported"]},
        {"event_at": {"end": now + 86400}},
    ]:
        items, _ = await read_page(
            service, access, Filters.parse(options | restriction), "c", 5
        )
        assert not items

    # If a WebChat source cannot be confirmed, the next eligible row must
    # still fill this page. A stale turn must not suppress unrelated records.
    async def unavailable(*args, **kwargs):
        return {}

    monkeypatch.setattr("yun.ledger.history_status", unavailable)
    await db.write(
        lambda c: (
            c.execute(
                "INSERT INTO turn_links(uid,history_id,origin_hash) SELECT uid,41,'test' FROM memory_sources WHERE memory_id=?",
                (second,),
            ).rowcount
        )
    )
    service.ledger.enabled = True
    visible, more = await read_page(
        service, access, Filters.parse({"ids": [first, second]}), "d", 1
    )
    assert [r.item["id"] for r in visible] == [first] and more is None
    await db.write(lambda c: erase(c, [first]))
    assert not await db.read(
        lambda c: c.execute(
            "SELECT 1 FROM memory_targets WHERE memory_id=?", (first,)
        ).fetchone()
    )


def test_reject_ambiguous_plugin_filters():
    for filters in [
        {"ids": [True]},
        {"ids": []},
        {"kinds": ["typo"]},
        {"event_at": {"start": 9, "end": 9}},
        {"event_at": {"start": float("nan")}},
        {"include_dormant": 1},
        {"scope": "bot"},
        {"plan_status": "scheduled"},
    ]:
        with pytest.raises(ValueError):
            Filters.parse(filters)


async def test_recreated_verified_link_changes_reference_signature(db):
    who = Identity(
        "test", "demo", "bot", "rain", "u1", "", "c", "demo:FriendMessage:u1"
    )
    linked = Identity(
        "other",
        "other-adapter",
        "other-bot",
        "rain",
        "u2",
        "",
        "d",
        "other-adapter:FriendMessage:u2",
    )

    def setup(c):
        for identity in (who, linked):
            c.execute(
                "INSERT INTO profiles(owner_id,persona_id,binding,platform_id,adapter_id,bot_id,user_id) VALUES(?,?,?,?,?,?,?)",
                (
                    identity.owner,
                    identity.persona_id,
                    "verified-link",
                    identity.platform_id,
                    identity.adapter_id,
                    identity.bot_id,
                    identity.user_id,
                ),
            )
        now = time.time() - 10
        row = source(c, linked, "link", "我完成了拼图", now, processed=True)
        assert row
        return remember(
            c,
            linked,
            Draft("我完成了拼图", "episode", (row.id,)),
            DEFAULTS,
            scope="default",
            now=now,
        )

    mid = await db.write(setup)
    service = SimpleNamespace(
        db=db, config=DEFAULTS, ledger=Ledger(None, db, lambda: None)
    )
    access = Access(
        who,
        DEFAULTS,
        target={"user_id": who.user_id},
        same_user_only=True,
        same_user_sessions=True,
        linked=[linked],
    )
    spec = Filters.parse({"ids": [mid]})
    first, _ = await read_page(service, access, spec, "link", 2)
    assert len(first) == 1

    def change(c):
        c.execute(
            "UPDATE profiles SET binding='' WHERE owner_id=? AND persona_id=?",
            (who.owner, who.persona_id),
        )
        c.execute(
            "UPDATE profiles SET binding='verified-link' WHERE owner_id=? AND persona_id=?",
            (who.owner, who.persona_id),
        )

    await db.write(change)
    second, _ = await read_page(service, access, spec, "link", 2)
    assert len(second) == 1 and second[0].signature != first[0].signature
