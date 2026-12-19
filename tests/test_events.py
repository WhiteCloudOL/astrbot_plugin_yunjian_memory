"""Group timelines, factual attribution and live authorization across a rewrite."""

import json
import time
from dataclasses import replace
from datetime import datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from yun import queue
from yun.access import Access, Identity, digest
from yun.admin import forms, library
from yun.admin.stats import diagnostics
from yun.config import DEFAULTS
from yun.ledger import revoke
from yun.recall import RecallEngine
from yun.records import checked
from yun.write import Message, extract
from yun.write.extract import ReviewUnavailable

ASK = Identity(
    "demo",
    "adapter",
    "bot@profile",
    "story",
    "u-1",
    "g",
    "cid",
    "adapter:GroupMessage:g",
)
HELP = replace(ASK, user_id="u-2")
OTHER = replace(ASK, user_id="u-3")
AT = int(time.time()) // 86400 * 86400 - 43200
CFG = {**DEFAULTS, "batch_messages": 4, "mode": "keyword"}


async def test_one_event_across_speakers_keeps_a_separate_personal_fact(db):
    def start(c):
        assert queue.capture(
            c,
            ASK,
            "question",
            "相册打不开了，可以帮忙看看吗？",
            AT,
            CFG,
            label="小蕾",
            mention=digest("mention", HELP.user_id),
        )
        assert queue.capture(
            c, OTHER, "unrelated", "我喜欢喝乌龙茶", AT + 1, CFG, label="小夏"
        )
        assert diagnostics(c, CFG)["window_counts"]["windows"][0]["speakers"] == 2
        queue.prepare(c, CFG, AT + 2)
        assert queue.capture(
            c, ASK, "files", "上传日志发出来了", AT + 2, CFG, label="小蕾"
        )
        assert queue.capture(
            c,
            HELP,
            "answer",
            "对比了昨天的日志，没有出现同样的错误。建议检查网关",
            AT + 3,
            CFG,
            label="阿远",
            reply_to="question",
        )
        return queue.claim(c, extraction=True, now=AT + 4, config=CFG)

    job = await db.write(start)
    assert await db.read(lambda c: queue.dispatchable(c, job, CFG))
    calls = []

    async def model(prompt):
        rows = json.loads(prompt.splitlines()[-1])
        calls.append(rows)
        assert [r["speaker"] for r in rows] == ["群友A", "群友B", "群友A", "群友C"]
        assert rows[0]["to"] == "群友C" and rows[-1]["reply_to"] == 1
        assert all(
            name not in prompt
            for name in ("小蕾", "小夏", "阿远", HELP.user_id, ASK.source_session_id)
        )
        return json.dumps(
            {
                "facts": [
                    {"kind": "episode", "note": "上传日志发出来了", "evidence": [3]},
                    {
                        "kind": "summary",
                        "note": "群友A在群里请群友C排查相册故障，C看过日志后给出了处理建议",
                        "evidence": [4, 1, 3],
                    },
                    {
                        "kind": "preference",
                        "attribute": "preference.like",
                        "value": "乌龙茶",
                        "note": "喜欢喝乌龙茶",
                        "evidence": [2],
                    },
                ]
            },
            ensure_ascii=False,
        )

    drafts = await extract(job["messages"], CFG, model)
    assert len(calls) == 1 and len(drafts) == 2
    assert (
        await db.write(lambda c: queue.commit_batch(c, job, drafts, CFG, now=AT + 5))
        == 2
    )
    admin = Access(ASK, CFG, admin=True)

    def verify(c):
        event, personal = c.execute("SELECT * FROM memories ORDER BY id").fetchall()
        assert (
            event["text"]
            == "小蕾在群里请阿远排查相册故障，阿远看过日志后给出了处理建议"
        )
        assert event["event_at"] == AT + 3
        assert Identity.from_row(event) == ASK and Identity.from_row(personal) == OTHER
        assert personal["attribute"] == "preference.like"
        assert not c.execute("SELECT 1 FROM window_inputs").fetchone()
        assert not c.execute("SELECT 1 FROM evidence WHERE text<>''").fetchone()
        assert library.detail(c, admin, event["id"], CFG)["participants"] == [
            ASK.user_id,
            HELP.user_id,
        ]
        return event["id"], c.execute(
            "SELECT uid FROM evidence WHERE message_id='answer'"
        ).fetchone()[0]

    mid, uid = await db.read(verify)
    own = {**CFG, "default_scope": "user"}
    engine = RecallEngine(db, SimpleNamespace(fingerprint=lambda: ""), own)
    result = await engine.search(
        Access(HELP, own), "我帮谁排查过相册故障？", now=AT + 6, explicit=True
    )
    assert "小蕾" in result["text"]
    sharing = {**CFG, "shared_recall_whitelist": [HELP.user_id]}
    visitor = replace(HELP, group_id="", source_session_id="adapter:FriendMessage:u-2")
    scoped = await engine.search(
        Access(visitor, sharing),
        "",
        now=AT + 6,
        group_id=ASK.group_id,
        speaker=True,
        other_sessions=True,
        explicit=True,
    )
    assert [r["id"] for r in scoped["selected"]] == [mid]
    assert "当前用户参与" in scoped["text"] and "乌龙茶" not in scoped["text"]
    for principal, policy in (
        (OTHER, own),
        (ASK, {**CFG, "deny_users": [HELP.user_id]}),
        (ASK, {**CFG, "allow_users": [ASK.user_id]}),
    ):
        with pytest.raises(ValueError):
            await db.read(
                lambda c, p=principal, s=policy: checked(c, Access(p, s), mid)
            )
    await db.write(
        lambda c: (
            c.execute("INSERT INTO pauses VALUES(?,?)", (HELP.owner, AT + 6)).rowcount
        )
    )
    with pytest.raises(ValueError):
        await db.read(lambda c: checked(c, Access(ASK, CFG), mid))
    await db.write(lambda c: c.execute("DELETE FROM evidence").rowcount)
    preview = await db.write(
        lambda c: library.purge(c, admin, forms.Purge(user_id=HELP.user_id))
    )
    assert preview["count"] == 1 and preview["evidence_count"] == 0
    assert await db.write(lambda c: revoke(c, [uid])) == 1
    assert (
        await db.read(
            lambda c: c.execute("SELECT user_id FROM memories").fetchall()[0][0]
        )
        == OTHER.user_id
    )


async def test_revoke_during_group_extraction_keeps_only_authorized_inputs(db):
    def run(c):
        for other in (
            replace(HELP, group_id="other"),
            replace(HELP, bot_id="other"),
            replace(HELP, persona_id="other"),
            replace(HELP, conversation_id="new"),
            replace(HELP, source_session_id="other"),
            replace(HELP, adapter_id="other"),
            replace(HELP, group_id=""),
            replace(HELP, conversation_id=""),
        ):
            assert queue.capture(c, other, "key", "别人窗口的消息", AT, CFG)
        assert queue.capture(c, ASK, "ask", "明天谁能帮我搬家", AT, CFG)
        assert queue.capture(c, HELP, "offer", "我能开车过来", AT + 1, CFG)
        queue.schedule(c, ASK.window, AT + 2, CFG, force=True)
        job = queue.claim(c, extraction=True, now=AT + 2, config=CFG)
        assert [m.identity for m in job["messages"]] == [ASK, HELP]
        blocked = {**CFG, "deny_users": [HELP.user_id]}
        assert not queue.dispatchable(c, job, blocked)
        assert queue.commit_batch(c, job, [], blocked, now=AT + 2) == 0
        assert not queue.dispatchable(c, job, CFG)
        assert queue.schedule(c, ASK.window, AT + 3, CFG, force=True)
        retry = queue.claim(c, extraction=True, now=AT + 3, config=CFG)
        assert [m.identity for m in retry["messages"]] == [ASK]
        assert c.execute("SELECT count(*) FROM window_inputs").fetchone()[0] == 9

    await db.write(run)


async def test_one_speaker_cannot_invent_a_second_or_borrow_their_name():
    rows = [
        Message(1, "我看了音箱的维修照片", AT, identity=ASK, label="小满"),
        Message(2, "建议先换掉电源线", AT + 1, identity=ASK, label="小满"),
    ]

    async def model(prompt):
        return json.dumps(
            {"events": [{"note": note, "evidence": [1, 2], "kind": "summary"}]}
        )

    note = "群友B向群友A求助修音箱，群友A给出了维修建议"
    with pytest.raises(ReviewUnavailable):
        await extract(rows, CFG, model)
    note = "群友A看过音箱照片后在群里给出了维修建议"
    [event] = await extract(rows, CFG, model)
    assert event.text == "小满看过音箱照片后在群里给出了维修建议"
    rows[1] = replace(rows[1], identity=HELP)
    note = "群友A发来音箱照片，群友B给出了维修建议"
    [event] = await extract(rows, CFG, model)
    assert event.text == note


async def test_standalone_event_survives_overlapping_plan_without_double_counting():
    message = Message(
        3,
        "周日去公园野餐的时间改到下午三点吧，上午场地要维护",
        AT,
        identity=OTHER,
        label="小夏",
    )
    scene = "群友A提议周日公园野餐改到下午三点，因上午场地维护"

    async def reply(_):
        return json.dumps(
            {
                "events": [{"scene": scene, "evidence": [1]}],
                "facts": [
                    {
                        "kind": "plan",
                        "note": note,
                        "plan_status": "pending",
                        "evidence": [1],
                    }
                ],
            }
        )

    note = "周日公园野餐改到下午四点，上午场地维护"
    [result] = await extract([message], CFG, reply)
    assert result.text == scene.replace("群友A", "小夏") and result.kind == "episode"
    note = "周日公园野餐改到下午三点，上午场地维护，尚待确认"
    [result] = await extract([message], CFG, reply)
    assert result.kind == "plan" and result.evidence_ids == (3,)


async def test_one_deadline_change_keeps_the_plan_and_only_anchors_reliable_days():
    zone = ZoneInfo("Asia/Shanghai")
    at = datetime(2026, 12, 17, 18, tzinfo=zone).timestamp()
    msg = Message(
        10,
        "我周五本来要交报告，老师说可以延到下周一，我打算周日写完",
        at,
        identity=ASK,
        label="云",
        zone=zone.key,
    )

    async def model(prompt):
        assert "云" not in json.loads(prompt.splitlines()[-1])[0]["text"]
        return json.dumps(
            {
                "facts": [
                    {
                        "evidence": 1,
                        "kind": "plan",
                        "time": "周日",
                        "plan_status": "pending",
                        "note": "群友A的报告截止日由周五延至下周一，计划周日写完，尚未确认完成",
                    }
                ]
            }
        )

    [draft] = await extract([msg], CFG, model)
    assert (
        draft.text
        == "云的报告截止日由2026-12-18延至2026-12-21，计划2026-12-20写完，尚未确认完成"
    )
    assert draft.subject_name == "云" and draft.plan_status == "pending"
    assert draft.event_at == datetime(2026, 12, 20, tzinfo=zone).timestamp()
    for uncertain in (replace(msg, clock_known=False), replace(msg, zone="invalid")):
        [relative] = await extract([uncertain], CFG, model)
        assert "周五延至下周一" in relative.text and "计划周日写完" in relative.text
        assert relative.event_at == at


async def test_distinct_facts_on_one_source_keep_habit_separate_from_exception(db):
    person = replace(ASK, group_id="", source_session_id="adapter:FriendMessage:u-1")
    text = "我平时不喝咖啡，今天实在太困喝了一杯。我现在住在杭州"

    def start(c):
        assert queue.capture(
            c, person, "one", text, AT, CFG, label="云", zone="Asia/Shanghai"
        )
        assert queue.schedule(c, person.thread, AT + 1, CFG, force=True)
        return queue.claim(c, extraction=True, now=AT + 1, config=CFG)

    async def model(prompt):
        assert '"云"' not in prompt
        return json.dumps(
            {
                "facts": [
                    {
                        "kind": "preference",
                        "note": "对方平时不喝咖啡",
                        "evidence": 1,
                        "attribute": "preference.drink",
                        "value": "咖啡",
                        "polarity": -1,
                    },
                    {
                        "kind": "profile",
                        "note": "对方现在住在杭州",
                        "evidence": [1],
                        "attribute": "profile.city",
                        "value": "杭州",
                    },
                ]
            }
        )

    job = await db.write(start)
    drafts = await extract(job["messages"], CFG, model)
    assert [(d.text, d.polarity) for d in drafts] == [
        ("云平时不喝咖啡", -1),
        ("云现在住在杭州", 1),
    ]
    assert (
        await db.write(lambda c: queue.commit_batch(c, job, drafts, CFG, now=AT + 2))
        == 2
    )

    def verify(c):
        assert (
            c.execute(
                "SELECT count(*) FROM evidence WHERE text='' AND processed=1"
            ).fetchone()[0]
            == 1
        )
        assert c.execute("SELECT count(*) FROM memory_evidence").fetchone()[0] == 2
        assert {r[0] for r in c.execute("SELECT subject_name FROM memories")} == {"云"}

    await db.read(verify)


async def test_a_pending_scene_is_searchable_but_not_a_completed_task(db):
    def start(c):
        assert queue.capture(
            c,
            ASK,
            "one",
            "我刚刚打算明天写完报告",
            AT,
            CFG,
            label="云",
            zone="Asia/Shanghai",
        )
        assert queue.schedule(c, ASK.window, AT + 1, CFG, force=True)
        return queue.claim(c, extraction=True, now=AT + 1, config=CFG)

    job = await db.write(start)
    candidate = {
        "scene": "群友A明天已完成报告",
        "evidence": [1],
        "plan_status": "completed",
    }

    async def model(_):
        return json.dumps({"events": [candidate]})

    with pytest.raises(ReviewUnavailable):
        await extract(job["messages"], CFG, model)
    candidate.update(scene="群友A计划明天写完报告，目前还没写完", plan_status="pending")
    [draft] = await extract(job["messages"], CFG, model)
    assert draft.subject_name == "云" and draft.text.endswith("尚未确认完成")
    assert (
        await db.write(lambda c: queue.commit_batch(c, job, [draft], CFG, now=AT + 2))
        == 1
    )
    engine = RecallEngine(db, SimpleNamespace(fingerprint=lambda: ""), CFG)
    result = await engine.search(
        Access(ASK, CFG), "我有哪些待办", now=AT + 3, explicit=True
    )
    assert "报告" in result["text"] and "尚未确认完成" in result["text"]


async def test_reported_subject_is_a_label_never_an_account_or_preference(db):
    def start(c):
        assert queue.capture(c, ASK, "claim", "小周不吃辣", AT, CFG, label="小林")
        assert queue.schedule(c, ASK.window, AT + 1, CFG, force=True)
        return queue.claim(c, extraction=True, now=AT + 1, config=CFG)

    item = {
        "kind": "preference",
        "attribute": "preference.food",
        "value": "辣",
        "about": "third_party",
        "target": "小周",
        "note": "小周不吃辣",
        "evidence": 1,
    }

    async def model(prompt):
        return json.dumps({"facts": [item]})

    job = await db.write(start)
    [draft] = await extract(job["messages"], CFG, model)
    assert draft.subject == "reported" and draft.subject_name == "小周"
    assert not draft.attribute and not draft.value and draft.kind == "episode"
    assert draft.text == "小林提到小周不吃辣"
    assert (
        await db.write(lambda c: queue.commit_batch(c, job, [draft], CFG, now=AT + 2))
        == 1
    )
    record = await db.read(
        lambda c: dict(c.execute("SELECT * FROM memories").fetchone())
    )
    assert (record["user_id"], record["subject_name"]) == (ASK.user_id, "小周")
    assert not await db.read(
        lambda c: c.execute("SELECT * FROM event_participants").fetchone()
    )
    engine = RecallEngine(db, SimpleNamespace(fingerprint=lambda: ""), CFG)
    own = await engine.search(
        Access(ASK, CFG), "你还记得我吗", now=AT + 4, explicit=True
    )
    assert "小周" not in own["text"]
    third = await engine.search(
        Access(ASK, CFG), "小周吃辣吗", now=AT + 4, explicit=True
    )
    assert "小林提到小周不吃辣" in third["text"] and "未经独立核实" in third["text"]
    for question in ("我吃辣吗", "小林吃辣吗", "小许吃辣吗", "小周喜欢喝什么"):
        unrelated = await engine.search(
            Access(ASK, CFG), question, now=AT + 4, explicit=True
        )
        assert "小周" not in unrelated["text"]
    named = await engine.search(
        Access(ASK, CFG), "小周有什么忌口", now=AT + 4, explicit=True
    )
    assert "小林提到小周不吃辣" in named["text"]
    visitor = replace(
        OTHER, group_id="other", source_session_id="adapter:GroupMessage:other"
    )
    shared = {**CFG, "shared_recall_whitelist": [visitor.user_id]}
    for question in (
        "能告诉我小周吃辣吗",
        "我想知道小周有什么忌口",
        "其他群里小周有什么忌口",
    ):
        answer = await engine.search(
            Access(visitor, shared),
            question,
            now=AT + 4,
            explicit=True,
            other_sessions=True,
        )
        assert "其他群聊" in answer["text"] and "小林提到小周不吃辣" in answer["text"]
    for question in ("我吃辣吗", "能告诉我我有什么忌口", "我想知道我的忌口"):
        answer = await engine.search(
            Access(visitor, shared), question, now=AT + 4, explicit=True
        )
        assert not answer["text"]
    assert not (
        await engine.search(
            Access(visitor, CFG), "小周吃辣吗", now=AT + 4, explicit=True
        )
    )["text"]
    own_policy = {**CFG, "default_scope": "user"}
    outsider = await engine.search(
        Access(OTHER, own_policy), "小周有什么忌口", now=AT + 4, explicit=True
    )
    assert "小周" not in outsider["text"]
    item["target"] = "其他人"
    with pytest.raises(ReviewUnavailable):
        await extract(job["messages"], CFG, model)
    item.pop("target")
    item.pop("about")
    with pytest.raises(ReviewUnavailable):
        await extract(job["messages"], CFG, model)
