"""Regression coverage for temporal meaning and the final authorization barrier."""

import asyncio
import json
from dataclasses import replace
from datetime import datetime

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

    async def rerank(self, query, documents, *, persona_id, lab):
        self.reranks.append((tuple(documents), lab))
        self.started.set()
        await self.resume.wait()
        return [1.0] * len(documents) if self.scores is None else self.scores

    async def deep(self, prompt, *, persona_id, lab):
        self.prompts.append(prompt)
        return self.answer


@pytest.mark.parametrize(("group", "scope"), [("", "persona"), ("river", "group")])
async def test_raw_wording_follows_exact_grants_after_rescope_and_erasure(
    db, group, scope
):
    owner = replace(ME, group_id=group)
    user = replace(owner, user_id="guest")
    guest = Access(user, DEFAULTS)
    across = Access(
        replace(owner, conversation_id="window2", source_session_id="new"), DEFAULTS
    )
    engine = RecallEngine(db, Review(), DEFAULTS)
    key = await db.write(
        lambda c: save(
            c,
            "a",
            "石桥照片只给青竹看，取景在清晨。",
            who=owner,
            claim="清晨拍了石桥照片。",
        )
    )
    query = "还记得石桥照片的原话吗？"
    original = await engine.search(across, query, now=NOW)
    assert "石桥" in original["text"]
    assert ("青竹" in json.dumps(original, ensure_ascii=False)) == (not group)
    assert not (await engine.search(guest, query, now=NOW))["paths"]
    await db.write(lambda c: rescope(c, checked(c, across, key), scope, DEFAULTS))
    for _ in range(2):
        result = await engine.search(guest, query, now=NOW, lab=True)
        assert "石桥" in result["text"]
        assert "青竹" not in json.dumps(result, ensure_ascii=False)
        assert not result["paths"].get("原文")
    assert any(result["cache"].values())
    await db.write(
        lambda c: rescope(c, checked(c, across, key), "persona_user", DEFAULTS)
    )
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
        ("去年十一月", "2025-11-01", "2025-12-01"),
        ("上周五", "2026-12-11", "2026-12-12"),
        ("十一月最后一天", "2026-11-30", "2026-12-01"),
        ("2024年2月末", "2024-02-29", "2024-03-01"),
        ("上个月", "2026-11-01", "2026-12-01"),
        ("十二月四日", "2026-12-04", "2026-12-05"),
        ("1960天前", "2021-08-05", "2021-08-06"),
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


async def test_rerank_rechecks_permission_between_model_and_delivery(db):
    state = 1
    access = Access(ME, DEFAULTS, epoch=state, current=lambda: state)
    review = Review()
    engine = RecallEngine(db, review, DEFAULTS)
    await db.write(lambda c: save(c, "a", "石桥写真采用了青色滤镜。"))
    await db.write(lambda c: save(c, "b", "石桥写真采用了红色滤镜。"))
    await db.write(
        lambda c: save(
            c, "c", "石桥写真采用了保密滤镜。", who=replace(ME, user_id="bob")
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
    fallback = await engine.search(
        OWN, question, mode="deep", retrieval_ms=180, now=NOW
    )
    assert fallback["degraded"] and fallback["text"] == local["text"]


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
    assert await rebuild_text(db, batch_size=1) == 2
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

    await db.write(seed)
    for question in (
        "我喜欢喝红茶吗？",
        "小林的生日是哪天？",
        "我有没有参加过北山越野赛？",
        "我的灯塔项目什么时候发布？",
        "嗯嗯，收到啦",
    ):
        assert not (await engine.search(OWN, question, mode="deep", now=NOW))["text"]
    affirmative = await engine.search(OWN, "我最喜欢喝什么？", mode="deep", now=NOW)
    assert "椰汁" in affirmative["text"]
    assert not review.prompts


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
