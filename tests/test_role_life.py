"""Independent role ownership, revision receipts, and cross-session boundaries."""

import asyncio
import time
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from yun import role_life
from yun.access import Access, Identity, digest
from yun.backup import Backups
from yun.config import DEFAULTS
from yun.db import Database
from yun.personas import Directory, catalog
from yun.recall.text import count_tokens
from yun.records import remember, source
from yun.write import Draft

CALLER = "astrbot_plugin_yunqi"
NOW = int(time.time()) - 600
WHO = Identity(
    "test", "demo", "account", "rain", "u1", "", "chat", "demo:FriendMessage:u1"
)


async def fixture(db):
    record = SimpleNamespace(id=7, created_at=datetime.now(UTC), persona_id="rain")
    adapter = SimpleNamespace(
        meta=lambda: SimpleNamespace(id="demo", name="test"),
        status="running",
        bot_self_id="account",
    )
    context = SimpleNamespace(
        persona_manager=SimpleNamespace(personas=[record]),
        get_platform_inst=lambda key: adapter if key == "demo" else None,
    )
    mem = SimpleNamespace(
        context=context,
        ready=True,
        _bindings_dirty=False,
        config=DEFAULTS.copy(),
    )
    mem.directory = await db.write(lambda c: Directory.load(c, catalog(context)))
    role = role_life.parse_role(
        {
            "persona_name": "rain",
            "persona_key": "row:"
            + role_life.payload_digest("7", record.created_at.isoformat()),
            "source_world": "synth-role",
            "scope": "persona",
        }
    )
    fact = role_life.parse_fact(
        {
            "source_id": "a" * 64,
            "revision": 1,
            "kind": "event",
            "visibility": "character",
            "occurred_at": NOW,
            "start_at": NOW - 120,
            "end_at": NOW,
            "timezone": "Asia/Shanghai",
            "title": "完成玻璃杯的打磨",
            "summary": "我整理了边缘并把成品放进展示柜。",
            "location": "工作室",
        }
    )
    return record, adapter, mem, role, fact


async def test_role_context_distinguishes_check_ins_tasks_and_other_people(tmp_path):
    db = Database(tmp_path)
    await db.open()
    try:
        _, _, mem, role, fact = await fixture(db)
        owner = role_life.verify_role(mem, role)
        access = Access(WHO, mem.config)
        await db.write(lambda c: role_life.write(c, mem, CALLER, role, fact, owner))

        async def recall(query):
            return await db.read(
                lambda c: role_life.context(c, mem, access, query, 1200)
            )

        assert "玻璃杯" in await recall("你最近都忙什么呢？")
        assert "玻璃杯" in await recall("最近你都干了啥？")
        assert "玻璃杯" in await recall("rain，你最近都做了什么？")
        assert "玻璃杯" in await recall("rain最近忙什么呢？")
        assert "玻璃杯" in await recall("rain的玻璃杯怎么样了？")
        assert "玻璃杯" in await recall("你是怎么打磨玻璃杯的？")
        assert "玻璃杯" in await recall("上回的玻璃杯后来怎么样了？")
        for question in (
            "这个群里有人提过玻璃杯吗？",
            "小夏把玻璃杯放进展示柜了吗？",
            "阿澈的玻璃杯怎么样了？",
            "rain，阿澈的玻璃杯怎么样了？",
            "rainy的玻璃杯怎么样了？",
            "你知道如何打磨玻璃杯吗？",
            "玻璃杯和陶瓷杯有什么区别？",
            "玻璃杯可以放进微波炉吗？",
        ):
            assert not await recall(question), question
        assert not await recall("你最近能帮我写代码吗？")
        assert not await recall("你知道他最近做了什么吗？")
        assert not await recall("群主做的玻璃杯怎么样？")
        assert not await recall("你最近看过什么电影？")
        assert not await recall("你的日记里有什么？")
        assert not await recall("你最近做了哪些作品？")
        assert not await recall("我做的玻璃杯你还记得吗？")
        assert not await recall("我的玻璃杯，你最近见过吗？")
        assert not await recall("我建议你下次试试打磨玻璃杯")
    finally:
        await db.close()


@pytest.fixture
async def timeline(db, monkeypatch):
    # The role has just passed midnight in Shanghai. The host is still on UTC.
    now = int(datetime(2025, 1, 16, 16, 15, tzinfo=UTC).timestamp())
    _, _, mem, role, template = await fixture(db)
    monkeypatch.setattr(role_life, "time", SimpleNamespace(time=lambda: now))
    owner = role_life.verify_role(mem, role)

    async def record(title, summary, *, age=0, kind="event", visibility="public"):
        at = now - age
        fact = role_life.parse_fact(
            template.model_dump()
            | {
                "source_id": role_life.payload_digest(summary),
                "title": title,
                "summary": summary,
                "kind": kind,
                "visibility": visibility,
                "occurred_at": at,
                "start_at": at - 30,
                "end_at": at,
            }
        )
        await db.write(lambda c: role_life.write(c, mem, CALLER, role, fact, owner))

    async def recall(query, *, who=WHO, budget=1800, start=None, **options):
        access = Access(who, mem.config, zone="UTC")
        return await db.read(
            lambda c: role_life.context(
                c, mem, access, query, budget, start=start, **options
            )
        )

    return record, recall, now


async def test_role_project_recall_requires_topic_and_preserves_dates(timeline):
    record, recall, now = timeline
    await record("青白釉杯子", "杯沿釉裂了。", age=86400)
    await record("青白釉杯子", "杯沿烧出一圈淡青。", visibility="character")
    await record("玻璃杯子", "后来按上次建议打磨了书架。")
    await record("生活日记", "我回顾了青白釉杯子的旧事。", kind="diary")
    query = "我上次建议你试的青白釉杯子，后来试了吗？"
    result = await recall(query)
    assert "一圈淡青" in result and "釉裂" in result
    assert "书架" not in result and "旧事" not in result
    assert "一圈淡青" in await recall("我上次建议你试试青白釉，后来你试过了吗？")
    assert "一圈淡青" not in await recall(query, who=replace(WHO, group_id="g"))
    assert not await recall("我上次建议你试的水彩，后来试了吗？")
    assert "旧事" in await recall("你的日记里记了青白釉杯子吗？")
    follow = "你昨天釉裂的青白釉杯子今天怎么样了？"
    result = await recall(follow)
    assert "釉裂" in result and "一圈淡青" in result
    assert "釉裂" not in await recall(follow, start=now - 300)
    for question in (
        "你今天是怎么过的？",
        "1月17日你都做了什么？",
        "What did you do today?",
    ):
        current = await recall(question)
        assert "一圈淡青" in current and "釉裂" not in current, question


async def test_role_habit_queries_sample_only_distinct_recent_local_activity_days(
    timeline,
):
    record, recall, _ = timeline
    await record("整理陶泥", "顺手泡了乌龙茶。")
    await record("整理陶泥", "再次泡了乌龙茶。", age=300)
    await record("整理陶泥", "昨天也泡了乌龙茶。", age=1800)
    await record("整理陶泥", "在窗口内泡了乌龙茶。", age=13 * 86400)
    await record("整理陶泥", "更早也泡了乌龙茶。", age=13 * 86400 + 1800)
    await record("乌龙茶", "我回顾了旧事。", kind="diary", age=2 * 86400)
    await record("乌龙茶", "我画了一幅画。", kind="work", age=3 * 86400)
    await record("生活作息", "这两周我经常做面包。")
    result = await recall("你这两周经常泡乌龙茶吗？")
    assert result.count(" event：") == 3
    assert "顺手" in result and "昨天" in result and "窗口内" in result
    assert "面包" not in result and "旧事" not in result and "一幅画" not in result
    today = await recall("你今天泡乌龙茶了吗？")
    assert "顺手" in today and "昨天" not in today
    yesterday = await recall("你昨天泡乌龙茶了吗？")
    assert "昨天" in yesterday and "顺手" not in yesterday
    assert await recall("那昨天呢？", recent=["你今天泡乌龙茶了吗？"]) == yesterday
    assert not await recall("那昨天呢？", recent=["我今天泡乌龙茶了吗？"])
    seen = frozenset(digest(line) for line in today.split("\n- ")[1:])
    continued = await recall("你泡乌龙茶了吗？", excluded=seen)
    assert "昨天" in continued and "顺手" not in continued
    assert not await recall("你这两周经常做什么？")
    assert not await recall("你最近的作息怎么样？")


async def test_role_output_never_cuts_off_the_actual_outcome(timeline):
    record, recall, _ = timeline
    await record("试烧陶瓷", "我准备试试青白釉，最后没有使用。")
    full = await recall("你试烧陶瓷的结果呢？")
    assert "最后没有使用" in full
    assert not await recall("你试烧陶瓷的结果呢？", budget=count_tokens(full) - 40)


async def test_role_revision_ownership_archive_restore_and_tombstone(tmp_path):
    db = Database(tmp_path)
    await db.open()
    record, adapter, mem, role, fact = await fixture(db)
    owner = role_life.verify_role(mem, role)

    async def write(value=fact, target=role, who=owner):
        return await db.write(
            lambda c: role_life.write(c, mem, CALLER, target, value, who)
        )

    async def recall(who=WHO):
        return await db.read(
            lambda c: role_life.context(
                c, mem, Access(who, mem.config), "你打磨的玻璃杯", 1200
            )
        )

    try:
        results = await asyncio.gather(*(write() for _ in range(16)))
        [created] = [r for r in results if r["disposition"] == "created"]
        receipt = created["receipt"]
        assert all(r["receipt"] == receipt and r["revision"] == 1 for r in results)
        assert await db.read(
            lambda c: tuple(
                c.execute(
                    "SELECT (SELECT count(*) FROM memories),(SELECT count(*) FROM evidence),(SELECT count(*) FROM role_life)"
                ).fetchone()
            )
        ) == (0, 0, 1)
        recalled = await recall()
        assert "玻璃杯" in recalled and "记忆仅供参考" in recalled
        assert not await recall(replace(WHO, group_id="g"))
        assert not await recall(replace(WHO, persona_id="other"))
        assert (await write(fact.model_copy(update={"summary": "我完成了其他内容。"})))[
            "status"
        ] == "conflict"
        update = fact.model_copy(
            update={
                "revision": 2,
                "visibility": "public",
                "summary": "我把玻璃杯放进展示柜。",
            }
        )
        assert (await write(update))["disposition"] == "updated"
        assert (await write())["status"] == "stale"
        assert "玻璃杯" in await recall(replace(WHO, group_id="g"))
        [item] = (await db.read(lambda c: role_life.listing(c)))["items"]
        assert (
            item["owner_kind"] == "role"
            and "user_id" not in item
            and item["subject"] == "assistant"
        )
        await db.write(
            lambda c: role_life.administer(
                c, receipt, 2, item["updated_at"], "restrict"
            )
        )
        assert not await recall(replace(WHO, group_id="g"))
        assert (await write(update.model_copy(update={"revision": 3})))[
            "disposition"
        ] == "updated"
        assert not await recall(replace(WHO, group_id="g"))

        # Host renames the existing record; the wire key and receipt survive.
        record.persona_id = "new-name"
        mem.directory = await db.write(
            lambda c: Directory.load(c, catalog(mem.context))
        )
        renamed = role.model_copy(update={"persona_name": "new-name"})
        assert role_life.verify_role(mem, renamed) == owner
        assert (await write(update.model_copy(update={"revision": 3}), renamed))[
            "receipt"
        ] == receipt
        await db.close()
        db = Database(tmp_path)
        await db.open()
        assert (await write(update.model_copy(update={"revision": 3}), renamed))[
            "disposition"
        ] == "duplicate"
        backups = Backups(db, mem.config)
        old = await backups.create()
        [item] = (await db.read(lambda c: role_life.listing(c)))["items"]
        await db.write(
            lambda c: role_life.administer(c, receipt, 3, item["updated_at"], "archive")
        )
        assert not await recall()
        assert not await db.read(
            lambda c: c.execute("SELECT 1 FROM role_life_terms").fetchone()
        )
        [item] = (await db.read(lambda c: role_life.listing(c)))["items"]
        await db.write(
            lambda c: role_life.administer(c, receipt, 3, item["updated_at"], "restore")
        )
        assert "玻璃杯" in await recall()
        # Same name rebuilt: no access and no new record using the historical key.
        record.created_at += timedelta(seconds=1)
        mem.directory = await db.write(
            lambda c: Directory.load(c, catalog(mem.context))
        )
        with pytest.raises(ValueError):
            role_life.verify_role(mem, renamed)
        result = await db.write(
            lambda c: role_life.revoke(c, CALLER, role, fact.source_id, 4)
        )
        assert result == {
            "status": "ok",
            "disposition": "revoked",
            "receipt": receipt,
            "revision": 4,
        }
        assert (
            await db.write(
                lambda c: role_life.revoke(c, CALLER, role, fact.source_id, 4)
            )
            == result
        )
        await backups.restore(old)
        assert not (await db.read(lambda c: role_life.listing(c)))["items"]
        assert await db.read(
            lambda c: tuple(
                c.execute("SELECT revision,state,summary FROM role_life").fetchone()
            )
        ) == (4, "revoked", "")
    finally:
        await db.close()


async def test_role_bot_and_administrator_delete(db):
    _, adapter, mem, role, fact = await fixture(db)
    target = role.model_copy(
        update={
            "scope": "bot",
            "platform_id": "test",
            "adapter_id": "demo",
            "bot_id": "account",
        }
    )
    owner = role_life.verify_role(mem, target)
    result = await db.write(
        lambda c: role_life.write(c, mem, CALLER, target, fact, owner)
    )
    assert result["status"] == "ok"

    async def recall(who):
        return await db.read(
            lambda c: role_life.context(c, mem, Access(who, mem.config), "玻璃杯", 1000)
        )

    assert await recall(WHO)
    assert await recall(replace(WHO, bot_id="account@profile"))
    assert not await recall(replace(WHO, bot_id="different"))
    adapter.bot_self_id = "different"
    assert not await recall(WHO)
    with pytest.raises(ValueError):
        role_life.verify_role(mem, target)
    adapter.bot_self_id = "account"
    [item] = (await db.read(lambda c: role_life.listing(c)))["items"]
    await db.write(
        lambda c: role_life.administer(
            c, result["receipt"], 1, item["updated_at"], "delete"
        )
    )
    assert not await recall(WHO)
    for revision in (1, 2, 999):
        assert (
            await db.write(
                lambda c, revision=revision: role_life.write(
                    c,
                    mem,
                    CALLER,
                    target,
                    fact.model_copy(update={"revision": revision}),
                    owner,
                )
            )
        )["status"] == "unavailable"


async def test_strict_role_fact_fields_and_migration(db):
    _, _, mem, role, fact = await fixture(db)
    for invalid in [
        {"visibility": "private"},
        {"kind": "plan"},
        {"occurred_at": int(time.time()) + 500},
        {"end_at": None},
        {"summary": "API key: sk-secret"},
        {"timezone": "Bad/Timezone"},
        {"revision": True},
        {"unexpected": "data"},
    ]:
        with pytest.raises(ValueError):
            role_life.parse_fact(fact.model_dump() | invalid)
    with pytest.raises(ValueError):
        role_life.parse_role(role.model_dump() | {"user_id": "fake"})
    with pytest.raises(ValueError):
        role_life.parse_role(role.model_dump() | {"scope": "bot"})

    def old(c):
        row = source(c, WHO, "historical", "手工作品", NOW, processed=True)
        assert row
        remember(c, WHO, Draft("手工作品", "episode", (row.id,)), DEFAULTS)
        c.execute("DROP TABLE role_life_terms")
        c.execute("DROP TABLE role_life")
        c.execute("PRAGMA user_version=9")

    await db.write(old)
    await db.close()
    reopened = Database(db.directory)
    await reopened.open()
    try:
        assert await reopened.read(
            lambda c: tuple(
                c.execute(
                    "SELECT (SELECT count(*) FROM memories),(SELECT count(*) FROM role_life)"
                ).fetchone()
            )
        ) == (1, 0)
        assert (
            await reopened.read(
                lambda c: c.execute("PRAGMA user_version").fetchone()[0]
            )
            == 10
        )
    finally:
        await reopened.close()


async def test_same_user_sql_and_row_recheck_with_links(db):
    old = replace(
        WHO, source_session_id="demo:FriendMessage:past", conversation_id="past"
    )
    other = replace(WHO, user_id="u2")
    group = replace(WHO, group_id="g", source_session_id="demo:GroupMessage:g")
    other_group = replace(group, group_id="h", source_session_id="demo:GroupMessage:h")
    linked = replace(
        WHO, platform_id="linked", adapter_id="other", bot_id="other", user_id="u9"
    )
    foreign = replace(WHO, bot_id="unlinked")
    persona = replace(WHO, persona_id="other")

    def exercise(c):
        ids = {}
        for i, (name, who) in enumerate(
            [
                ("own", WHO),
                ("old", old),
                ("other", other),
                ("group", group),
                ("other_group", other_group),
                ("linked", linked),
                ("foreign", foreign),
                ("persona", persona),
            ]
        ):
            body = f"独立事实 {i}"
            msg = source(c, who, name, body, NOW, processed=True)
            assert msg
            ids[name] = remember(
                c, who, Draft(body, "episode", (msg.id,)), DEFAULTS, scope="default"
            )

        def visible(access):
            sql, args = access.sql()
            return {
                r["id"]
                for r in c.execute(f"SELECT m.* FROM memories m WHERE {sql}", args)
                if access.allows(r)
            }

        opts = {
            "target": {"user_id": WHO.user_id},
            "same_user_only": True,
            "same_user_sessions": True,
        }
        own = {ids["own"], ids["old"], ids["group"], ids["other_group"]}
        assert visible(Access(WHO, DEFAULTS, **opts)) == own
        assert visible(Access(WHO, DEFAULTS, linked=[linked], **opts)) == own | {
            ids["linked"]
        }
        user_policy = DEFAULTS | {"default_scope": "user"}
        assert visible(Access(WHO, user_policy, linked=[linked], **opts)) == own | {
            ids["linked"]
        }
        assert visible(Access(WHO, user_policy, linked=[linked])) == own | {
            ids["linked"]
        }
        assert visible(
            Access(WHO, DEFAULTS | {"default_scope": "session"}, **opts)
        ) == {ids["own"]}
        assert visible(
            Access(
                WHO, DEFAULTS | {"isolated_sessions": [old.source_session_id]}, **opts
            )
        ) == own - {ids["old"]}
        assert (
            visible(Access(WHO, DEFAULTS | {"deny_users": [WHO.user_id]}, **opts))
            == set()
        )
        assert visible(Access(group, DEFAULTS, **opts)) == own
        assert ids["old"] in visible(
            Access(group, DEFAULTS | {"default_scope": "user"})
        )
        assert ids["other"] not in visible(
            Access(
                WHO,
                DEFAULTS,
                **opts,
            )
        )
        import json

        from yun.records import checked, rescope

        custom = DEFAULTS | {
            "private_to_group": True,
            "custom_rules": [
                json.dumps({"from": WHO.principal, "to": group.principal})
            ],
        }
        rescope(
            c,
            checked(c, Access(WHO, DEFAULTS, admin=True), ids["own"]),
            "custom",
            custom,
        )
        assert ids["own"] in visible(Access(group, custom, **opts))
        assert ids["own"] not in visible(Access(other_group, custom, **opts))
        rescope(
            c,
            checked(c, Access(WHO, DEFAULTS, admin=True), ids["own"]),
            "default",
            DEFAULTS,
        )
        assert ids["old"] in visible(Access(WHO, DEFAULTS))
        assert ids["old"] not in visible(
            Access(WHO, DEFAULTS | {"default_scope": "session"})
        )
        assert visible(
            Access(
                WHO,
                DEFAULTS,
                source_allowed=lambda w: w.source_session_id != old.source_session_id,
                **opts,
            )
        ) == own - {ids["old"]}

    await db.write(exercise)
