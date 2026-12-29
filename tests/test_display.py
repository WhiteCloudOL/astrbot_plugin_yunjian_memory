"""Check that dashboard metadata cannot change the owner or enlarge deletion scope."""

import asyncio
import time
from dataclasses import replace
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from yun import queue
from yun.access import Access, Identity
from yun.admin import forms as f
from yun.admin import library
from yun.config import DEFAULTS
from yun.qq import QQDirectory

QQ = Identity(
    "aiocqhttp",
    "one",
    "87654321@default",
    "mori",
    "12345678",
    "23456789",
    "cid",
    "one:GroupMessage:23456789",
)
ADMIN = Access(QQ, DEFAULTS, admin=True)


async def test_scoped_names_singleflight_and_failed_lookups_do_not_rewrite_ids(db):
    other = replace(
        QQ, group_id="87654321", source_session_id="one:GroupMessage:87654321"
    )
    private = replace(QQ, group_id="", source_session_id="one:FriendMessage:12345678")
    unknown = replace(QQ, user_id="13579135")
    for who in (QQ, other, private):
        assert await db.write(
            lambda c, who=who: queue.capture(
                c, who, "1", "一条合成记录", time.time(), DEFAULTS
            )
        )
    calls = []
    running = peak = 0

    async def request(action, **params):
        nonlocal running, peak
        running += 1
        peak = max(peak, running)
        calls.append((action, params))
        try:
            await asyncio.sleep(0.35)
            if action == "get_group_info":
                return {"group_id": params["group_id"], "group_name": "花园"}
            if action == "get_stranger_info":
                return {"user_id": 12345678, "nickname": "星星"}
            if params["group_id"] == 87654321:
                return {"user_id": 44444444, "card": "错误的名片"}
            return {"user_id": 12345678, "card": "云朵", "nickname": "星星"}
        finally:
            running -= 1

    platform = SimpleNamespace(
        meta=lambda: SimpleNamespace(id="one", name="aiocqhttp"),
        get_client=lambda: SimpleNamespace(call_action=request),
    )
    qq = QQDirectory(SimpleNamespace(get_platform_inst=lambda _: platform))
    targets = [QQ, other, private, unknown]
    with pytest.raises(PermissionError):
        await qq.display(db, Access(QQ, DEFAULTS), targets)
    assert calls == []
    actual = await asyncio.gather(*(qq.display(db, ADMIN, targets) for _ in range(3)))
    assert (
        actual
        == [
            [
                {"user": "云朵", "group": "花园"},
                {"user": "", "group": "花园"},
                {"user": "星星", "group": ""},
                {},
            ]
        ]
        * 3
    )
    assert len(calls) == 5 and 1 <= peak <= 2
    assert all(p["self_id"] == 87654321 for _, p in calls)
    qq.observe(QQ, "花园管理员", "新的群名")
    again = await qq.display(db, ADMIN, targets)
    assert again[0] == {"user": "花园管理员", "group": "新的群名"}
    assert again[1:] == actual[0][1:] and len(calls) == 5
    assert await db.read(
        lambda c: [
            tuple(r)
            for r in c.execute("SELECT user_id,group_id FROM evidence ORDER BY id")
        ]
    ) == [(p.user_id, p.group_id) for p in targets[:3]]
    qq.clear()
    qq.observe(QQ, "改名后", "春天")
    assert await qq.display(db, ADMIN, [QQ]) == [{"user": "改名后", "group": "春天"}]


async def test_group_directory_is_bounded_out_of_band_and_bot_scoped():
    requested, resume, returned = asyncio.Event(), asyncio.Event(), asyncio.Event()
    calls = []

    async def request(action, **params):
        calls.append((action, params))
        requested.set()
        await resume.wait()
        returned.set()
        return [
            {"group_id": int(QQ.group_id), "group_name": "旧名"},
            {"group_id": 987654, "group_name": "美术馆"},
            {"self_id": 999999, "group_id": 222222, "group_name": "其他账号"},
        ]

    platform = SimpleNamespace(
        meta=lambda: SimpleNamespace(id=QQ.adapter_id, name="aiocqhttp"),
        get_client=lambda: SimpleNamespace(call_action=request),
    )
    qq = QQDirectory(SimpleNamespace(get_platform_inst=lambda _: platform))
    for _ in range(50):
        qq.warm(QQ.adapter_id, QQ.bot_id)
    await asyncio.wait_for(requested.wait(), 2)
    assert not qq.group_names(QQ)
    qq.observe(QQ, "", "天文社")
    resume.set()
    await asyncio.wait_for(returned.wait(), 2)
    assert qq.group_names(QQ) == {QQ.group_id: "天文社", "987654": "美术馆"}
    assert not qq.group_names(replace(QQ, bot_id="12345678@default"))
    assert not qq.group_names(replace(QQ, adapter_id="another"))
    await asyncio.sleep(0)
    qq.warm(QQ.adapter_id, QQ.bot_id)
    await asyncio.sleep(0)
    assert calls == [("get_group_list", {"self_id": 87654321})]
    qq.clear()
    requested.clear()
    resume.clear()
    qq.warm(QQ.adapter_id, QQ.bot_id)
    await asyncio.wait_for(requested.wait(), 2)
    await qq.stop()
    assert not qq.group_names(QQ)


async def test_retired_onebot_login_cannot_supply_group_or_member_labels():
    account = QQ.bot_id.partition("@")[0]
    roster = {account: object()}

    async def request(action, **params):
        roster.clear()
        roster["99999999"] = object()
        if action == "get_group_list":
            return [{"group_id": int(QQ.group_id), "group_name": "旧连接"}]
        return {"user_id": int(QQ.user_id), "card": "过期名片"}

    platform = SimpleNamespace(
        meta=lambda: SimpleNamespace(id=QQ.adapter_id, name="aiocqhttp"),
        get_client=lambda: SimpleNamespace(call_action=request),
        bot=SimpleNamespace(_wsr_api_clients=roster),
    )
    qq = QQDirectory(SimpleNamespace(get_platform_inst=lambda _: platform))
    qq.warm(QQ.adapter_id, QQ.bot_id)
    await asyncio.gather(*qq._loading.values())
    assert "99999999" in roster and not qq.group_names(QQ)
    roster.clear()
    roster[account] = object()
    assert not await qq._lookup(
        (QQ.adapter_id, QQ.bot_id, QQ.group_id, QQ.user_id), ADMIN
    )
    assert "99999999" in roster


async def test_cleanup_options_cover_pending_rows_and_profiles_with_keyset_filters(db):
    def seed(conn):
        for i in range(65):
            who = replace(QQ, user_id=str(20000000 + i))
            assert queue.capture(
                conn, who, str(i), "合成的待处理原文", time.time(), DEFAULTS
            )
        conn.execute(
            "INSERT INTO profiles(owner_id,persona_id,platform_id,adapter_id,bot_id,user_id) VALUES ('test','archived','test','old','other','archived-only')"
        )

    await db.write(seed)

    def choices(**params):
        return db.read(
            lambda c: library.purge_options(c, ADMIN, f.PurgeOptions(**params))
        )

    first = await choices(field="user_id")
    assert first["more"] and len(first["items"]) == 60
    second = await choices(field="user_id", after=first["items"][-1]["value"])
    assert not second["more"] and len(second["items"]) == 6
    assert second["items"][-1] == {"value": "archived-only"}
    assert await choices(
        field="user_id",
        filters={"source_session_id": QQ.source_session_id},
        q="archived",
    ) == {"items": [], "more": False}
    assert await choices(field="user_id", q="%") == {"items": [], "more": False}
    assert [
        r["value"]
        for r in (
            await choices(field="source_session_id", filters={"user_id": "20000030"})
        )["items"]
    ] == [QQ.source_session_id]
    preview = await db.write(
        lambda c: library.purge(c, ADMIN, f.Purge(user_id="20000030"))
    )
    assert preview["count"] == 0 and preview["evidence_count"] == 1
    assert await db.read(queue.pending_count) == 65
    with pytest.raises(ValidationError):
        f.PurgeOptions.model_validate({"field": "text"})
    with pytest.raises(ValidationError):
        f.PurgeOptions.model_validate({"field": "user_id", "filters": {"text": "x"}})
