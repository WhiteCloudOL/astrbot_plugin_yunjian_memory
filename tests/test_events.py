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
from yun.admin.stats import diagnostics, jobs
from yun.config import DEFAULTS
from yun.ledger import revoke
from yun.recall import RecallEngine
from yun.records import WriteCounts, checked
from yun.write import ExtractionStats, Message, extract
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


@pytest.mark.parametrize("group", ["g", ""])
async def test_questions_and_reports_cannot_replace_personal_preferences(group):
    speaker = replace(ASK, group_id=group)
    rows = [
        Message(1, "他喜欢喝乌龙茶", AT, identity=speaker),
        Message(2, "你喜欢喝拿铁吗？", AT + 1, identity=HELP if group else speaker),
        Message(
            3, "我喜欢喝红茶，你喝什么？", AT + 2, identity=OTHER if group else speaker
        ),
        Message(4, "朋友说：我喜欢喝绿茶", AT + 3, identity=speaker),
        Message(5, "你平时喜欢喝果汁", AT + 4, identity=speaker),
    ]

    async def model(_):
        return json.dumps(
            {
                "facts": [
                    {
                        "evidence": n,
                        "note": f"喜欢喝{drink}",
                        "kind": "preference",
                        "attribute": "preference.drink",
                        "value": drink,
                        **({"quote": "我喜欢喝绿茶"} if n == 4 else {}),
                    }
                    for n, drink in enumerate(
                        ("乌龙茶", "拿铁", "红茶", "绿茶", "果汁"), 1
                    )
                ]
            }
        )

    drafts = await extract(rows, CFG, model)
    assert [(d.evidence_ids, d.value) for d in drafts] == [((3,), "红茶")]


async def test_profile_slots_need_the_speakers_own_value_not_a_neighboring_turn():
    rows = [
        Message(8, "我现在住在杭州。", AT, identity=ASK, label="团子"),
        Message(9, "我现在住在深圳。", AT + 1, identity=HELP, label="阿澈"),
        Message(10, "我喜欢果汁，阿澈喜欢咖啡。", AT + 2, identity=ASK, label="团子"),
        Message(11, "在游戏里，我叫白露。", AT + 3, identity=ASK, label="团子"),
        Message(12, "常用的是 ＶＳ Code。", AT + 4, identity=HELP, label="阿澈"),
    ]
    city = {"kind": "profile", "attribute": "profile.city", "value": "深圳"}
    drink = {"kind": "preference", "attribute": "preference.drink", "evidence": [3]}
    items = [
        dict(city, evidence=[1], note="住在深圳"),
        dict(city, evidence=[2], note="住在深圳"),
        dict(drink, value="果汁", note="喜欢果汁"),
        dict(drink, value="咖啡", note="喜欢咖啡"),
        dict(city, attribute="profile.name", evidence=[4], value="白露", note="叫白露"),
        dict(
            drink,
            attribute="preference.tool",
            evidence=[5],
            value="VSCode",
            note="常用 VSCode",
        ),
    ]

    async def model(_):
        return json.dumps({"facts": items})

    stats = ExtractionStats()
    drafts = await extract(rows, CFG, model, stats=stats)
    assert [(d.evidence_ids, d.value) for d in drafts] == [
        ((9,), "深圳"),
        ((10,), "果汁"),
        ((12,), "VSCode"),
    ]
    assert stats.reasons == {"identity": 3}
    # Incorrect personal claims alone are final decisions, not malformed JSON.
    items[:] = items[:1]
    assert not await extract(rows, CFG, model)


async def test_partial_quotation_fallback_tracks_only_the_selected_speaker(db):
    def start(c):
        assert queue.capture(c, ASK, "a", "我买了台相机", AT, CFG, label="小何")
        assert queue.capture(c, HELP, "b", "我参加了手作展", AT + 1, CFG, label="小云")
        assert queue.schedule(c, ASK.window, AT + 2, CFG, force=True)
        return queue.claim(c, extraction=True, now=AT + 2, config=CFG)

    async def model(_):
        return json.dumps(
            {
                "facts": [
                    {
                        "kind": "episode",
                        "evidence": 2,
                        "quote": "参加手作展",
                        "note": "@{u-2}参加了手作展",
                    }
                ]
            }
        )

    job = await db.write(start)
    [item] = await extract(job["messages"], CFG, model)
    assert not item.evidence_ids and item.window_ids == (job["messages"][1].id,)

    def verify(c):
        refs = [row[0] for row in c.execute("SELECT uid FROM evidence ORDER BY id")]
        assert queue.commit_batch(c, job, [item], CFG, now=AT + 3) == 1
        record = c.execute("SELECT * FROM memories").fetchone()
        assert Identity.from_row(record) == HELP
        assert (record["source"], record["subject"], record["text"]) == (
            "window",
            "context",
            "小云参加了手作展",
        )
        assert not c.execute("SELECT 1 FROM memory_evidence").fetchone()
        assert not c.execute("SELECT 1 FROM event_participants").fetchone()
        assert revoke(c, refs[:1]) == 0
        assert revoke(c, refs[1:]) == 1

    await db.write(verify)


async def test_group_impression_distinguishes_both_speakers_with_the_same_nickname(db):
    asker = replace(ASK, platform_id="aiocqhttp", user_id="11111")
    helper = replace(asker, user_id="22222")

    def start(c):
        assert queue.capture(c, asker, "a", "相册打不开了", AT, CFG, label="小何")
        assert queue.capture(c, helper, "b", "我来看看日志", AT + 1, CFG, label="小何")
        assert queue.schedule(c, asker.window, AT + 2, CFG, force=True)
        return queue.claim(c, extraction=True, now=AT + 2, config=CFG)

    async def model(_):
        scene = "@{11111}反馈相册故障，@{22222}帮忙检查日志"
        return json.dumps({"events": [{"scene": scene, "evidence": [1, 2]}]})

    job = await db.write(start)
    drafts = await extract(job["messages"], CFG, model)
    await db.write(lambda c: queue.commit_batch(c, job, drafts, CFG, now=AT + 3))
    engine = RecallEngine(db, SimpleNamespace(fingerprint=lambda: ""), CFG)
    result = await engine.search(
        Access(asker, CFG),
        "",
        group_id=asker.group_id,
        participant=helper.user_id,
        now=AT + 4,
    )
    assert "所问群友是文中的「用户（22222）」" in result["text"]
    assert "「用户（11111）」是当前用户" in result["text"]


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
        assert [r["sender_id"] for r in rows] == ["u-1", "u-3", "u-1", "u-2"]
        assert {r["group_id"] for r in rows} == {ASK.group_id}
        assert [datetime.fromisoformat(r["date"]).timestamp() for r in rows] == [
            AT + i for i in range(4)
        ]
        assert rows[0]["to"] == HELP.user_id and rows[-1]["reply_to"] == 1
        assert all(
            name not in prompt
            for name in (
                "小蕾",
                "小夏",
                "阿远",
                "群友A",
                ASK.source_session_id,
                ASK.bot_id,
            )
        )
        return json.dumps(
            {
                "facts": [
                    {"kind": "episode", "note": "上传日志", "evidence": [3]},
                    {
                        "kind": "summary",
                        "note": "@{u-1}在群里请@{u-2}排查相册故障并上传日志，@{u-2}看过日志后给出了处理建议",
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
            == "小蕾在群里请阿远排查相册故障并上传日志，阿远看过日志后给出了处理建议"
        )
        assert event["event_at"] == AT + 3
        assert Identity.from_row(event) == ASK and Identity.from_row(personal) == OTHER
        assert personal["attribute"] == "preference.like"
        assert not c.execute("SELECT 1 FROM window_inputs").fetchone()
        assert not c.execute("SELECT 1 FROM evidence WHERE text<>''").fetchone()
        detail = library.detail(c, admin, event["id"], CFG)
        assert detail["participants"] == [
            ASK.user_id,
            HELP.user_id,
        ]
        assert detail["speakers"] == [
            {"user_id": ASK.user_id, "label": "小蕾", "said_at": AT + 2},
            {"user_id": HELP.user_id, "label": "阿远", "said_at": AT + 3},
        ]
        assert not library.detail(c, Access(ASK, CFG), event["id"], CFG)["speakers"]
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
    sharing = CFG.copy()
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
    assert "当前用户参与，文中的「阿远」是当前用户" in scoped["text"]
    asker = await engine.search(Access(ASK, own), "我说了什么", now=AT + 6)
    assert (
        "「小蕾」是当前用户" in asker["text"]
        and "「阿远」是当前用户" not in asker["text"]
    )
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
    assert (
        len((await db.read(lambda c: library.detail(c, admin, mid, CFG)))["speakers"])
        == 2
    )
    preview = await db.write(
        lambda c: library.purge(c, admin, forms.Purge(user_id=HELP.user_id))
    )
    assert preview["count"] == 1 and preview["evidence_count"] == 0
    assert await db.write(lambda c: revoke(c, [uid])) == 1
    assert not await db.read(
        lambda c: c.execute("SELECT 1 FROM event_speakers").fetchall()
    )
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

    for invalid in (
        "@{u-2}向@{u-1}求助修音箱，@{u-1}给出了维修建议",
        "群友A看过音箱照片后在群里给出了维修建议",
        "用户（999999）看过音箱照片后在群里给出了维修建议",
        "@{u-1}看过音箱照片后向@{u-99}给出了维修建议",
    ):
        note = invalid
        with pytest.raises(ReviewUnavailable):
            await extract(rows, CFG, model)
    note = "@{u-1}看过音箱照片后在群里给出了维修建议"
    [event] = await extract(rows, CFG, model)
    assert event.text == "小满看过音箱照片后在群里给出了维修建议"
    rows[1] = replace(rows[1], identity=HELP)
    note = "@{u-1}发来音箱照片，@{u-2}给出了维修建议"
    [event] = await extract(rows, CFG, model)
    assert event.text == "用户（u-1）发来音箱照片，用户（u-2）给出了维修建议"
    rows[1] = replace(rows[1], identity=replace(HELP, user_id="00023456"), label="小宇")
    note = "【sender_id：u-1】发来音箱照片，用户（00023456）给出了维修建议"
    [event] = await extract(rows, CFG, model)
    assert event.text == "小满发来音箱照片，小宇给出了维修建议"


async def test_scene_can_paraphrase_short_turns_without_copying_any_bigram():
    messages = [
        Message(1, "卡死了", AT, identity=ASK, label="小禾"),
        Message(2, "重开试试", AT + 1, identity=HELP, label="小宇"),
    ]
    scene = {
        "scene": "@{u-1}遇到程序无响应，@{u-2}建议重新启动",
        "evidence": [{"n": "1"}, {"n": 2}],
        "sender_id": ASK.user_id,
        "group_id": ASK.group_id,
        "time": datetime.fromtimestamp(AT).isoformat(),
        "keywords": None,
    }

    async def decide(_):
        return "整理结果\n" + json.dumps(
            {"events": [scene], "facts": None}, ensure_ascii=False
        )

    [item] = await extract(messages, CFG, decide)
    assert item.text == "小禾遇到程序无响应，小宇建议重新启动"
    assert item.evidence_ids == (1, 2)
    scene["sender_id"] = OTHER.user_id
    with pytest.raises(ReviewUnavailable):
        await extract(messages, CFG, decide)
    scene.update(sender_id=ASK.user_id, group_id="foreign")
    with pytest.raises(ReviewUnavailable):
        await extract(messages, CFG, decide)
    scene.update(group_id=ASK.group_id, evidence=[], time=None)
    [item] = await extract(messages, CFG, decide)
    assert item.window_ids == (1, 2) and not item.evidence_ids


async def test_paraphrases_survive_calendar_and_number_format_variations():
    at = datetime.fromisoformat("2026-12-18T18:00:00+08:00").timestamp()
    rows = [
        Message(
            31,
            "明晚八点半演示新版 v2.4.1",
            at,
            identity=ASK,
            zone="Asia/Shanghai",
            label="小禾",
        ),
        Message(
            32,
            "我来准备投影",
            at + 3,
            identity=HELP,
            zone="Asia/Shanghai",
            label="小宇",
        ),
        Message(33, "卡住啦", at + 9, identity=OTHER, label="小蓝"),
    ]
    event = {
        "scene": "@{u-1}将在明天20:30演示 2.4.1，\n@{u-2}负责准备投影",
        "evidence": ["#1", "#2"],
        "time": "明天20:30",
        "entities": [],
        "historical": False,
        "polarity": 1,
    }
    response = {"events": [event, {"scene": "程序无响应", "evidence": [3]}]}

    async def model(_):
        return json.dumps(response)

    demo, frozen = await extract(rows, CFG, model)
    assert demo.evidence_ids == (31, 32)
    assert "小禾" in demo.text and "小宇" in demo.text and "\n" not in demo.text
    assert (
        demo.event_at == datetime.fromisoformat("2026-12-19T20:30:00+08:00").timestamp()
    )
    assert frozen.evidence_ids == (33,) and "程序无响应" in frozen.text
    for fabricated, reason in (("2.4.2", "number"), ("明天21:30", "time")):
        original = event["scene"]
        event["scene"] = original.replace(
            "2.4.1" if reason == "number" else "明天20:30", fabricated
        )
        stats = ExtractionStats()
        changed, other = await extract(rows, CFG, model, stats=stats)
        assert changed.evidence_ids == (31, 32) and other == frozen
        assert not stats.reasons and stats.attempts == 1
        assert changed.target_time is None
        event["scene"] = original


async def test_calendar_aliases_use_the_whole_expression_and_keep_the_original_anchor():
    at = datetime.fromisoformat("2026-12-18T18:00:00+08:00").timestamp()
    cases = [
        ("明天晚上", "明晚", "2026-12-19晚上"),
        ("昨晚", "昨天晚上", "2026-12-17晚上"),
        ("明晚八点半", "2026年12月19日20:30", "2026-12-19晚上八点半"),
        ("十分钟后", "10分钟后", "十分钟后"),
        ("半小时内", "30分钟内", "半小时内"),
        ("一个半小时后", "90分钟后", "一个半小时后"),
        ("明天晚上八点半", "明晚", "2026-12-19晚上八点半"),
        ("上周六下午三点", "上星期六15:00", "2026-12-12下午三点"),
    ]
    rows = [
        Message(i, f"我{source}去参加排练", at, identity=ASK, zone="Asia/Shanghai")
        for i, (source, _, _) in enumerate(cases, 1)
    ]

    async def model(_):
        return json.dumps(
            {
                "events": [
                    {"evidence": [i], "scene": f"@{{u-1}}{when}参加排练", "time": when}
                    for i, (_, when, _) in enumerate(cases, 1)
                ]
            }
        )

    stats = ExtractionStats()
    drafts = await extract(rows, CFG, model, stats=stats)
    assert stats.reasons == {}
    assert len(drafts) == len(rows)
    for draft, (_, _, expected) in zip(drafts, cases, strict=True):
        assert expected in draft.text
        assert draft.target_time is None
    assert (
        drafts[2].event_at
        == datetime.fromisoformat("2026-12-19T20:30:00+08:00").timestamp()
    )
    assert (
        drafts[-1].event_at
        == datetime.fromisoformat("2026-12-12T15:00:00+08:00").timestamp()
    )


async def test_time_phrasing_never_blocks_a_window_or_creates_a_deadline():
    at = datetime.fromisoformat("2026-12-18T18:00:00+08:00").timestamp()
    cases = [
        ("大后天", "后天"),
        ("十三点", "三点"),
        ("十一点", "一点"),
        ("每周五", "周五"),
        ("三十分钟后", "十分钟后"),
        ("半小时后", "30分钟内"),
        ("一个半小时后", "30分钟后"),
        ("明晚八点半", "明晚八点"),
        ("大后天", "大后天"),
    ]
    rows = [
        Message(i, f"我{source}去排练", at, identity=ASK, zone="Asia/Shanghai")
        for i, (source, _) in enumerate(cases, 1)
    ]

    async def model(_):
        return json.dumps(
            {
                "events": [
                    {"evidence": [i], "scene": f"@{{u-1}}{when}去排练"}
                    for i, (_, when) in enumerate(cases, 1)
                ]
            }
        )

    stats = ExtractionStats()
    drafts = await extract(
        rows, {**CFG, "extract_limit": len(cases)}, model, stats=stats
    )
    assert not stats.reasons and len(drafts) == len(cases)
    assert [d.evidence_ids for d in drafts] == [(i,) for i in range(1, len(cases) + 1)]
    assert all(d.target_time is None for d in drafts)
    draft = drafts[-1]
    assert draft.evidence_ids == (len(cases),) and "2026-12-21" in draft.text
    assert (
        draft.event_at
        == datetime.fromisoformat("2026-12-21T00:00:00+08:00").timestamp()
    )


async def test_event_time_hint_does_not_override_a_verified_window_or_create_a_deadline():
    at = datetime.fromisoformat("2026-12-18T18:00:00+08:00").timestamp()
    rows = [
        Message(1, "我明天晚上八点去排练", at, identity=ASK, zone="Asia/Shanghai"),
        Message(2, "我刚才拿到了演出服", at + 2, identity=HELP, zone="Asia/Shanghai"),
    ]

    async def model(_):
        return json.dumps(
            {
                "events": [
                    {
                        "evidence": [1],
                        "time": "昨晚",
                        "scene": "@{u-1}明晚20:00参加排练",
                    },
                    {"evidence": [2], "time": ["明天"], "scene": "@{u-2}拿到了演出服"},
                    {"evidence": [], "scene": "后天参加排练"},
                ]
            }
        )

    stats = ExtractionStats()
    rehearsal, costume, window = await extract(rows, CFG, model, stats=stats)
    assert (
        rehearsal.event_at
        == datetime.fromisoformat("2026-12-19T20:00:00+08:00").timestamp()
    )
    assert costume.event_at == at + 2
    assert not rehearsal.target_time and not costume.target_time
    assert window.window_ids == (1, 2) and window.target_time is None
    assert not stats.reasons


async def test_optional_model_tags_cannot_discard_grounded_plans_or_claim_personal_slots():
    rows = [
        Message(1, "我周二要带猫去医院复查", AT, identity=ASK),
        Message(2, "我对花生过敏，麻烦写上配料", AT + 1, identity=HELP),
        Message(3, "我会标好配料，改带蔓越莓饼干", AT + 2, identity=OTHER),
        Message(4, "我的画以水彩为主，喜欢画小动物", AT + 3, identity=ASK),
    ]
    plan = {
        "kind": "plan",
        "note": "@{u-1}打算周二带猫去医院复查",
        "attribute": "plan.pet",
        "value": "周二复查",
        "plan_status": "pending",
        "evidence": [1],
    }
    facts = [
        plan,
        {
            "kind": "preference",
            "note": "@{u-2}对花生过敏",
            "attribute": "preference.allergy",
            "value": "花生",
            "polarity": -1,
            "evidence": [2],
        },
        {
            "kind": "preference",
            "note": "@{u-1}画风以水彩为主，喜欢画小动物",
            "attribute": "preference.art_style",
            "value": "水彩",
            "evidence": [4],
        },
    ]
    scene = {
        "scene": "@{u-2}提醒标注配料，@{u-3}决定改带蔓越莓饼干",
        "evidence": [2, 3],
    }

    async def model(_):
        return json.dumps({"events": [scene], "facts": facts})

    stats = ExtractionStats()
    result = await extract(rows, CFG, model, stats=stats)
    assert not stats.reasons and len(result) == 4
    assert result[0].plan_status == "pending" and result[0].attribute == "plan"
    assert "复查" in result[0].text and result[0].value != "周二复查"
    assert any(d.evidence_ids == (2, 3) and d.kind == "summary" for d in result)
    personal = [d for d in result if d.evidence_ids in ((2,), (4,))]
    assert len(personal) == 2 and all(
        d.kind == "fact" and not d.attribute and not d.value for d in personal
    )
    plan.update(plan_status="completed", note="@{u-1}已完成周二带猫复查")
    remaining = await extract(rows, CFG, model)
    assert any(
        d.evidence_ids == (1,) and d.plan_status == "completed" for d in remaining
    )


async def test_mixed_speaker_labels_can_retain_events_without_creating_personal_fields():
    rows = [
        Message(11, "我在成都做插画", AT, identity=ASK, label="小禾"),
        Message(12, "哪种画风呀", AT + 1, identity=HELP, label="小宇"),
        Message(13, "以水彩为主", AT + 2, identity=ASK, label="小禾"),
        Message(14, "参加比赛了吗", AT + 3, identity=HELP, label="小宇"),
        Message(15, "我的水彩画得了二等奖", AT + 4, identity=ASK, label="小禾"),
        Message(16, "下周要去给猫复查", AT + 5, identity=OTHER, label="小齐"),
        Message(17, "猫咪好点了吗", AT + 6, identity=HELP, label="小宇"),
        Message(18, "食欲已恢复", AT + 7, identity=OTHER, label="小齐"),
    ]
    facts = [
        {
            "kind": "profile",
            "note": "@{u-1}在成都做插画，以水彩为主",
            "attribute": "profile.occupation",
            "value": "插画",
            "evidence": [1, 2, 3],
        },
        {
            "kind": "episode",
            "about": "third_party",
            "target": "@{u-1}",
            "note": "@{u-1}的水彩画参加比赛获二等奖",
            "evidence": [4, 5],
        },
        {
            "kind": "plan",
            "note": "@{u-3}的猫已恢复食欲，下周要复查",
            "plan_status": "pending",
            "evidence": [6, 7, 8],
        },
    ]

    async def model(_):
        return json.dumps({"facts": facts})

    drafts = await extract(rows, CFG, model)
    assert [d.evidence_ids for d in drafts] == [(11, 12, 13), (14, 15), (16, 17, 18)]
    assert all(
        d.kind == "summary"
        and d.subject == "interaction"
        and not (d.attribute or d.value or d.plan_status or d.subject_name)
        for d in drafts
    )
    assert "小禾" in drafts[1].text and "小齐" in drafts[2].text
    facts[0]["note"] = "@{u-9}在成都做插画"
    facts[1]["target"] = "@{u-9}"
    facts[2]["note"] = "@{u-1}下周带猫复查"
    with pytest.raises(ReviewUnavailable):
        await extract(rows, CFG, model)


async def test_review_counts_candidates_not_messages_and_reports_only_categories(db):
    def claim(c):
        for i, body in enumerate(
            ("我准备好露营装备了", "帐篷放进车了", "还有睡袋", "周日去爬山")
        ):
            assert queue.capture(c, ASK, str(i), body, AT + i, CFG)
        return queue.claim(c, extraction=True, now=AT + 6, config=CFG)

    job = await db.write(claim)

    async def model(_):
        return json.dumps(
            {
                "events": [
                    {"scene": "@{unknown-user}准备好了露营装备", "evidence": [1, 2, 3]},
                    {"scene": "@{u-1}周日去爬山", "evidence": [4]},
                    {"scene": "@{u-1}周日去爬山", "evidence": [4]},
                ]
            }
        )

    stats = ExtractionStats()
    drafts = await extract(job["messages"], CFG, model, stats=stats)
    assert len(drafts) == stats.attempts == 1
    assert (
        await db.write(
            lambda c: queue.commit_batch(c, job, drafts, CFG, stats=stats, now=AT + 7)
        )
        == 1
    )
    report = next(row for row in await db.read(jobs) if row["id"] == job["id"])
    assert report["invalid"] == 1 and report["review_counts"] == {"identity": 1}
    assert report["covered"] == 1
    assert report["processed"] == 4 and report["added"] == 1
    await db.write(
        lambda c: c.execute("DELETE FROM jobs WHERE id=?", (job["id"],)).rowcount
    )
    assert not await db.read(
        lambda c: c.execute(
            "SELECT 1 FROM job_review WHERE job_id=?", (job["id"],)
        ).fetchone()
    )


async def test_model_generated_scenes_are_committed_without_local_content_review(db):
    def claim(c):
        for i, (speaker, body) in enumerate(
            (
                (ASK, "我帮你修好了打印机"),
                (HELP, "谢谢你帮我修打印机"),
                (OTHER, "我最近在学习摄影"),
            )
        ):
            assert queue.capture(c, speaker, str(i), body, AT + i, CFG)
        assert queue.schedule(c, ASK.window, AT + 4, CFG, force=True)
        return queue.claim(c, extraction=True, now=AT + 5, config=CFG)

    job = await db.write(claim)
    scenes = []

    async def model(_):
        return json.dumps({"events": scenes})

    scenes[:] = [
        {"scene": "@{u-1}协助@{u-2}排除了设备故障", "evidence": [1, 2]},
        {"scene": "@{u-3}开始学摄影", "evidence": [3]},
    ]
    stats = ExtractionStats()
    drafts = await extract(job["messages"], CFG, model, stats=stats)
    assert stats.attempts == 1 and stats.omitted_parts == 0
    assert not stats.reasons and stats.model_status == "ok"
    assert len(drafts) == 2 and "协助" in drafts[0].text and "摄影" in drafts[1].text
    assert (
        await db.write(
            lambda c: queue.commit_batch(c, job, drafts, CFG, stats=stats, now=AT + 6)
        )
        == 2
    )
    rows = [
        Message(11, "我昨天没有去苏州出差", AT, identity=ASK),
        Message(12, "我还没完成报告", AT + 1, identity=HELP),
    ]
    scenes[:] = [
        {"scene": "@{u-1}昨日取消公务行程", "evidence": [1]},
        {"scene": "@{u-2}报告仍在准备阶段", "evidence": [2]},
    ]
    stats = ExtractionStats()
    kept = await extract(rows, CFG, model, stats=stats)
    assert [d.evidence_ids for d in kept] == [(11,), (12,)]
    assert not stats.reasons


async def test_malformed_optional_facts_cannot_discard_an_independent_scene():
    rows = [
        Message(1, "Blender 又卡死了", AT, identity=ASK, label="小禾"),
        Message(2, "重开试试", AT + 1, identity=HELP, label="小宇"),
        Message(3, "下午约球吗", AT + 2, identity=OTHER),
    ]
    scene = {"scene": "@{u-1}遇到程序无响应，@{u-2}建议重新启动", "evidence": [1, 2]}
    response = {
        "events": [scene],
        "facts": [
            {"kind": "plan", "value": "约球", "evidence": [3]},
            {
                "kind": "preference",
                "note": "喜欢排球",
                "rating": "other",
                "evidence": [3],
            },
            {
                "kind": "episode",
                "note": "约球",
                "evidence": [3],
                "confidence": "unknown",
            },
            {
                "kind": "episode",
                "note": "约球",
                "evidence": [3],
                "entities": [{"label": "field"}],
            },
        ],
    }

    async def model(_):
        return json.dumps(response)

    event, ordinary = await extract(rows, CFG, model)
    assert event.text == "小禾遇到程序无响应，小宇建议重新启动"
    assert event.evidence_ids == (1, 2)
    assert ordinary.evidence_ids == (3,) and ordinary.confidence == 0.65
    original = response
    response = {
        "事件": [{**scene, "speaker_id": ASK.user_id}],
        "事实": [{"note": "约球", "confidence": 10**400, "evidence": [3]}],
    }
    scene_again, fact_again = await extract(rows, CFG, model)
    assert scene_again == event and fact_again.text == ordinary.text
    response = original
    response["events"] = []
    only_fact = await extract(rows, CFG, model)
    assert len(only_fact) == 1 and only_fact[0].evidence_ids == (3,)
    response["events"] = [scene]
    response["skip"] = [1, 999]
    assert await extract(rows, CFG, model) == only_fact


async def test_private_reply_preserves_the_actual_sender_and_does_not_expose_profile():
    private = replace(
        ASK,
        bot_id="self%40example@profile",
        group_id="",
        source_session_id="adapter:FriendMessage:u-1",
    )
    rows = [
        Message(
            1, "我的相册打不开了", AT, key="private-key", identity=private, label="小禾"
        ),
        Message(
            2,
            "我帮你查一下",
            AT + 1,
            "assistant",
            reply_to="private-key",
            identity=private,
        ),
    ]

    async def model(prompt):
        user, reply = json.loads(prompt.splitlines()[-1])
        assert (
            user["sender_id"] == private.user_id
            and reply["sender_id"] == "self@example"
        )
        assert user["group_id"] == reply["group_id"] == ""
        assert reply["reply_to"] == user["n"] and "private-key" not in prompt
        assert private.bot_id not in prompt and private.source_session_id not in prompt
        return json.dumps(
            {
                "events": [
                    {
                        "scene": "@{u-1}遇到相册打不开的问题，@{self@example}答应帮忙检查",
                        "evidence": [1, 2],
                    }
                ]
            }
        )

    [draft] = await extract(rows, CFG, model)
    assert (
        draft.subject == "dialogue"
        and draft.text == "小禾遇到相册打不开的问题，我答应帮忙检查"
    )


async def test_short_summary_is_searchable_by_verified_topic_and_each_speakers_day(db):
    midnight = datetime(2026, 5, 14, tzinfo=ZoneInfo("Asia/Shanghai")).timestamp()

    def start(c):
        for i, (who, label, text) in enumerate(
            (
                (ASK, "小禾", "Blender 的模型在星河工坊导出失败，有人能看看吗"),
                (OTHER, "小杨", "我在用 Houdini 做流体效果"),
                (HELP, "小何", "试试先清理一下缓存吧"),
            )
        ):
            # The source window is one UTC day. The requester later views it
            # across local midnight in a different timezone.
            assert queue.capture(
                c, who, str(i), text, midnight - 1 + i, CFG, label=label, zone="UTC"
            )
        assert queue.schedule(c, ASK.window, midnight + 2, CFG, force=True)
        return queue.claim(c, extraction=True, now=midnight + 2, config=CFG)

    job = await db.write(start)
    calls = []

    async def model(prompt):
        calls.append(prompt)
        return json.dumps(
            {
                "events": [
                    {
                        "scene": "@{u-1}求助排查模型导出故障，@{u-2}建议清理缓存",
                        "evidence": [1, 3],
                        "keywords": [
                            "Blender",
                            "星河工坊",
                            "Houdini",
                            "Maya",
                            "12345678",
                        ],
                    }
                ]
            }
        )

    drafts = await extract(job["messages"], CFG, model)
    assert len(calls) == 1 and len(drafts) == 1
    assert (
        await db.write(
            lambda c: queue.commit_batch(c, job, drafts, CFG, now=midnight + 3)
        )
        == 1
    )

    def inspect(c):
        text = c.execute("SELECT text FROM memories").fetchone()[0]
        assert "Blender" not in text and "星河工坊" not in text
        assert not c.execute("SELECT 1 FROM evidence WHERE text<>''").fetchone()
        assert (
            c.execute(
                "SELECT COUNT(*) FROM memory_topics WHERE typeof(token)='blob'"
            ).fetchone()[0]
            == 2
        )
        return c.execute("SELECT uid FROM evidence WHERE message_id='0'").fetchone()[0]

    uid = await db.read(inspect)
    engine = RecallEngine(db, SimpleNamespace(fingerprint=lambda: ""), CFG)

    async def lookup(question, who=ASK, **options):
        return await engine.search(
            Access(who, CFG, zone="Asia/Shanghai"),
            question,
            now=midnight + 120,
            explicit=True,
            **options,
        )

    for question in ("上次 BLENDER 怎么了", "星河工坊怎么了"):
        result = await lookup(question)
        assert "清理缓存" in result["text"] and "主题词" in result["paths"]
    assert (await lookup("昨天我提过 Blender 吗"))["selected"]
    assert not (await lookup("昨天我在群里说了什么", HELP))["selected"]
    assert (await lookup("今天我在群里说了什么", HELP))["selected"]
    for question in (
        "Houdini 怎么了",
        "Maya 怎么了",
        "Blender 价格多少",
        "Blender 工单 5080",
        "BlenderPlus 怎么了",
    ):
        assert not (await lookup(question))["selected"]
    assert (await lookup("Blender 怎么了", OTHER))["selected"]
    assert (
        await lookup(
            "Blender 怎么了",
            replace(
                ASK, group_id="other", source_session_id="adapter:GroupMessage:other"
            ),
        )
    )["selected"]
    await db.write(lambda c: revoke(c, [uid]))
    assert not await db.read(
        lambda c: c.execute("SELECT 1 FROM memory_topics").fetchall()
    )
    assert not (await lookup("上次 BLENDER 怎么了"))["selected"]


async def test_standalone_event_and_plan_can_share_the_same_message():
    message = Message(
        3,
        "周日去公园野餐的时间改到下午三点吧，上午场地要维护",
        AT,
        identity=OTHER,
        label="小夏",
    )
    scene = "@{u-3}提议周日公园野餐改到下午三点，因上午场地维护"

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
    results = await extract([message], CFG, reply)
    assert {result.kind for result in results} == {"plan", "episode"}
    plan = next(result for result in results if result.kind == "plan")
    assert plan.target_time is None
    note = "周日公园野餐改到下午三点，上午场地维护，尚待确认"
    results = await extract([message], CFG, reply)
    assert {result.kind for result in results} == {"plan", "episode"}
    assert all(result.evidence_ids == (3,) for result in results)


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
                        "note": "@{u-1}的报告截止日由周五延至下周一，计划周日写完，尚未确认完成",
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
    assert draft.target_time == ("day", "Asia/Shanghai")
    assert draft.event_at == datetime(2026, 12, 20, tzinfo=zone).timestamp()
    for uncertain in (replace(msg, clock_known=False), replace(msg, zone="invalid")):
        [relative] = await extract([uncertain], CFG, model)
        assert "周五延至下周一" in relative.text and "计划周日写完" in relative.text
        assert relative.event_at == at
        assert relative.target_time is None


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


async def test_bad_field_cannot_discard_disjoint_clauses_in_either_order():
    msg = Message(1, "我平时不喝咖啡。我现在住在杭州", AT, identity=ASK)
    habit = {
        "evidence": 1,
        "kind": "preference",
        "note": "对方平时不喝咖啡",
        "attribute": "preference.drink",
        "value": "咖啡",
        "polarity": -1,
    }
    bad = {
        "evidence": 1,
        "kind": "profile",
        "note": "对方现在住在杭州",
        "attribute": "profile.location",
        "value": "杭州",
    }
    answers = []

    async def model(_):
        return json.dumps({"facts": answers})

    for proposals in ([habit, bad], [bad, habit], [bad, habit, bad]):
        answers[:] = proposals
        stats = ExtractionStats()
        [result] = await extract([msg], CFG, model, stats=stats)
        assert result.value == "咖啡" and result.polarity == -1
        assert stats.omitted_parts == 1 and not stats.invalid_sources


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
        "scene": "@{u-1}明天已完成报告",
        "evidence": [1],
        "plan_status": "completed",
    }

    async def model(_):
        return json.dumps({"events": [candidate]})

    candidate.update(
        scene="@{u-1}计划明日写完报告，尚未确认完成", plan_status="pending"
    )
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


async def _commit_plan(
    db, index, body, when, status="pending", *, scene=False, who=ASK
):
    at = AT + index
    config = {**CFG, "batch_messages": 1}

    def claim(c):
        assert queue.capture(
            c, who, str(index), "我" + body, at, config, zone="Asia/Shanghai"
        )
        return queue.claim(c, extraction=True, now=at + 1, config=config)

    async def model(_):
        item = {"evidence": [1], "time": when, "plan_status": status}
        if scene:
            item["scene"] = "@{" + who.user_id + "}" + body
            return json.dumps({"events": [item]})
        item.update(kind="plan", note=body, value="交报告")
        return json.dumps({"facts": [item]})

    job = await db.write(claim)
    drafts = await extract(job["messages"], config, model)
    counts = WriteCounts()
    assert (
        await db.write(
            lambda c: queue.commit_batch(
                c, job, drafts, config, counts=counts, now=at + 2
            )
        )
        == 1
    )
    return counts


async def test_cancelled_event_closes_only_the_matching_speakers_plan(db):
    when = "明天下午三点"
    for i, who in enumerate((ASK, HELP)):
        await _commit_plan(db, i, f"计划{when}交报告", when, scene=True, who=who)
    counts = await _commit_plan(
        db, 3, f"已取消{when}交报告的计划", when, "cancelled", scene=True
    )
    assert counts.revised == 1
    rows = await db.read(
        lambda c: [dict(r) for r in c.execute("SELECT * FROM memories ORDER BY id")]
    )
    first, other, last = rows
    assert first["state"] == "superseded" and first["revision"] == 2
    assert other["state"] == "active" and other["revision"] == 1
    assert last["supersedes"] == first["id"] and last["plan_status"] == "cancelled"


@pytest.mark.parametrize("scene", [True, False])
async def test_same_day_reschedule_distinguishes_parallel_occurrences(db, scene):
    early, late = "明天下午三点", "明天下午五点"
    await _commit_plan(db, 1, f"计划{early}交报告", early)
    changed = await _commit_plan(db, 2, f"改为{late}交报告", late)
    assert changed.revised == 1 and not changed.merged
    again = await _commit_plan(db, 3, f"计划{late}交报告", late)
    assert again.merged == 1
    extra = await _commit_plan(db, 4, f"计划{early}交报告", early)
    assert extra.added == 1
    live = await db.read(
        lambda c: [
            tuple(r)
            for r in c.execute(
                "SELECT event_at,precision FROM memories m JOIN memory_targets t "
                "ON t.memory_id=m.id WHERE state='active' ORDER BY m.id"
            )
        ]
    )
    assert [
        (datetime.fromtimestamp(at, ZoneInfo("Asia/Shanghai")).hour, p)
        for at, p in live
    ] == [(17, "minute"), (15, "minute")]
    await _commit_plan(
        db, 5, f"取消了{early}交报告的计划", early, "cancelled", scene=scene
    )
    assert await db.read(
        lambda c: [
            r[0]
            for r in c.execute(
                "SELECT event_at FROM memories WHERE state='active' AND plan_status='pending'"
            )
        ]
    ) == [live[0][0]]
    engine = RecallEngine(db, SimpleNamespace(fingerprint=lambda: ""), CFG)
    for question in ("我的交报告安排都有哪些", "我的交报告计划现在怎么样了"):
        result = await engine.search(Access(ASK, CFG), question, now=AT + 10)
        assert "下午五点" in result["text"]


async def test_ambiguous_plan_change_invalidates_refs_without_guessing(db):
    for i, when in enumerate(("明天下午三点", "明天下午五点")):
        await _commit_plan(db, i, f"计划{when}交报告", when)
    await _commit_plan(db, 3, "取消了交报告的计划", "", "cancelled", scene=True)
    assert await db.read(
        lambda c: [
            tuple(row)
            for row in c.execute(
                "SELECT revision,state FROM memories WHERE plan_status='pending'"
            )
        ]
    ) == [(2, "active"), (2, "active")]


async def test_weekend_plan_is_searchable_without_a_confirmed_saturday_deadline():
    zone = ZoneInfo("Asia/Shanghai")
    at = datetime(2026, 12, 19, 10, tzinfo=zone).timestamp()
    for when in ("下周末", "下星期末下午三点", "下礼拜末", "下周日"):
        msg = Message(10, f"我计划{when}爬山", at, identity=ASK, zone=zone.key)

        async def model(_, when=when):
            return json.dumps(
                {
                    "events": [
                        {
                            "evidence": [1],
                            "time": when,
                            "plan_status": "pending",
                            "scene": "@{u-1}计划" + when + "爬山",
                        }
                    ]
                }
            )

        [draft] = await extract([msg], CFG, model)
        if when == "下周日":
            assert draft.target_time == ("day", zone.key)
            assert draft.event_at == datetime(2026, 12, 27, tzinfo=zone).timestamp()
        else:
            assert draft.target_time is None
            assert when in draft.text
            assert datetime.fromtimestamp(draft.event_at, zone).day == 26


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
    shared = CFG.copy()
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
    assert (
        "小周"
        in (
            await engine.search(
                Access(visitor, CFG), "小周吃辣吗", now=AT + 4, explicit=True
            )
        )["text"]
    )
    own_policy = {**CFG, "default_scope": "user"}
    outsider = await engine.search(
        Access(OTHER, own_policy), "小周有什么忌口", now=AT + 4, explicit=True
    )
    assert "小周" not in outsider["text"]
    item["target"] = "其他人"
    [unmatched] = await extract(job["messages"], CFG, model)
    assert unmatched.subject == "reported" and not unmatched.subject_name
    assert unmatched.evidence_ids == draft.evidence_ids
    item.update(target="小周", note=f"据@{{{ASK.user_id}}}说，小周不吃辣")
    [attributed] = await extract(job["messages"], CFG, model)
    assert attributed.text == "据小林说，小周不吃辣"
    assert attributed.subject == "reported" and attributed.subject_name == "小周"


async def test_event_optional_hint_and_repeated_evidence_do_not_fail_the_window():
    at = datetime.fromisoformat("2026-12-18T20:00:00+08:00").timestamp()
    rows = [
        Message(1, "我昨天把木头雕成小船了", at, identity=ASK, zone="Asia/Shanghai"),
        Message(
            2, "我帮你把小船涂上颜色了", at + 1, identity=HELP, zone="Asia/Shanghai"
        ),
    ]

    async def model(_):
        return json.dumps(
            {
                "events": [
                    {
                        "evidence": [1, 2, 2],
                        "scene": "@{u-1}昨天雕刻小船，@{u-2}帮忙上色",
                        "time": "不确定",
                    },
                    {"evidence": [], "scene": "@{u-1}制作了木头小船", "time": "明年"},
                ]
            }
        )

    stats = ExtractionStats()
    drafts = await extract(rows, CFG, model, stats=stats)
    assert drafts and not stats.reasons
    assert any("2026-12-17" in d.text for d in drafts)


async def test_independent_events_share_message_ids_and_unrelated_time_is_not_added():
    at = datetime(2026, 12, 20, 16, tzinfo=ZoneInfo("Asia/Shanghai")).timestamp()
    one = Message(
        1, "我今天完成了模型绘图。平时喜欢种花", at, identity=ASK, zone="Asia/Shanghai"
    )
    two = Message(
        2,
        "摄影展报名成功，报告的图表也改完了",
        at + 2,
        identity=ASK,
        zone="Asia/Shanghai",
    )
    output = {
        "facts": [
            {"evidence": 1, "kind": "episode", "note": "完成模型绘图"},
            {"evidence": 1, "kind": "fact", "note": "平日爱好园艺"},
        ],
    }

    async def model(_):
        return json.dumps(output, ensure_ascii=False)

    stats = ExtractionStats()
    drafts = await extract([one], CFG, model, stats=stats)
    assert len(drafts) == 2 and not stats.reasons
    assert all(d.evidence_ids == (1,) for d in drafts)
    assert "2026" not in drafts[1].text
    output = {
        "events": [{"evidence": [1], "scene": "@{u-1}完成模型绘图"}],
        "facts": [
            {
                "evidence": [1],
                "kind": "preference",
                "note": "喜欢种花",
                "attribute": "preference.like",
                "value": "种花",
            },
        ],
    }
    mixed = await extract([one], CFG, model)
    assert {d.kind for d in mixed} == {"preference", "episode"}
    output = {
        "events": [
            {"evidence": [1, 2], "scene": "@{u-1}报名摄影展"},
            {"evidence": [1, 2], "scene": "@{u-1}完成模型绘图和图表调整"},
            {"evidence": [1, 2], "scene": "@{u-1}报名摄影展"},
        ]
    }
    stats = ExtractionStats()
    events = await extract([one, two], CFG, model, stats=stats)
    assert len(events) == 2 and stats.covered == 1 and not stats.reasons
    assert all(d.evidence_ids == (1, 2) for d in events)


async def test_distinct_overlapping_events_commit_once_with_shared_sources(db):
    config = {**CFG, "batch_messages": 2}

    def collect(c):
        assert queue.capture(
            c, ASK, "first", "我报名了摄影展，还在准备报告", AT, config
        )
        assert queue.capture(
            c,
            HELP,
            "second",
            "我周末去帮你布置展位，报告的图表也改好了",
            AT + 1,
            config,
        )
        return queue.claim(c, extraction=True, now=AT + 2, config=config)

    job = await db.write(collect)

    async def model(_):
        return json.dumps(
            {
                "events": [
                    {
                        "evidence": [1, 2],
                        "scene": "@{u-1}报名摄影展，@{u-2}答应布置展位",
                    },
                    {"evidence": [1, 2], "scene": "@{u-1}准备报告，@{u-2}完成图表调整"},
                ]
            }
        )

    stats = ExtractionStats()
    drafts = await extract(job["messages"], config, model, stats=stats)
    assert len(drafts) == 2 and not stats.reasons
    assert (
        await db.write(
            lambda c: queue.commit_batch(
                c, job, drafts, config, stats=stats, now=AT + 3
            )
        )
        == 2
    )
    assert (
        await db.write(lambda c: queue.commit_batch(c, job, drafts, config, now=AT + 4))
        == 0
    )
    assert (
        await db.read(
            lambda c: c.execute("SELECT count(*) FROM memories").fetchone()[0]
        )
        == 2
    )
    assert await db.read(
        lambda c: tuple(
            c.execute(
                "SELECT count(*),count(DISTINCT evidence_id) FROM memory_evidence"
            ).fetchone()
        )
    ) == (4, 2)
