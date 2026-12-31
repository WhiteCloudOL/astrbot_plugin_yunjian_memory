"""Regression coverage for temporal meaning and the final authorization barrier."""

import asyncio
import json
import time
from dataclasses import replace
from datetime import datetime
from types import SimpleNamespace

import pytest

from yun.access import Access, Identity
from yun.config import DEFAULTS
from yun.recall import (
    RecallEngine,
    check_indexes,
    count_tokens,
    match_text,
    rebuild_text,
)
from yun.recall.query import analyze
from yun.recall.schema import install
from yun.records import checked, erase, remember, rescope, source
from yun.write import Draft

NOW = datetime(2026, 12, 17, 14).timestamp()
DAY = 86400
ME = Identity("qq", "device", "bot", "rain", "alice", "", "window", "session")
OWN = Access(ME, DEFAULTS)


def save(
    c, key, body, *, who=ME, scope=None, at=NOW - DAY, claim="", kind="fact", **fields
):
    """Store a real sanitized source message and one proposal backed by it."""
    ref = source(c, who, key, body, at, processed=True)
    assert ref is not None
    draft = Draft(claim or body, kind, (ref.id,), **fields)
    return remember(c, who, draft, DEFAULTS, scope=scope, now=at)


class Review:
    """A deterministic provider for review, timeout and cancellation boundaries."""

    def __init__(self):
        self.verifier = "verify"
        self.scores = None
        self.answer = '{"keep":[0]}'
        self.reranks = []
        self.prompts = []
        self.started = asyncio.Event()
        self.resume = asyncio.Event()
        self.resume.set()

    def fingerprint(self):
        return ""

    def rerank_fingerprint(self):
        return "review"

    def deep_fingerprint(self):
        return self.verifier

    async def rerank(self, query, documents, *, persona_id, lab):
        self.reranks.append((tuple(documents), lab))
        self.started.set()
        await self.resume.wait()
        return [1.0] * len(documents) if self.scores is None else self.scores

    async def deep(self, prompt, *, persona_id, lab):
        self.prompts.append(prompt)
        return self.answer


async def test_group_impression_uses_exact_onebot_actor_and_current_group(db):
    requester = replace(
        ME,
        platform_id="aiocqhttp",
        user_id="1001",
        group_id="2001",
        source_session_id="device:GroupMessage:2001",
    )
    selected = replace(requester, user_id="1002")
    unrelated = replace(requester, user_id="1003")
    elsewhere = replace(
        selected, group_id="2002", source_session_id="device:GroupMessage:2002"
    )

    def seed(c):
        own = save(c, "own", "喜欢和朋友玩合作游戏", who=selected)
        save(c, "rumor", "有人说他已经成了职业选手", who=selected, subject="reported")
        save(c, "caption", "头像是一位蓝发少年", who=selected, subject="image")
        save(
            c,
            "alternate",
            "和另一个角色约好明天玩游戏",
            who=replace(selected, persona_id="alternate"),
            scope="bot",
        )
        save(c, "elsewhere", "其他群里的秘密任务", who=elsewhere)
        save(c, "namesake", "同名账号擅长画画", who=unrelated)
        return own

    own = await db.write(seed)
    engine = RecallEngine(db, Review(), DEFAULTS)
    result = await engine.search(
        Access(requester, DEFAULTS),
        "",
        group_id=requester.group_id,
        participant=selected.user_id,
        now=NOW,
    )
    assert result["intent"] == "群友印象"
    assert [row["id"] for row in result["selected"]] == [own]
    assert "喜欢和朋友玩合作游戏" in result["text"]
    assert "所问群友" in result["text"]
    refused = await engine.search(
        Access(requester, {**DEFAULTS, "deny_users": [selected.user_id]}),
        "",
        group_id=requester.group_id,
        participant=selected.user_id,
        now=NOW,
    )
    assert not refused["selected"]


@pytest.mark.parametrize(("group", "scope"), [("", "persona"), ("river", "group")])
async def test_raw_wording_follows_exact_grants_after_rescope_and_erasure(
    db, group, scope
):
    owner = replace(ME, group_id=group)
    user = replace(owner, user_id="guest")
    guest = Access(user, DEFAULTS.copy())
    across = Access(
        replace(owner, group_id="", conversation_id="window2", source_session_id="new"),
        DEFAULTS,
    )
    engine = RecallEngine(db, Review(), DEFAULTS)
    key = await db.write(
        lambda c: save(
            c,
            "a",
            "石桥照片只给青竹看，取景在清晨。",
            who=owner,
            scope="user",
            claim="清晨拍了石桥照片。",
        )
    )
    query = "还记得石桥照片的原话吗？"
    original = await engine.search(across, query, now=NOW)
    assert "石桥" in original["text"]
    assert "青竹" not in json.dumps(original, ensure_ascii=False)
    assert not original["paths"].get("原文")
    assert not (await engine.search(guest, query, now=NOW))["paths"]
    if group:
        assert not (await engine.search(Access(owner, DEFAULTS), query, now=NOW))[
            "text"
        ]
    admin = Access(owner, DEFAULTS, admin=True)
    await db.write(lambda c: rescope(c, checked(c, admin, key), scope, DEFAULTS))
    for _ in range(2):
        result = await engine.search(guest, query, now=NOW, lab=True)
        assert "石桥" in result["text"]
        assert "青竹" not in json.dumps(result, ensure_ascii=False)
        assert not result["paths"].get("原文")
    assert any(result["cache"].values())
    await db.write(lambda c: rescope(c, checked(c, admin, key), "user", DEFAULTS))
    assert not (await engine.search(guest, query, now=NOW, lab=True))["text"]
    assert (await engine.search(across, query, now=NOW))["text"] == original["text"]
    await db.write(lambda c: erase(c, [key]))
    assert not (await engine.search(across, query, now=NOW))["paths"]
    assert not any((await check_indexes(db)).values())


async def test_calendar_value_in_profile_question_never_selects_superseded_birthdate(
    db,
):
    def populate(conn):
        for age, day in ((3, 2), (1, 5)):
            value = f"五月{day}号"
            save(
                conn,
                str(day),
                "我的生日是" + value,
                kind="profile",
                at=NOW - age * DAY,
                event_at=datetime(2026, 5, day).timestamp(),
                attribute="profile.birthday",
                value=value,
            )

    await db.write(populate)
    engine = RecallEngine(db, Review(), DEFAULTS)
    reply = await engine.search(OWN, "我的生日是五月几号？", now=NOW)
    assert "五月5号" in reply["text"]
    assert "五月2号" not in json.dumps(reply, ensure_ascii=False)
    history = analyze(
        "五月我说过自己的生日是哪天？",
        now=NOW,
        limit=500,
        recent=(),
        explicit=False,
        start=None,
        end=None,
    )
    assert history.mention and history.historical


async def test_short_resolution_question_reuses_the_topic_but_not_a_new_question(db):
    target = await db.write(
        lambda c: save(c, "music", "音乐播放总是卡顿，换掉声卡驱动后恢复了")
    )
    await db.write(lambda c: save(c, "door", "门锁故障最后解决了，重新换了锁芯"))
    engine = RecallEngine(db, Review(), DEFAULTS)
    try:
        prior = ["音乐播放时卡顿"]
        follow = await engine.search(OWN, "最后怎么解决的？", recent=prior, now=NOW)
        assert follow["query"] == prior[-1] + " 最后怎么解决的？"
        assert [hit["id"] for hit in follow["selected"]] == [target]
        changed = await engine.search(OWN, "怎么换门锁？", recent=prior, now=NOW)
        assert changed["query"] == "怎么换门锁？"
        assert all(hit["id"] != target for hit in changed["selected"])
        dated = await engine.search(OWN, "昨天怎么处理的？", recent=prior, now=NOW)
        assert dated["query"] == "昨天怎么处理的？"
        for topic, question in (
            ("摄影社例会改期", "改到几点了？"),
            ("新书封面设计", "什么风格的？"),
        ):
            more = await engine.search(OWN, question, recent=[topic], now=NOW)
            assert more["query"] == topic + " " + question
        switched = await engine.search(OWN, "改到哪家店了？", recent=prior, now=NOW)
        assert switched["query"] == "改到哪家店了？"
    finally:
        await engine.stop()


async def test_routines_and_intentions_in_event_summaries_are_not_task_lists(db):
    def seed(c):
        return [
            save(c, key, body, kind="summary", subject="interaction")
            for key, body in (
                ("schedule", "青竹分享了日程表，专注工作都放在上午"),
                ("future", "林叶把旅行照片存在硬盘上，准备再上传一份到网盘"),
            )
        ]

    work, backup = await db.write(seed)
    engine = RecallEngine(db, Review(), DEFAULTS)
    try:
        for question, target in (
            ("青竹平时什么时候安排专注工作？", work),
            ("林叶打算怎么备份旅行照片？", backup),
        ):
            result = await engine.search(OWN, question, now=NOW)
            assert [r["id"] for r in result["selected"]] == [target]
        pending = await engine.search(OWN, "我有哪些待办没完成？", now=NOW)
        assert not pending["selected"]
    finally:
        await engine.stop()


async def test_progress_spans_topics_and_overdue_rows_cannot_return_in_history(db):
    early = await db.write(
        lambda c: save(c, "park", "野餐地点选在了湖边公园", kind="episode")
    )
    late = await db.write(
        lambda c: save(c, "basket", "野餐餐具已经备齐", kind="episode")
    )
    engine = RecallEngine(db, Review(), DEFAULTS)
    try:
        question = "野餐地点和餐具分别有什么进展？"
        result = await engine.search(OWN, question, now=NOW)
        assert {hit["id"] for hit in result["selected"]} == {early, late}
        due = NOW + (DEFAULTS["experience_days"] - 1) * DAY
        expired = await engine.search(
            OWN, "以前的野餐地点在哪里？", now=due, explicit=True
        )
        assert not expired["selected"] and not expired["candidates"]
    finally:
        await engine.stop()


async def test_current_history_comparison_followup_and_read_only_lab(db):
    before = await db.write(
        lambda c: save(
            c,
            "a",
            "我一直喜欢喝奶茶。",
            at=NOW - 20 * DAY,
            kind="preference",
            attribute="preference.drink",
            value="奶茶",
        )
    )
    after = await db.write(
        lambda c: save(
            c,
            "b",
            "我现在改喝咖啡了。",
            kind="preference",
            attribute="preference.drink",
            value="咖啡",
        )
    )
    version = db.version
    engine = RecallEngine(db, Review(), DEFAULTS)
    current = await engine.search(OWN, "现在我常喝什么？", now=NOW, lab=True)
    assert [r["id"] for r in current["selected"]] == [after]
    assert "奶茶" not in json.dumps(current, ensure_ascii=False)
    old = await engine.search(OWN, "以前我喜欢喝什么？", now=NOW)
    assert old["selected"][0]["id"] == before
    assert "已替代" in old["text"]
    assert "已替代" in old["selected"][0]["rendered"]
    assert "- " + old["selected"][0]["rendered"] + "\n" in old["text"]
    pair = await engine.search(OWN, "我以前和现在喝的有什么变化？", now=NOW)
    assert pair["text"].index("奶茶") < pair["text"].index("咖啡")
    follow = await engine.search(
        OWN, "然后呢？", recent=["我现在喝什么？", "好的"], now=NOW
    )
    assert "咖啡" in follow["text"] and "奶茶" not in follow["text"]
    assert not (await engine.search(OWN, "晚安！", now=NOW))["tokens"]
    assert db.version == version
    assert not await db.read(
        lambda c: c.execute("SELECT sum(reinforcements) FROM memories").fetchone()[0]
    )


@pytest.mark.parametrize(
    ("phrase", "first", "last"),
    [
        ("上周末", "2026-12-12", "2026-12-14"),
        ("去年十一月", "2025-11-01", "2025-12-01"),
        ("上周五", "2026-12-11", "2026-12-12"),
        ("十一月最后一天", "2026-11-30", "2026-12-01"),
        ("2024年2月末", "2024-02-29", "2024-03-01"),
        ("上个月", "2026-11-01", "2026-12-01"),
        ("十二月四日", "2026-12-04", "2026-12-05"),
        ("1960天前", "2021-08-05", "2021-08-06"),
        ("上周一到周三", "2026-12-07", "2026-12-10"),
        ("从12月1日至3日", "2026-12-01", "2026-12-04"),
        ("三天前到昨天", "2026-12-14", "2026-12-17"),
        ("2026-12-09 至 2026-12-10", "2026-12-09", "2026-12-11"),
    ],
)
def test_calendar_intervals_are_local_and_half_open(phrase, first, last):
    q = analyze(
        phrase + "我提过的城市",
        now=NOW,
        recent=(),
        limit=500,
        explicit=False,
        start=None,
        end=None,
    )
    assert q.mention and q.historical
    assert (q.start, q.end) == tuple(
        datetime.fromisoformat(d).timestamp() for d in (first, last)
    )


async def test_future_days_select_only_the_matching_plan(db):
    engine = RecallEngine(db, Review(), DEFAULTS)
    for days, label in enumerate(("参加排练", "去图书馆", "准备展览"), 1):
        await db.write(
            lambda c, days=days, label=label: save(
                c,
                str(days),
                label,
                kind="plan",
                plan_status="pending",
                event_at=NOW + days * DAY - 6 * 3600,
            )
        )
    for phrase, expected in (
        ("明早", "参加排练"),
        ("后天", "去图书馆"),
        ("大后天", "准备展览"),
    ):
        result = await engine.search(OWN, f"我{phrase}有什么安排？", now=NOW)
        assert [item["text"] for item in result["selected"]] == [expected]


async def test_event_and_mention_use_distinct_authoritative_times(db):
    engine = RecallEngine(db, Review(), DEFAULTS)
    await db.write(
        lambda c: save(
            c,
            "a",
            "我去龙泉看了陶器。",
            kind="episode",
            at=NOW - 22 * DAY,
            event_at=NOW - 3 * DAY,
        )
    )
    then = await engine.search(OWN, "上个月我提到的陶器", now=NOW)
    assert "龙泉" in then["text"]
    assert not (await engine.search(OWN, "上个月我在哪里看陶器？", now=NOW))["text"]
    assert (
        "龙泉" in (await engine.search(OWN, "三天前我在哪里看陶器？", now=NOW))["text"]
    )
    assert not (await engine.search(OWN, "陶器", now=NOW, end=NOW - 3 * DAY))["text"]


async def test_interaction_history_is_not_an_identity_or_a_standing_schedule(db):
    def populate(c):
        save(c, "event", "昨天给你修好了收音机", kind="episode", subject="interaction")
        save(
            c,
            "address",
            "我记得你原来叫小竹",
            kind="episode",
            subject="interaction",
            attribute="episode.address",
            value="小竹",
        )
        save(c, "schedule", "今天没课，也不用加班", kind="status", at=NOW - 3600)
        save(c, "health", "今天感冒了", kind="status", at=NOW - 1800)

    await db.write(populate)
    engine = RecallEngine(db, Review(), DEFAULTS)
    old = await engine.search(OWN, "你以前叫啥？", now=NOW)
    assert "小竹" in old["text"] and "旧称" in old["text"] and len(old["selected"]) == 1
    for question in ("我叫什么？", "你还记得你现在叫什么吗？", "我明天有什么安排？"):
        assert not (await engine.search(OWN, question, now=NOW))["text"]
    recap = await engine.search(OWN, "我们上次聊了什么？", now=NOW)
    assert "收音机" in recap["text"]
    today = await engine.search(OWN, "我今天有什么安排？", now=NOW)
    assert "没课" in today["text"] and "感冒" not in today["text"]


async def test_prompt_budget_covers_markup_and_rejects_tool_instructions(db):
    engine = RecallEngine(db, Review(), DEFAULTS)
    await db.write(lambda c: save(c, "a", "石桥作品名是 <云&月> 🎨。"))
    await db.write(lambda c: save(c, "b", "石桥作品在 https://example.invalid/stone。"))
    result = await engine.search(OWN, "石桥作品名是什么？", now=NOW)
    assert "&lt;云&amp;月&gt;" in result["text"]
    assert result["selected"][0]["rendered"] in result["text"]
    assert "https:" not in result["text"]
    assert (
        result["tokens"] == count_tokens(result["text"]) == len(result["text"].encode())
    )
    assert result["estimated"]
    small = await engine.search(
        OWN, "石桥作品名是什么？", max_tokens=result["tokens"] - 1, now=NOW
    )
    assert not small["selected"] and not small["text"] and not small["tokens"]

    # Detailed questions must reach the configured budget, but the lab or
    # the remaining budget of a tool can only lower it, including to zero.
    question = "详细回顾一下石桥作品的来龙去脉"
    assert (await engine.search(OWN, question, now=NOW))["budget"] == 2048
    deep = RecallEngine(db, Review(), {**DEFAULTS, "max_tokens": 4096})
    for request, expected in ((None, 4096), (5500, 4096), (635, 635), (0, 0)):
        trace = await deep.search(OWN, question, budget=request, now=NOW)
        assert trace["budget"] == expected
        assert trace["tokens"] <= expected
    assert result["budget"] < 2048


async def test_legacy_technical_moods_are_excluded_without_mutating_the_record(db):
    engine = RecallEngine(db, Review(), DEFAULTS)
    old = await db.write(
        lambda c: save(c, "old", "我先看看程序崩溃前的输出", kind="emotion")
    )
    result = await engine.search(
        OWN, "还记得程序崩溃前的输出吗？", explicit=True, now=NOW
    )
    assert not result["text"]
    assert any(
        c["id"] == old and "技术故障" in c["reason"] for c in result["candidates"]
    )
    assert (await db.read(lambda c: checked(c, OWN, old)))["state"] == "active"


async def test_custom_review_and_context_keep_prompts_separate_and_budgeted(db):
    reviewer = Review()
    settings = {
        **DEFAULTS,
        "deep_llm": True,
        "prompt_verify": "优先核对地点 {question}",
        "prompt_inject": "自然引用 <材料>，不猜测",
    }
    engine = RecallEngine(db, reviewer, settings)
    await db.write(lambda c: save(c, "a", "石桥照片使用了青色滤镜。"))
    await db.write(lambda c: save(c, "b", "石桥照片使用了红色滤镜。"))
    question = "详细说说我的石桥照片用了哪些滤镜？"
    result = await engine.search(OWN, question, mode="deep", now=NOW)
    [prompt] = reviewer.prompts
    assert "优先核对地点 {question}" in prompt and "只使用候选" in prompt
    assert "自然引用" not in prompt and "优先核对" not in result["text"]
    assert "自然引用 &lt;材料&gt;" in result["text"]
    assert "结合当前请求和人设自主决定是否引用及披露方式" in result["text"]
    assert result["tokens"] <= result["budget"] and len(result["selected"]) == 1
    settings["prompt_inject"] = "很长的提示" * 40
    limited = await engine.search(
        OWN, question, mode="keyword", now=NOW, max_tokens=130
    )
    assert not limited["selected"] and not limited["text"]


async def test_verification_reuses_only_identical_live_evidence_and_model(db):
    reviewer = Review()
    settings = {**DEFAULTS, "deep_llm": True}
    engine = RecallEngine(db, reviewer, settings)
    await db.write(lambda c: save(c, "a", "石桥照片使用了青色滤镜。"))
    await db.write(lambda c: save(c, "b", "石桥照片使用了红色滤镜。"))

    async def search(**options):
        return await engine.search(
            OWN, "详细说说我的石桥照片用了哪些滤镜？", mode="deep", now=NOW, **options
        )

    first, second = await asyncio.gather(search(), search())
    assert first["text"] == second["text"] and first["selected"]
    assert len(reviewer.prompts) == 1
    assert (await search())["cache"]["模型校验"]
    assert not (await search(lab=True))["cache"]["模型校验"]
    settings["prompt_verify"] = "只选已确认的内容"
    assert not (await search())["cache"]["模型校验"]
    reviewer.verifier = "another"
    reviewer.answer = '{"keep":[]}'
    assert not (await search())["text"]
    assert (await search())["cache"]["模型校验"]
    assert len(reviewer.prompts) == 4
    await db.write(lambda c: erase(c, [first["selected"][0]["id"]]))
    reviewer.answer = '{"keep":[0]}'
    refreshed = await search()
    assert len(reviewer.prompts) == 5 and refreshed["text"] != first["text"]
    assert refreshed["selected"][0]["id"] != first["selected"][0]["id"]


async def test_review_decodes_one_fenced_verdict_without_caching_duplicate_keys(db):
    """Reject ambiguous decisions, but honor a JSON-fenced empty selection."""
    reviewer = Review()
    engine = RecallEngine(db, reviewer, {**DEFAULTS, "deep_llm": True})
    await db.write(lambda c: save(c, "a", "石桥照片使用了青色滤镜。"))
    question = "详细说说我的石桥照片用了哪些滤镜？"
    for malformed in ('{"keep":[0],"keep":[]}', '{"keep":[ , ]}'):
        reviewer.answer = malformed
        rejected = await engine.search(OWN, question, mode="deep", now=NOW)
        assert rejected["degraded"] and rejected["text"]
    reviewer.answer = '```json\n{"keep":[]}\n```'
    vetoed = await engine.search(
        OWN, question, mode="deep", now=NOW, deadline=time.perf_counter() + 2
    )
    assert not vetoed["degraded"] and not vetoed["text"]
    assert vetoed.get("skip_fallback") is True
    cached = await engine.search(
        OWN, question, mode="deep", now=NOW, deadline=time.perf_counter() + 2
    )
    assert cached["cache"]["模型校验"] and cached["skip_fallback"]
    assert len(reviewer.prompts) == 3


async def test_literal_names_disambiguate_and_closed_plans_stay_closed(db):
    engine = RecallEngine(db, Review(), DEFAULTS)

    def records(c):
        save(c, "a", "青山灯会的值班地点是古街。")
        save(c, "b", "青山灯会的徽章是纸船。")
        save(c, "c", "青山画展的徽章是墨竹。")
        save(c, "d", "本周计划去北桥看展。", kind="plan", plan_status="cancelled")
        save(c, "e", "本周计划去南山骑车。", kind="plan", plan_status="pending")

    await db.write(records)
    title = await engine.search(OWN, "「青山灯会」的徽章是什么？", now=NOW)
    assert "纸船" in title["text"] and "古街" not in title["text"]
    assert "墨竹" not in title["text"]
    assert not (await engine.search(OWN, "「青山运动会」的徽章是什么？", now=NOW))[
        "text"
    ]
    plans = await engine.search(OWN, "我还有什么计划没完成？", now=NOW)
    assert "南山" in plans["text"] and "北桥" not in plans["text"]


async def test_expiry_during_final_source_verification_rebuilds_only_visible_rows(
    db, monkeypatch
):
    first, second = await db.write(
        lambda c: (
            save(
                c, "a", "我喜欢喝奶茶", kind="preference", pinned=True, valid_to=NOW + 1
            ),
            save(c, "b", "我喜欢喝柠檬水", kind="preference", pinned=True),
        )
    )
    clock = NOW
    monkeypatch.setattr(
        "yun.recall.engine.time",
        SimpleNamespace(time=lambda: clock, perf_counter=time.perf_counter),
    )

    async def verify(*, memories):
        nonlocal clock
        assert set(memories) == {first, second}
        await asyncio.sleep(0)
        clock = NOW + 1
        return True

    engine = RecallEngine(db, Review(), DEFAULTS, SimpleNamespace(verify=verify))
    question = "我喜欢喝什么？"
    current = await engine.search(OWN, question, mode="keyword", explicit=True)
    assert [s["id"] for s in current["selected"]] == [second]
    assert "奶茶" not in json.dumps(current, ensure_ascii=False)
    assert (
        "柠檬水" in current["text"]
        and count_tokens(current["text"]) == current["tokens"]
    )
    frozen = await engine.search(OWN, question, mode="keyword", now=NOW, explicit=True)
    assert {s["id"] for s in frozen["selected"]} == {first, second}
    clock = NOW
    history = await engine.search(
        OWN, "以前我喜欢喝什么？", mode="keyword", explicit=True
    )
    assert "已失效" in history["text"] and "奶茶" in history["text"]


async def test_rerank_rechecks_permission_between_model_and_delivery(db):
    state = 1
    access = Access(ME, DEFAULTS, epoch=state, current=lambda: state)
    review = Review()
    engine = RecallEngine(db, review, DEFAULTS)
    await db.write(lambda c: save(c, "a", "石桥写真采用了青色滤镜。"))
    await db.write(lambda c: save(c, "b", "石桥写真采用了红色滤镜。"))
    await db.write(
        lambda c: save(
            c,
            "c",
            "石桥写真采用了保密滤镜。",
            who=replace(ME, user_id="bob"),
            scope="user",
        )
    )
    review.resume.clear()
    task = asyncio.create_task(
        engine.search(access, "石桥写真滤镜", rerank=True, lab=True, now=NOW)
    )
    await asyncio.wait_for(review.started.wait(), 2)
    state += 1
    review.resume.set()
    result = await task
    assert review.reranks[0][1] and "保密" not in repr(review.reranks)
    assert result["degraded"] and not result["text"] and not result["candidates"]
    assert not (await engine.search(access, "石桥写真滤镜", now=NOW))["paths"]


async def test_remote_failures_return_only_valid_local_evidence(db):
    review = Review()
    engine = RecallEngine(
        db,
        review,
        {
            **DEFAULTS,
            "deep_llm": True,
            "rerank": True,
            "rerank_provider": "fake",
            "model_timeout": 0.025,
        },
    )
    await db.write(lambda c: save(c, "a", "石桥照片使用青色滤镜。"))
    await db.write(lambda c: save(c, "b", "石桥照片使用红色滤镜。"))
    question = "详细说说我的石桥照片用了哪些滤镜？"
    local = await engine.search(OWN, question, mode="keyword", now=NOW)
    assert local["selected"] and not review.reranks and not review.prompts
    review.scores = [float("nan"), 1.0]
    review.answer = '{"keep":[true],"claim":"从未记录"}'
    invalid = await engine.search(OWN, question, mode="deep", now=NOW)
    assert invalid["text"] == local["text"]
    assert len(invalid["degraded"]) == 2 and "从未记录" not in invalid["text"]
    review.answer = '{"keep":[]}'
    assert not (await engine.search(OWN, question, mode="deep", now=NOW))["text"]
    review.resume.clear()
    before_timeout = len(review.prompts)
    fallback = await engine.search(
        OWN, question, mode="deep", retrieval_ms=180, now=NOW
    )
    assert fallback["degraded"] and fallback["text"] == local["text"]
    assert len(review.prompts) == before_timeout


@pytest.mark.parametrize("fts", [True, False])
async def test_inverted_index_repair_handles_missing_and_deleted_rows(db, fts):
    if fts and not db.fts:
        pytest.skip("FTS5 unavailable")
    if not fts:

        def switch(c):
            c.execute("UPDATE recall_state SET fts=0")
            return install(c)

        db.fts = await db.write(switch)
    mid = await db.write(lambda c: save(c, "a", "雨巷计划试用 SwiftUI。"))
    engine = RecallEngine(db, Review(), DEFAULTS)
    query = "雨巷计划使用的 SwiftUI"
    where, params = match_text("雨巷 SwiftUI", db.fts)
    assert [mid] == await db.read(
        lambda c: [
            r[0]
            for r in c.execute(f"SELECT m.id FROM memories m WHERE {where}", params)
        ]
    )
    partial, args = match_text("iftU", db.fts)
    assert (
        await db.read(
            lambda c: c.execute(
                f"SELECT m.id FROM memories m WHERE {partial}", args
            ).fetchone()[0]
        )
        == mid
    )
    literal, args = match_text("%_", db.fts)
    assert not await db.read(
        lambda c: c.execute(
            f"SELECT m.id FROM memories m WHERE {literal}", args
        ).fetchone()
    )
    table = "recall_memory_fts" if db.fts else "recall_memory_terms"
    await db.write(lambda c: c.execute(f"DELETE FROM {table}").rowcount)
    assert (await check_indexes(db))["memory_missing"] == 1
    assert await rebuild_text(db, batch_size=1) == 1
    assert not any((await check_indexes(db)).values())
    restored = await engine.search(OWN, query, mode="keyword", now=NOW)
    assert restored["paths"]["全文"][0]["id"] == mid
    await db.write(lambda c: erase(c, [mid]))
    assert not any((await check_indexes(db)).values())
    assert not (await engine.search(OWN, query, mode="keyword", now=NOW))["text"]


async def test_named_subjects_cannot_be_answered_by_the_wrong_person_or_object(db):
    review = Review()
    engine = RecallEngine(db, review, {**DEFAULTS, "deep_llm": True})

    def seed(c):
        save(
            c,
            "a",
            "我喜欢喝椰汁。",
            kind="preference",
            attribute="preference.drink",
            value="椰汁",
        )
        save(c, "b", "我参加了南山越野赛。", kind="episode")
        save(
            c,
            "c",
            "我生日是九月初七。",
            kind="profile",
            attribute="profile.birthday",
            value="九月初七",
        )
        save(c, "d", "我发布了晨读项目。", kind="episode")
        save(c, "e", "我收到了纸质证书。", kind="episode")
        save(c, "f", "小安的相机用的是尼康", kind="fact")

    await db.write(seed)
    for question in (
        "我喜欢喝红茶吗？",
        "小林的生日是哪天？",
        "林晓的相机是什么牌子？",
        "你平时最喜欢喝什么？",
        "你的生日是哪天？",
        "我有没有参加过北山越野赛？",
        "我的灯塔项目什么时候发布？",
        "嗯嗯，收到啦",
    ):
        assert not (await engine.search(OWN, question, mode="deep", now=NOW))["text"]
    for question in ("你最近有些什么小习惯？", "你喜欢什么颜色？"):
        result = await engine.search(OWN, question, mode="deep", now=NOW)
        assert result["intent"] == "无需回忆" and not result["selected"]
    for question in ("你还记得小林喜欢喝什么吗？", "你喜欢喝什么？"):
        summary = await engine.search(
            OWN, "喜欢喝什么", question=question, explicit=True, now=NOW
        )
        assert not summary["selected"]
    affirmative = await engine.search(OWN, "我最喜欢喝什么？", mode="deep", now=NOW)
    assert "椰汁" in affirmative["text"]
    assert not review.prompts


async def test_same_second_profiles_prefer_the_active_session_without_rewriting(db):
    """Host timestamps have second precision even for independent sessions."""
    group = replace(ME, group_id="garden", source_session_id="room")
    for who, city in ((ME, "杭州"), (group, "成都")):
        await db.write(
            lambda c, who=who, city=city: save(
                c,
                city,
                "我住在" + city,
                who=who,
                kind="profile",
                attribute="profile.city",
                value=city,
            )
        )
    engine = RecallEngine(db, Review(), DEFAULTS)
    for who, city, other in ((ME, "杭州", "成都"), (group, "成都", "杭州")):
        result = await engine.search(
            Access(who, DEFAULTS), "我住在哪里？", mode="keyword", now=NOW
        )
        assert city in result["text"] and other not in result["text"]


async def test_deep_review_cannot_reinstate_an_older_cross_session_profile(db):
    group = replace(ME, group_id="garden", source_session_id="room")
    for who, city, age in ((ME, "杭州", 2), (group, "成都", 1)):
        await db.write(
            lambda c, who=who, city=city, age=age: save(
                c,
                city,
                "我住在" + city,
                who=who,
                kind="profile",
                attribute="profile.city",
                value=city,
                at=NOW - DAY * age,
            )
        )
    reviewer = Review()
    reviewer.answer = '{"keep":[1]}'
    engine = RecallEngine(db, reviewer, {**DEFAULTS, "deep_llm": True})
    for question in ("我住在哪里？", "你知道我现在住哪里吗？", "我目前住在哪座城市？"):
        result = await engine.search(OWN, question, mode="deep", now=NOW, rerank=True)
        assert "成都" in result["text"] and "杭州" not in result["text"]
    assert not reviewer.prompts and not reviewer.reranks
    prior = await engine.search(
        OWN, "我以前住哪里？", mode="keyword", now=NOW, end=NOW - DAY
    )
    assert "杭州" in prior["text"] and "成都" not in prior["text"]


async def test_other_members_public_profiles_do_not_override_the_speaker(db):
    me = replace(ME, group_id="garden")
    other = replace(me, user_id="other")
    await db.write(
        lambda c: save(
            c,
            "a",
            "我的生日是四月十日。",
            scope="group",
            who=other,
            kind="profile",
            attribute="profile.birthday",
            value="四月十日",
        )
    )
    await db.write(
        lambda c: save(
            c,
            "b",
            "我的生日是三月四日。",
            scope="group",
            who=me,
            kind="profile",
            attribute="profile.birthday",
            value="三月四日",
        )
    )
    engine = RecallEngine(db, Review(), DEFAULTS)
    result = await engine.search(
        Access(me, DEFAULTS), "群里我说过自己的生日是哪天？", now=NOW
    )
    assert "三月四日" in result["text"] and "四月十日" not in result["text"]


async def test_speaker_browse_and_continuation_share_event_bounds_not_display_names(db):
    engine = RecallEngine(db, Review(), DEFAULTS)
    first = await db.write(
        lambda c: save(
            c, "1", "我给山茶花拍了照。", at=NOW - 12 * DAY, event_at=NOW - 2 * DAY
        )
    )
    second = await db.write(lambda c: save(c, "2", "我在听民谣。", at=NOW - DAY))
    await db.write(
        lambda c: save(
            c,
            "3",
            "同名用户的私密资料。",
            who=replace(ME, user_id="b"),
            scope="persona",
        )
    )
    await db.write(
        lambda c: save(
            c,
            "4",
            "另一个群的山茶花。",
            who=replace(
                ME, group_id="another", user_id="another", source_session_id="room"
            ),
        )
    )
    result = await engine.search(OWN, "你还记得我吗？", now=NOW)
    assert (
        result["keywords"] == [] and result["selected"] and "同名" not in repr(result)
    )
    assert "另一个群" not in repr(result)
    result = await engine.search(
        OWN,
        "",
        speaker=True,
        summaries_only=True,
        now=NOW,
        start=NOW - 2 * DAY,
        end=NOW - DAY,
        excluded=(),
    )
    assert [r["id"] for r in result["selected"]] == [first]
    result = await engine.search(
        OWN, "", speaker=True, summaries_only=True, now=NOW, excluded=(first,)
    )
    assert [r["id"] for r in result["selected"]] == [second]
    assert not (await engine.search(OWN, "", now=NOW))["selected"]


async def test_other_sessions_is_an_additional_filter_on_authenticated_private_grants(
    db,
):
    """Keep ordinary and cross-window caches separate without widening the read boundary."""
    old = replace(ME, conversation_id="older")
    foreign = replace(
        old, source_session_id="webchat:other", conversation_id="elsewhere"
    )

    def populate(c):
        local = save(c, "now", "这次去听了音乐会")
        earlier = save(c, "older", "在小剧院排练", who=old)
        earlier2 = save(c, "elsewhere", "在美术馆看展览", who=foreign)
        save(c, "limited", "之前看了电影", who=old, scope="session")
        save(
            c,
            "public",
            "认识了新朋友",
            who=replace(old, user_id="bob"),
            scope="persona",
        )
        save(c, "group", "在群里讨论菜谱", who=replace(old, group_id="abc"))
        save(
            c,
            "persona",
            "写了一篇日志",
            who=replace(old, persona_id="sun"),
            scope="user",
        )
        save(c, "otherbot", "上台唱歌", who=replace(old, bot_id="another"))
        return local, earlier, earlier2

    local, earlier, earlier2 = await db.write(populate)
    opts = {**DEFAULTS, "mode": "keyword"}
    engine = RecallEngine(db, Review(), opts)

    async def ids(who=ME, policy=opts, other=True, excluded=()):
        result = await engine.search(
            Access(who, policy),
            "",
            speaker=True,
            other_sessions=other,
            excluded=excluded,
            summaries_only=True,
            now=NOW,
        )
        return {row["id"] for row in result["candidates"]}

    assert local in await ids(other=False)
    assert earlier in await ids(other=False)
    assert await ids() == {earlier2}
    assert await ids(excluded=(earlier,)) == {earlier2}
    assert local in await ids(other=False)
    assert (
        await ids(policy={**opts, "isolated_sessions": [foreign.source_session_id]})
        == set()
    )
    assert not await ids(policy={**opts, "isolated_sessions": [ME.source_session_id]})
    assert await ids(replace(ME, conversation_id="")) == {earlier2}
    assert not await ids(replace(ME, source_session_id=""))
    assert not await ids(replace(ME, user_id="bob"))


async def test_repeated_fact_removes_only_itself_and_keeps_deliberate_verification(db):
    engine = RecallEngine(db, Review(), DEFAULTS)
    one = await db.write(
        lambda c: save(
            c, "1", "石桥照片用了青色滤镜，拍于凌晨。", claim="石桥照片用了青色滤镜"
        )
    )
    two = await db.write(lambda c: save(c, "2", "石桥照片的作者是小柚。"))
    result = await engine.search(
        OWN, "石桥照片用了青色滤镜，石桥照片的作者是谁？", now=NOW, omit_echo=True
    )
    assert [r["id"] for r in result["selected"]] == [two]
    verification = await engine.search(
        OWN, "核实原话：石桥照片用了青色滤镜，对不对？", now=NOW, omit_echo=True
    )
    assert one in {r["id"] for r in verification["selected"]}
    assert "青色滤镜" in verification["text"] and "凌晨" not in repr(verification)
    abstract = await engine.search(
        OWN, "石桥照片的原话", now=NOW, explicit=True, summaries_only=True
    )
    assert "凌晨" not in repr(abstract)


async def test_group_recap_binds_source_speaker_and_follow_up_without_topic_words(db):
    me = replace(ME, platform_id="aiocqhttp")
    park = replace(
        me, group_id="123456", source_session_id="device:GroupMessage:123456"
    )
    lake = replace(
        me, group_id="234567", source_session_id="device:GroupMessage:234567"
    )
    cfg = DEFAULTS.copy()
    names = {park.group_id: "公园摄影丨周末活动", lake.group_id: "湖畔小屋☁️"}
    engine = RecallEngine(db, Review(), cfg, groups=lambda _: names)
    access = Access(me, cfg)

    def setup(c):
        first = save(c, "park", "小夏提出修复相册，工单 5080", who=park)
        second = save(c, "lake", "小夏发起徒步活动", who=lake)
        save(c, "new", "同名访客路过", who=replace(lake, user_id="bob"))
        save(c, "other", "小夏分享插件", who=me)
        return first, second

    first, second = await db.write(setup)
    question = "知道我在公园摄影群里说了啥嘛"

    async def ids(text, actor=access, **kwargs):
        result = await engine.search(actor, text, now=NOW, **kwargs)
        assert "向量检索" not in result["stages"] or result["keywords"]
        return [row["id"] for row in result["selected"]]

    assert await ids(question) == [first]
    assert await ids("湖畔小屋群呢？", recent=[question]) == [second]
    dated = "今天我在公园摄影群说了什么"
    assert not await ids(dated)
    assert await ids("那昨天呢？", recent=[dated]) == [first]
    assert await ids("那前天到昨天呢", recent=[dated, "那昨天呢？"]) == [first]
    assert await ids("那昨天呢", recent=[dated, "湖畔小屋群呢？"]) == [second]
    assert not await ids("那昨天呢", recent=["今天我在公园摄影群提过工单 5081 吗"])
    assert not await ids("那昨天呢", recent=[dated], group_id=lake.group_id)
    assert not await ids("那昨天呢", recent=[dated], start=NOW - 60)
    assert not await ids(
        "那昨天呢", Access(me, {**DEFAULTS, "default_scope": "session"}), recent=[dated]
    )
    assert await ids("从前天到昨天我在公园摄影群里说了什么") == [first]
    assert await ids("最近三天我在公园摄影群里说了什么") == [first]
    assert not await ids("最近一天我在公园摄影群里说了什么")
    assert not await ids("从今天到昨天我在公园摄影群里说了什么")
    assert await ids("我在群号 123456 里说了啥") == [first]
    assert await ids("我在 234567 群里说了什么") == [second]
    assert set(await ids("我在群里发了什么")) == {first, second}
    here = Access(park, cfg)
    assert await ids("我在这个群里说了什么？", here) == [first]
    assert await ids("昨天本群里聊了什么？", here) == [first]
    assert await ids("群里最近聊了什么？", here) == [first]
    assert not await ids("我在这个群里提过徒步活动吗？", here)
    assert not await ids("我在这个群里提过插件吗？", here)
    assert not await ids("我在这个群里提过工单吗？", access)
    assert not await ids("我在群里提过插件吗？")
    assert await ids("我在其他群里说了什么？", here) == [second]
    assert not await ids("工单", here, question="我在其他群里提过工单吗？")
    assert not await ids("徒步活动", here, question="我在本群里提过徒步活动吗？")
    assert not await ids("我在这个群里说了什么", here, group_id=lake.group_id)
    tool = {"summaries_only": True, "explicit": True}
    assert await ids(
        "工单", here, question="我昨天在这个群提过工单 5080 吗", **tool
    ) == [first]
    assert not await ids("工单", here, question="我今天在这个群提过工单吗", **tool)
    assert not await ids("工单", here, question="我在这个群提过工单 5081 吗", **tool)
    assert set(await ids("我说了什么")) >= {first, second}
    assert await ids("我在公园摄影群里提过工单 5080 吗") == [first]
    assert not await ids("我在公园摄影群里提过工单 5081 吗")
    assert not await ids("我在公园摄影群里提过插件吗")
    assert not await ids(question, excluded=(first,))
    assert not await ids(question, start=NOW - 60)
    assert not await ids(question, Access(me, {**DEFAULTS, "default_scope": "session"}))
    assert not await ids(question, Access(me, {**cfg, "deny_groups": [park.group_id]}))
    assert not await ids(question, Access(me, {**cfg, "default_scope": "session"}))
    assert not await ids(
        question, Access(me, {**cfg, "isolated_sessions": [park.source_session_id]})
    )
    assert not await ids(question, group_id=lake.group_id)
    assert not await ids("我在 123456 群和 234567 群说了什么")
    assert not await ids("湖畔小屋群呢？", recent=["我在公园摄影群提过工单 5080 吗"])
    assert await ids("", question="我说了什么", group_id=lake.group_id) == [second]
    assert await ids("", speaker=True, group_id=lake.group_id) == [second]
    assert not await ids(
        "",
        Access(me, {**DEFAULTS, "default_scope": "session"}),
        speaker=True,
        group_id=lake.group_id,
    )
    names["345678"] = "公园摄影丨棚拍"
    assert not await ids(question)
    assert not await ids("那昨天呢？", recent=[dated])
    assert await ids("我在公园摄影丨周末活动群里说了什么") == [first]
    names.clear()
    assert not await ids(question)
    assert await ids(
        "公园摄影 123456 用户 小夏",
        question=question,
        other_sessions=True,
        explicit=True,
    ) == [first]
    assert await ids(
        "湖畔小屋 234567 用户 小夏",
        question="湖畔小屋群呢？",
        recent=[question, "湖畔小屋群呢？"],
        other_sessions=True,
        explicit=True,
    ) == [second]
