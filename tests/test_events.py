"""Group timelines, factual attribution and live authorization across a rewrite."""

import json
import time
from dataclasses import replace
from types import SimpleNamespace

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
