"""Real worker, provider budget and SQLite recovery, using only synthetic messages."""

import asyncio
import json
import time
from dataclasses import replace
from datetime import date, datetime
from types import SimpleNamespace

from yun import queue
from yun.access import Identity
from yun.admin.stats import diagnostics, jobs
from yun.config import DEFAULTS, PRESETS, nested, version
from yun.db import Database
from yun.service import Memory
from yun.write import ExtractionStats, extract

ME = Identity(
    "demo",
    "adapter",
    "bot@profile",
    "persona",
    "author",
    "group",
    "chat",
    "adapter:GroupMessage:group",
)


class WindowModel:
    """Delay a real provider slot until the test releases the request."""

    def __init__(self):
        self.release = asyncio.Event()
        self.started = asyncio.Queue()
        self.calls = []
        self.running = self.peak = 0
        self.decisions = {}

    def meta(self):
        return SimpleNamespace(id="windows", model="stub")

    def instance(self, tmp_path, **options):
        config = {
            **DEFAULTS,
            "extract_provider": "windows",
            "mode": "keyword",
            "extract_interval_ms": 120,
            **options,
        }
        return Memory(
            SimpleNamespace(get_all_providers=lambda: [self]), nested(config), tmp_path
        )

    async def wait_for_commit(
        self, memory: Memory, *, starts: int = 1, pending: int = 0
    ) -> None:
        """Observe outstanding model starts, then wait for the durable queue state.

        Args:
            memory: Running instance whose SQLite commits are being checked.
            starts: Model starts not yet consumed from the notification queue.
            pending: Expected number of unprocessed fragments.
        """
        # Busy Windows loops may run 10 ms timers early on a 15.625 ms clock.
        # Count actual starts, never polling iterations, while the model is paced.
        for _ in range(starts):
            await self.started.get()
        while True:
            remaining = await memory.db.read(queue.pending_count)
            assert remaining >= pending
            if remaining == pending:
                return
            await asyncio.sleep(0.02)

    async def text_chat(self, **kwargs):
        rows = json.loads(kwargs["prompt"].splitlines()[-1])
        texts = [row["text"] for row in rows]
        self.calls.append((time.perf_counter(), texts))
        self.started.put_nowait(texts)
        self.running += 1
        self.peak = max(self.peak, self.running)
        try:
            await self.release.wait()
            facts = []
            for row in rows:
                if row["text"] in self.decisions:
                    facts.append(
                        {
                            "evidence": row["n"],
                            "whole": True,
                            "kind": "episode",
                            "confidence": 0.9,
                            "importance": 0.25,
                            **self.decisions[row["text"]],
                        }
                    )
                if row["text"].startswith("我喜欢玩桌游和DIY"):
                    facts.append(
                        {
                            "evidence": row["n"],
                            "quote": "我喜欢玩桌游和DIY",
                            "note": "喜欢玩桌游和DIY",
                            "kind": "preference",
                            "attribute": "preference.like",
                            "value": "桌游和DIY",
                            "importance": 0.8,
                            "confidence": 0.95,
                        }
                    )
            return SimpleNamespace(
                role="assistant", completion_text=json.dumps({"facts": facts})
            )
        finally:
            self.running -= 1


async def test_paraphrased_window_finishes_once_and_releases_staged_text(tmp_path):
    class Uncertain(WindowModel):
        async def text_chat(self, **kwargs):
            self.calls.append(1)
            scene = {
                "scene": "@{author}协助@{friend}解决了设备故障",
                "evidence": [1, 2],
            }
            return SimpleNamespace(
                role="assistant", completion_text=json.dumps({"events": [scene]})
            )

    model = Uncertain()
    mem = model.instance(tmp_path, batch_messages=2)
    await mem.open()
    try:
        friend = replace(ME, user_id="friend")
        assert await mem.capture(await mem.access(ME), "one", "我帮你修好了打印机")
        assert await mem.capture(await mem.access(friend), "two", "谢谢你帮我修打印机")
        async with asyncio.timeout(6):
            while True:
                rows = await mem.db.read(jobs)
                job = next((r for r in rows if r["kind"] == "extract"), None)
                if job and job["state"] in {"done", "failed"}:
                    break
                await asyncio.sleep(0.01)
        assert job["state"] == "done" and not job["error"]
        assert job["invalid"] == job["filtered"] == 0
        assert job["attempts"] == len(model.calls) == 1
        assert job["processed"] == 2 and job["added"] == 1
        assert not await mem.db.read(
            lambda c: c.execute("SELECT 1 FROM evidence WHERE text<>''").fetchone()
        )
    finally:
        await mem.close()


async def test_summary_counts_running_work_once_and_resumes_after_interruption(
    tmp_path,
):
    model = WindowModel()
    answer = "我答应陪你练最后十六小节"
    parent = "我总是在最后一段拉错"
    report = "小林过来帮我调好了琴弦"
    model.decisions = {
        parent: {"note": "总在最后一段拉错"},
        answer: {"note": "答应陪练最后十六小节"},
        report: {"about": "third_party", "note": "小林帮我调好了琴弦"},
        "似乎有点难": {"confidence": 0.52, "note": "似乎难"},
    }
    options = {"batch_messages": 16, "default_scope": "user"}
    first = model.instance(tmp_path, **options)
    await first.open()
    try:
        assert "没有待整理" in await first.summarize()
        access = await first.access(ME)
        assert not await first.capture(
            access, "ghost", answer, reply_to="missing", own_reply=True
        )
        assert await first.capture(access, "parent", parent)
        assert await first.capture(
            access, "receipt", answer, reply_to="parent", own_reply=True
        )
        assert not await first.capture(
            access, "receipt", answer, reply_to="parent", own_reply=True
        )
        assert await first.capture(access, "news", report)
        assert await first.capture(access, "low", "似乎有点难")
        assert await first.capture(access, "skip", "早上好")
        assert "等待分窗 5" in await first.summarize(start=False)
        assert not model.calls
        assert "已安排整理 5" in await first.summarize()
        assert await asyncio.wait_for(model.started.get(), 4) == [
            parent,
            answer,
            report,
            "似乎有点难",
            "早上好",
        ]
        assert "无需重复" in await first.summarize()
        assert "处理中 5" in await first.summarize(start=False)
        assert await first.capture(access, "later", "下个窗口再说")
    finally:
        await first.close()
    model.release.set()
    resumed = model.instance(tmp_path, **options)
    await resumed.open()
    try:
        async with asyncio.timeout(5):
            await model.wait_for_commit(resumed, pending=1)
        assert len(model.calls) == 2 and model.calls[0][1] == model.calls[1][1]
        progress = await resumed.summarize(start=False)
        assert (
            "已处理 5/5 条" in progress
            and "新增 3" in progress
            and "低于采信分 1" in progress
        )
        assert "等待分窗 1" in progress
        history = await resumed.db.read(jobs)
        assert not any(t in str(history) for t in (parent, answer, report))
        assert [
            (r["processed"], r["added"], r["selected"])
            for r in history
            if r["kind"] == "summarize"
        ] == [(5, 3, 3)]
        access = await resumed.access(ME)
        remembered = await resumed.recall(access, "你上次说过什么")
        assert (
            "答应陪练最后十六小节" in remembered["text"]
            and "我当时的回复" in remembered["text"]
        )
        assert (
            "拉错" not in remembered["text"] and "调好了琴弦" not in remembered["text"]
        )
        assert (
            "答应陪练最后十六小节"
            in (await resumed.recall(access, "你当时答应我什么"))["text"]
        )
        own = (await resumed.recall(access, "你还记得我吗"))["text"]
        assert (
            "总在最后一段拉错" in own
            and "答应陪练" not in own
            and "调好了琴弦" not in own
        )
        other = (await resumed.recall(access, "小林帮我做了什么"))["text"]
        assert "小林帮我调好了琴弦" in other and "提到他人" in other
        for who in (
            replace(ME, persona_id="another"),
            replace(ME, bot_id="other"),
        ):
            assert not (
                await resumed.recall(await resumed.access(who), "你上次说过什么")
            )["text"]
        assert "已安排整理 1" in await resumed.summarize()
        async with asyncio.timeout(5):
            await model.wait_for_commit(resumed)
        assert len(model.calls) == 3
        latest = await resumed.summarize()
        assert "没有待整理" in latest and "模型未选中" in latest and "新增 0" in latest
    finally:
        await resumed.close()


async def test_summary_notifies_without_model_retry_when_paused_or_empty(tmp_path):
    model = WindowModel()
    paused = model.instance(tmp_path, use_llm=False)
    await paused.open()
    try:
        await paused.capture(await paused.access(ME), "wait", "我做完纸船了")
        assert "已暂停" in await paused.summarize()
        assert not model.calls and await paused.db.read(queue.pending_count) == 1
        assert not [
            row for row in await paused.db.read(jobs) if row["kind"] == "summarize"
        ]
    finally:
        await paused.close()


async def test_window_and_interrupted_request_resume_exactly_once(tmp_path):
    model = WindowModel()
    text = "我喜欢玩桌游和DIY，你喜欢什么"
    cfg = {"batch_messages": 2, "extract_interval_ms": 450}
    first = model.instance(tmp_path, **cfg)
    await first.open()
    try:
        assert await first.capture(await first.access(ME), "one", text)
        assert not model.calls and await first.db.read(queue.pending_count) == 1
    finally:
        await first.close()
    second = model.instance(tmp_path, **cfg)
    await second.open()
    try:
        assert await second.capture(await second.access(ME), "two", "你平时玩什么")
        assert await asyncio.wait_for(model.started.get(), 3) == [text, "你平时玩什么"]
        assert await second.db.read(queue.pending_count) == 2
    finally:
        await second.close()
    assert model.running == 0
    model.release.set()
    third = model.instance(tmp_path, **cfg)
    await third.open()
    try:
        async with asyncio.timeout(5):
            await model.wait_for_commit(third)
        assert len(model.calls) == 2 and model.calls[0][1] == model.calls[1][1]
        assert model.calls[1][0] - model.calls[0][0] >= 0.40
        assert not await third.capture(await third.access(ME), "one", text)
        assert await third.db.read(
            lambda c: [
                tuple(r)
                for r in c.execute("SELECT text,reinforcements,pinned FROM memories")
            ]
        ) == [("喜欢玩桌游和DIY", 0, 0)]
        assert (
            await third.db.read(
                lambda c: c.execute(
                    "SELECT text FROM evidence WHERE message_id='one'"
                ).fetchone()[0]
            )
            == ""
        )
        for question in ("我喜欢玩什么", "我有什么爱好", "我喜欢桌游吗"):
            result = await third.recall(await third.access(ME), question)
            assert (
                "喜欢玩桌游和DIY" in result["text"]
                and "你喜欢什么" not in result["text"]
            )
    finally:
        await third.close()


async def test_truncated_output_retries_once_and_verbatim_note_does_not_retry(
    tmp_path,
):
    """A partial JSON result must never commit or trigger a hidden provider retry."""
    source = "还没整理又堆满了"
    calls = []

    class RecoveringWindow(WindowModel):
        async def text_chat(self, **kwargs):
            calls.append((kwargs["max_tokens"], kwargs["prompt"]))
            count = len(calls)
            note = ["还没整理", "又堆满"] if count != 2 else "还没整理，又堆满了"
            return SimpleNamespace(
                role="assistant",
                raw_completion={
                    "choices": [{"finish_reason": "length" if count == 1 else "stop"}]
                },
                usage=SimpleNamespace(
                    input_other=220, input_cached=0, output=6144 if count == 1 else 85
                ),
                completion_text=json.dumps(
                    {
                        "facts": [
                            {
                                "kind": "status",
                                "note": note,
                                "evidence": [1],
                                "confidence": 0.89,
                                "importance": 0.4,
                            }
                        ]
                    }
                ),
            )

    mem = RecoveringWindow().instance(tmp_path, extract_max_tokens=6144)
    await mem.open()
    try:
        assert await mem.capture(await mem.access(ME), "update", source)
        await mem.summarize()
        for i, reason in enumerate(("ReviewTruncated", ""), 1):
            async with asyncio.timeout(6):
                while True:
                    rows = await mem.db.read(jobs)
                    job = next((r for r in rows if r["kind"] == "extract"), None)
                    if (
                        job
                        and job["attempts"] == i
                        and job["state"] in {"pending", "done", "failed"}
                    ):
                        break
                    await asyncio.sleep(0.01)
            assert job["error"] == reason and len(calls) == i
            assert source not in str(rows)
            if reason:
                assert job["state"] == "pending"
                assert not await mem.db.read(
                    lambda c: c.execute("SELECT 1 FROM memories").fetchone()
                )
                await mem.db.write(
                    lambda c: (
                        c.execute(
                            "UPDATE jobs SET ready_at=0 WHERE kind='extract'"
                        ).rowcount
                    )
                )
                mem.scheduler.notify()
        assert job["state"] == "done" and job["added"] == 1
        assert [limit for limit, _ in calls] == [6144, 6144]
        assert "上次输出被截断" in calls[1][1]
        assert f"最多 {DEFAULTS['extract_limit'] // 2} 条" in calls[1][1]
        assert (
            await mem.db.read(
                lambda c: c.execute("SELECT text FROM memories").fetchone()[0]
            )
            == "还没整理，又堆满了"
        )
        assert await mem.db.read(
            lambda c: tuple(
                c.execute(
                    "SELECT sum(calls),sum(output),sum(degraded) FROM usage WHERE task='extract'"
                ).fetchone()
            )
        ) == (2, 6229, 1)
    finally:
        await mem.close()


async def test_context_limit_keeps_the_window_for_manual_retry(tmp_path):
    source = "昨天我做完了春季手工作品"

    class SmallContext(WindowModel):
        async def text_chat(self, **kwargs):
            response = await super().text_chat(**kwargs)
            if len(self.calls) == 1:
                raise RuntimeError("maximum context length exceeded: " + source)
            return response

    model = SmallContext()
    model.release.set()
    model.decisions[source] = {"note": "完成了春季手工作品"}
    mem = model.instance(tmp_path, extract_retries=4)
    await mem.open()
    try:
        assert await mem.capture(await mem.access(ME), "event", source)
        await mem.summarize()
        async with asyncio.timeout(5):
            assert await model.started.get() == [source]
            while True:
                tasks = await mem.db.read(jobs)
                job = next(j for j in tasks if j["kind"] == "extract")
                if job["state"] != "running":
                    break
                await asyncio.sleep(0.01)
            assert (job["state"], job["error"], job["attempts"]) == (
                "failed",
                "ReviewContext",
                1,
            )
            assert source not in str(tasks)
            await mem.db.write(lambda c: queue.retry(c, job["id"], mem.config))
            mem.scheduler.notify()
            await model.wait_for_commit(mem)
            assert [texts for _, texts in model.calls] == [[source], [source]]
            assert (
                await mem.db.read(
                    lambda c: c.execute("SELECT count(*) FROM memories").fetchone()[0]
                )
                == 1
            )
    finally:
        await mem.close()


async def test_extractor_retry_records_only_specific_categories_and_recovers(tmp_path):
    """Exercise malformed, unsupported and timed-out decisions through the worker."""
    prompts = []
    source = "昨晚我装好了书架"
    bad = {
        "evidence": 1,
        "whole": True,
        "note": "@{unregistered-person}完成了一件事",
        "kind": "episode",
        "confidence": 0.95,
        "importance": 0.55,
    }

    class RetryModel(WindowModel):
        async def text_chat(self, **kwargs):
            prompts.append(kwargs["prompt"])
            if len(prompts) == 3:
                raise TimeoutError("private SDK error")
            body = [
                "{",
                json.dumps({"facts": [bad]}),
                "",
                json.dumps({"facts": [{**bad, "note": "昨晚装好书架"}]}),
            ][len(prompts) - 1]
            return SimpleNamespace(role="assistant", completion_text=body)

    mem = RetryModel().instance(tmp_path)
    await mem.open()
    try:
        assert await mem.capture(await mem.access(ME), "event", source)
        await mem.summarize()
        for attempt, reason in enumerate(
            ("ReviewJSON", "ReviewEvidence", "ReviewTimeout", ""), 1
        ):
            state = "pending" if attempt < 3 else "failed" if attempt == 3 else "done"
            deadline = time.perf_counter() + 5
            while True:
                tasks = await mem.db.read(jobs)
                job = next((j for j in tasks if j["kind"] == "extract"), None)
                if (
                    job
                    and job["state"] == state
                    and job["attempts"] == (attempt if attempt < 4 else 1)
                ):
                    break
                if time.perf_counter() >= deadline:
                    raise AssertionError((attempt, tasks))
                await asyncio.sleep(0.02)
            assert job["error"] == reason
            assert len(prompts) == attempt
            assert all(
                s not in str(tasks) for s in (source, bad["note"], "private SDK error")
            )
            if attempt <= 2:
                await mem.db.write(
                    lambda c, target=job["id"]: (
                        c.execute(
                            "UPDATE jobs SET ready_at=0 WHERE id=?", (target,)
                        ).rowcount
                    )
                )
            elif attempt == 3:
                assert await mem.db.read(queue.pending_count) == 0
                assert not await mem.db.read(
                    lambda c: c.execute("SELECT 1 FROM memories").fetchone()
                )
                await mem.db.write(
                    lambda c, target=job["id"]: queue.retry(c, target, mem.config)
                )
            mem.scheduler.notify()
        assert "不要输出解释或代码围栏" in prompts[1]
        assert "上次候选的身份、来源或格式无法确认" in prompts[2]
        assert all(bad["note"] not in p for p in prompts)
        assert prompts[0] == prompts[3]
        assert (
            await mem.db.read(
                lambda c: c.execute("SELECT count(*) FROM memories").fetchone()[0]
            )
            == 1
        )
    finally:
        await mem.close()


async def test_instant_burst_is_paced_bounded_and_preserves_per_thread_order(tmp_path):
    model = WindowModel()
    mem = model.instance(
        tmp_path,
        instant_llm=True,
        queue_limit=10,
        model_concurrency=3,
        extract_concurrency=3,
    )
    await mem.open()
    try:
        for n in range(11):
            # Two messages per thread, including the first two arriving back-to-back.
            who = replace(ME, user_id=str(n // 2))
            accepted = await mem.capture(await mem.access(who), str(n), f"合成消息{n}")
            assert accepted == (n < 10)
        assert any(s["state"] == "full" for s in mem.activity.recent)
        assert await mem.db.read(queue.pending_count) == 10
        async with asyncio.timeout(4):
            assert await model.started.get() == ["合成消息0"]
            assert await model.started.get() == ["合成消息2"]
        assert model.peak == 2
        await mem.pause(replace(ME, user_id="4"), True)
        model.release.set()
        async with asyncio.timeout(6):
            await model.wait_for_commit(mem, starts=6)
        times = [t for t, _ in model.calls]
        texts = [items[0] for _, items in model.calls]
        assert all(len(items) == 1 for _, items in model.calls)
        assert len(times) == 8 and all(
            b - a >= 0.1 for a, b in zip(times, times[1:], strict=False)
        )
        assert all(
            texts.index(f"合成消息{n}") < texts.index(f"合成消息{n + 1}")
            for n in range(0, 8, 2)
        )
        assert not await mem.db.read(
            lambda c: c.execute("SELECT 1 FROM memories").fetchone()
        )
    finally:
        model.release.set()
        await mem.close()


async def test_revoked_jobs_do_not_stall_the_next_eligible_instant_message(tmp_path):
    """Dropping queued work after a policy change must not wait for new traffic."""
    model = WindowModel()
    paused = model.instance(tmp_path, use_llm=False, instant_llm=True)
    await paused.open()
    try:
        old = await paused.access(replace(ME, user_id="former"))
        for i in range(3):
            assert await paused.capture(old, str(i), f"此前的排队消息{i}")
        assert await paused.capture(await paused.access(ME), "next", "我叫晨星")
    finally:
        await paused.close()
    resumed = model.instance(tmp_path, instant_llm=True, deny_users=["former"])
    await resumed.open()
    try:
        assert await asyncio.wait_for(model.started.get(), 3) == ["我叫晨星"]
        assert len(model.calls) == 1
    finally:
        model.release.set()
        await resumed.close()


async def test_paused_extraction_preserves_queue_and_migrates_unsent_immediate_sources(
    tmp_path,
):
    model = WindowModel()
    paused = model.instance(tmp_path, use_llm=False, batch_messages=2)
    await paused.open()
    try:

        def legacy(c):
            for i in range(2):
                assert queue.capture(
                    c,
                    ME,
                    str(i),
                    f"会话消息{i}",
                    time.time(),
                    {**DEFAULTS, "instant_llm": True},
                )
            assert not queue.claim(
                c, extraction=True, now=time.time(), config=paused.config
            )

        await paused.db.write(legacy)
        assert not model.calls
    finally:
        await paused.close()
    resumed = model.instance(tmp_path, batch_messages=2)
    await resumed.open()
    try:
        assert await asyncio.wait_for(model.started.get(), 3) == [
            "会话消息0",
            "会话消息1",
        ]
        assert len(model.calls) == 1
    finally:
        model.release.set()
        await resumed.close()


async def test_smaller_windows_and_rate_limits_cannot_reorder_or_exhaust_waiting_evidence(
    db,
):
    now = time.time()
    old = {**DEFAULTS, "batch_messages": 4}
    current = {**old, "batch_messages": 2, "daily_calls": 1}

    def cycle(c):
        for i in range(6):
            assert queue.capture(c, ME, str(i), f"发言{i}", now, old)
        assert queue.schedule(c, ME.window, now, old, force=True)
        c.execute(
            "INSERT INTO quotas VALUES (?,1)", (date.fromtimestamp(now).isoformat(),)
        )
        assert not queue.claim(c, extraction=True, now=now, config=current)
        assert diagnostics(c, current)["window_counts"]["quota_exhausted"]
        assert c.execute("SELECT sum(attempts) FROM jobs").fetchone()[0] == 0
        c.execute("DELETE FROM quotas")
        first = queue.claim(c, extraction=True, now=now, config=current)
        queue.defer_unsent(c, first, 30)
        assert not queue.dispatchable(c, first, current)
        assert not queue.claim(c, extraction=True, now=now + 10, config=current)
        for offset in (0, 2, 4):
            job = queue.claim(c, extraction=True, now=now + 60, config=current)
            assert job["attempts"] == 1
            assert [m.text for m in job["messages"]] == [
                f"发言{offset}",
                f"发言{offset + 1}",
            ]
            assert not queue.claim(c, extraction=True, now=now + 100, config=current)
            assert queue.commit_batch(c, job, [], current) == 0
        assert queue.pending_count(c) == 0

    await db.write(cycle)


async def test_group_mode_switch_cannot_overtake_the_same_speakers_retry(db):
    grouped = {**DEFAULTS, "batch_messages": 2, "auto_summary": True}
    immediate = {**grouped, "instant_llm": True}
    now = time.time()

    def cycle(c):
        assert queue.capture(c, ME, "a", "我以前常喝咖啡", now - 2, grouped)
        assert queue.capture(
            c, replace(ME, user_id="b"), "b", "我喝乌龙茶", now - 1, grouped
        )
        original = queue.claim(c, extraction=True, now=now, config=grouped)
        queue.finish(c, original, "ReviewTimeout", config=grouped)
        queue.prepare(c, immediate, now)
        assert queue.capture(c, ME, "c", "现在改喝茶了", now, immediate)
        other = replace(ME, user_id="d")
        assert queue.capture(c, other, "d", "我习惯早起", now, immediate)
        independent = queue.claim(c, extraction=True, now=now, config=immediate)
        assert independent["identity"] == other
        queue.commit_batch(c, independent, [], immediate)
        assert not queue.claim(c, extraction=True, now=now, config=immediate)
        retry = queue.claim(c, extraction=True, now=now + 60, config=immediate)
        assert retry["messages"] == original["messages"]
        assert not queue.claim(c, extraction=True, now=now + 60, config=immediate)
        queue.commit_batch(c, retry, [], immediate)
        latest = queue.claim(c, extraction=True, now=now + 60, config=immediate)
        assert [m.key for m in latest["messages"]] == ["c"]

    await db.write(cycle)


async def test_smaller_retry_windows_keep_their_truncation_hint(db):
    now = time.time()
    original = {**DEFAULTS, "batch_messages": 4}
    smaller = {**original, "batch_messages": 2}

    def cycle(c):
        for i in range(4):
            assert queue.capture(c, ME, str(i), f"今天的日程{i}", now, original)
        before = queue.claim(c, extraction=True, now=now, config=original)
        queue.finish(c, before, "ReviewTruncated", config=original)
        for start in (0, 2):
            part = queue.claim(c, extraction=True, now=now + 60, config=smaller)
            assert part["attempts"] == 2 and part["error"] == "ReviewTruncated"
            assert part["messages"] == before["messages"][start : start + 2]
            queue.commit_batch(c, part, [], smaller)

    await db.write(cycle)


async def test_timed_out_window_retries_intact_without_losing_earlier_events(db):
    """Automatic and explicit retries preserve the original event context."""
    cfg = {**DEFAULTS, "batch_messages": 50, "extract_retries": 1}
    now = time.time()
    other = replace(ME, user_id="other")
    texts = ["我在准备展览", "我帮你制作展板"] * 13 + [
        "我在排练合唱",
        "明天一起排练",
    ] * 12

    def capture(c):
        for i, body in enumerate(texts):
            assert queue.capture(
                c,
                (ME, other)[i % 2],
                str(i),
                body,
                now - 200 + i + (60 if i >= 26 else 0),
                cfg,
            )
        return queue.claim(c, extraction=True, now=now, config=cfg)

    original = await db.write(capture)
    assert len(original["messages"]) == 50
    await db.write(lambda c: queue.finish(c, original, "ReviewTimeout", config=cfg))
    [pending] = await db.read(jobs)
    assert (pending["state"], pending["total"], pending["remaining"]) == (
        "pending",
        50,
        50,
    )
    await db.write(lambda c: queue.prepare(c, cfg, time.time()))
    automatic = await db.write(
        lambda c: queue.claim(c, extraction=True, now=time.time() + 30, config=cfg)
    )
    assert automatic["id"] == original["id"] and automatic["attempts"] == 2
    assert automatic["messages"] == original["messages"]
    await db.write(lambda c: queue.finish(c, automatic, "ReviewTimeout", config=cfg))
    [failed] = await db.read(jobs)
    assert (
        failed["state"],
        failed["total"],
        failed["processed"],
        failed["failed"],
    ) == ("failed", 50, 0, 50)
    await db.write(lambda c: queue.retry(c, original["id"], cfg))
    retried = await db.write(
        lambda c: queue.claim(c, extraction=True, now=time.time(), config=cfg)
    )
    assert retried["messages"] == original["messages"]
    assert retried["attempts"] == 1 and retried["id"] == original["id"]
    assert not await db.write(
        lambda c: queue.claim(c, extraction=True, now=time.time(), config=cfg)
    )
    assert await db.write(lambda c: queue.commit_batch(c, original, [], cfg)) == 0

    prompts = []

    async def model(prompt):
        prompts.append(prompt)
        rows = json.loads(prompt.splitlines()[-1])
        return json.dumps(
            {
                "events": [
                    {
                        "scene": "@{author}准备展览，@{other}帮忙制作展板",
                        "evidence": [r["n"] for r in rows[:26]],
                    },
                    {
                        "scene": "@{author}筹备合唱排练，@{other}约明天一起练",
                        "evidence": [r["n"] for r in rows[26:]],
                    },
                ],
                "facts": [],
            }
        )

    stats = ExtractionStats()
    drafts = await extract(retried["messages"], cfg, model, stats=stats)
    assert (
        await db.write(
            lambda c: queue.commit_batch(c, retried, drafts, cfg, stats=stats)
        )
        == 2
    )
    assert [
        r["text"] for prompt in prompts for r in json.loads(prompt.splitlines()[-1])
    ] == texts
    assert all("开头、中间和结尾" in prompt for prompt in prompts)
    assert await db.read(
        lambda c: tuple(
            c.execute(
                "SELECT count(*),count(distinct evidence_id) FROM memory_evidence"
            ).fetchone()
        )
    ) == (50, 50)
    [report] = await db.read(jobs)
    assert report["total"] == report["processed"] == 50
    assert await db.read(queue.pending_count) == 0


async def test_fixed_extractor_keeps_passive_messages_and_delivered_answers_in_one_window(
    db,
):
    cfg = {**DEFAULTS, "extract_provider": "windows", "batch_messages": 4}
    at = datetime(2026, 12, 18, 15).timestamp()

    def collect(conn):
        for i in range(2):
            assert queue.capture(
                conn, ME, f"m{i}", f"我的书架拼到第{i + 1}层了", at + i * 10, cfg
            )
            assert not queue.claim(conn, extraction=True, config=cfg, now=at + i * 10)
            assert queue.capture(
                conn,
                ME,
                f"r{i}",
                "我来帮你扶一下书架",
                at + i * 10 + 3,
                cfg,
                role="assistant",
                reply_to=f"m{i}",
                provider="chat-model",
            )
            if i == 0:
                assert not queue.claim(conn, extraction=True, config=cfg, now=at + 5)
                queue.prepare(conn, cfg, at + 6)
                queue.tick(conn, cfg, at + 6)
        return queue.claim(conn, extraction=True, config=cfg, now=at + 15)

    job = await db.write(collect)
    assert len(job["messages"]) == 4

    async def decide(prompt):
        rows = json.loads(prompt.splitlines()[-1])
        assert [row.get("reply_to") for row in rows] == [None, 1, None, 3]
        return '{"facts":[{"evidence":[1,2],"kind":"summary","note":"书架拼到第1层，我帮忙扶书架","importance":0.5,"confidence":0.9}]}'

    [draft] = await extract(job["messages"], cfg, decide)
    assert draft.subject == "dialogue"
    assert (
        await db.write(lambda c: queue.commit_batch(c, job, [draft], cfg, now=at + 18))
        == 1
    )


async def test_optional_references_preserve_real_window_without_retaining_messages(db):
    from yun.ledger import revoke

    cfg = {**DEFAULTS, "batch_messages": 2}
    at = time.time() - 10

    def collect(c):
        assert queue.capture(c, ME, "date", "原定周六去郊游", at, cfg)
        assert queue.capture(c, ME, "change", "临时得加班，改成周日再去", at + 1, cfg)
        return queue.claim(c, extraction=True, config=cfg, now=at + 2)

    async def decide(prompt):
        rows = json.loads(prompt.splitlines()[-1])
        assert len(rows) == 2 and rows[0]["date"] != rows[1]["date"]
        return '<think>ok</think>\n```json\n{"data":{"memories":[{"摘要":"因加班，郊游由周六推迟到周日",},]}}\n```'

    job = await db.write(collect)
    [draft] = await extract(job["messages"], cfg, decide)
    assert not draft.evidence_ids and draft.window_ids == tuple(
        m.id for m in job["messages"]
    )

    def persist(c):
        assert queue.commit_batch(c, job, [draft], cfg, now=at + 3) == 1
        record = c.execute("SELECT * FROM memories").fetchone()
        assert Identity.from_row(record) == ME and record["kind"] == "summary"
        assert record["text"] == "因加班，郊游由周六推迟到周日"
        assert not c.execute(
            "SELECT 1 FROM evidence WHERE text<>'' OR processed=0"
        ).fetchone()
        assert not c.execute("SELECT 1 FROM memory_evidence").fetchone()
        refs = [r[0] for r in c.execute("SELECT uid FROM memory_sources")]
        assert len(refs) == 2 and revoke(c, refs[:1]) == 1
        assert not c.execute("SELECT 1 FROM memories").fetchone()

    await db.write(persist)


async def test_long_message_passages_have_one_durable_source_and_independent_checks(db):
    """A bad paragraph must not suppress unrelated notes or duplicate the receipt."""
    cfg = {**DEFAULTS, "instant_llm": True}
    body = "\n".join(
        [
            "我这周还没有拿到报名表",
            "我喜欢园艺和摄影",
            "昨天我重新组装了收音机",
            "换了电池后已经正常了",
            "我周六会去图书馆",
            "> 这句话来自引文",
            *[f"附录第{i}项请按操作手册核对" for i in range(30)],
        ]
    )
    now = time.time()
    assert await db.write(lambda c: queue.capture(c, ME, "passages", body, now, cfg))
    job = await db.write(
        lambda c: queue.claim(c, extraction=True, now=now + 1, config=cfg)
    )
    assert job and len(job["messages"]) == 1
    calls = []

    async def select(prompt):
        [row] = json.loads(prompt.splitlines()[-1])
        calls.append(row)
        parts = row["passages"]
        assert len(parts) == 35 and "这句话来自引文" not in prompt
        assert parts[1] == {"n": 2, "text": "我喜欢园艺和摄影"}
        assert row["role"] == "user" and row["date"]
        common = {"importance": 0.5, "confidence": 0.9}
        return json.dumps(
            {
                "facts": [
                    {
                        **common,
                        "kind": "status",
                        "evidence": [1],
                        "note": "这周还没拿到报名表",
                    },
                    {
                        **common,
                        "kind": "preference",
                        "evidence": [2],
                        "note": "喜欢园艺和摄影",
                        "attribute": "preference.like",
                        "value": "园艺和摄影",
                    },
                    {
                        **common,
                        "kind": "summary",
                        "evidence": [3, 4],
                        "note": "昨天重新组装收音机，换电池后正常",
                    },
                    {
                        **common,
                        "kind": "episode",
                        "evidence": [5],
                        "note": "周六准备前往公共阅览场所",
                    },
                ]
            }
        )

    stats = ExtractionStats()
    proposals = await extract(job["messages"], cfg, select, stats=stats)
    assert len(calls) == 1 and len(proposals) == 4
    assert stats.submitted == stats.selected == 1 and stats.invalid_sources == 0
    assert {p.evidence_ids for p in proposals} == {(job["messages"][0].id,)}
    assert (
        await db.write(
            lambda c: queue.commit_batch(c, job, proposals, cfg, stats=stats)
        )
        == 4
    )
    assert await db.read(
        lambda c: tuple(
            c.execute(
                "SELECT count(*),count(distinct evidence_id) FROM memory_evidence"
            ).fetchone()
        )
    ) == (4, 1)


async def test_long_window_survives_restart_and_caps_all_persisted_outputs(tmp_path):
    """A 33-row read cap once hid larger windows, even after the idle timer fired."""
    cfg = {
        **DEFAULTS,
        **PRESETS["light"],
        "extract_limit": 2,
        "max_window_seconds": 86400,
    }
    assert cfg["batch_messages"] == 100
    at = datetime.fromisoformat("2026-12-18T23:48:00+08:00").timestamp()
    text = [
        "刚刚约好去拿报告啦",
        "明天下午三点半",
        "我在东门等小林",
        "我最近在学编曲",
        "我每周练一次小提琴",
    ]
    text += [f"过程补充{i}" for i in range(95)]
    first = Database(tmp_path)
    await first.open()
    try:

        def start(c):
            for i, body in enumerate(text[:40]):
                assert queue.capture(
                    c, ME, str(i), body, at + i, cfg, zone="Asia/Shanghai"
                )
            assert queue.claim(c, extraction=True, now=at + 40, config=cfg) is None
            [window] = diagnostics(c, cfg)["window_counts"]["windows"]
            assert (window["size"], window["ready_at"]) == (
                40,
                at + 39 + cfg["idle_seconds"],
            )
            assert body not in str(window)
            assert not set(window) & set(ME.__dataclass_fields__)

        await first.write(start)
    finally:
        await first.close()
    db = Database(tmp_path)
    await db.open()
    try:

        def lease(c):
            queue.prepare(c, cfg, at + 40)
            queue.tick(c, cfg, at + 40)
            for i in range(40, 100):
                assert queue.capture(
                    c, ME, str(i), text[i], at + i, cfg, zone="Asia/Shanghai"
                )
            return queue.claim(c, extraction=True, now=at + 101, config=cfg)

        job = await db.write(lease)
        assert len(job["messages"]) == 100
        stats = ExtractionStats()
        prompts = []

        async def model(prompt):
            prompts.append(prompt)
            base = {"importance": 0.4, "confidence": 0.95}
            return json.dumps(
                {
                    "facts": [
                        dict(
                            base,
                            kind="summary",
                            evidence=[1, 2, 3],
                            note="明天下午三点半约好去拿报告，在东门等小林",
                        ),
                        dict(base, kind="episode", evidence=[4], note="最近在学编曲"),
                        dict(
                            base, kind="episode", evidence=[5], note="每周练一次小提琴"
                        ),
                    ]
                }
            )

        drafts = await extract(job["messages"], cfg, model, stats=stats)
        [prompt] = prompts
        rows = json.loads(prompt.splitlines()[-1])
        assert [r["text"] for r in rows] == text
        assert (rows[0]["date"], rows[-1]["date"], rows[-1]["weekday"]) == (
            "2026-12-18T23:48:00+08:00",
            "2026-12-18T23:49:39+08:00",
            "星期五",
        )
        assert "最多 2 条" in prompt
        assert len(drafts) == 2 and stats.limited == 1 and stats.selected == 4
        assert (
            drafts[0].event_at
            == datetime.fromisoformat("2026-12-19T15:30:00+08:00").timestamp()
        )
        assert drafts[0].valid_from == at + 2
        assert drafts[0].text == "2026-12-19下午三点半约好去拿报告，在东门等小林"

        def commit(c):
            # Recheck the effective cap even for a stale worker with a larger budget.
            stricter = {**cfg, "extract_limit": 1}
            assert (
                queue.commit_batch(
                    c, job, drafts, stricter, now=at + 86400, stats=stats
                )
                == 1
            )
            assert queue.commit_batch(c, job, drafts, stricter, now=at + 86401) == 0
            [saved] = c.execute("SELECT text,kind FROM memories")
            assert tuple(saved) == (drafts[0].text, "summary")
            assert [
                r[0]
                for r in c.execute(
                    "SELECT e.message_id FROM evidence e JOIN memory_evidence l ON e.id=l.evidence_id ORDER BY e.at"
                )
            ] == ["0", "1", "2"]
            assert not c.execute("SELECT 1 FROM evidence WHERE text<>''").fetchone()
            assert queue.pending_count(c) == 0
            [report] = jobs(c)
            assert report["selected"] == 3
            assert (
                report["processed"],
                report["summaries"],
                report["limited"],
                report["first_at"],
                report["last_at"],
            ) == (100, 1, 2, at, at + 99)

        await db.write(commit)
    finally:
        await db.close()


async def test_retrieval_changes_apply_to_existing_cached_and_inflight_memories(
    tmp_path,
):
    """Switch during extraction without rewriting the queue or stored content."""

    class Native(dict):
        async def save_config_async(self, updated):
            self.update(updated)
            return True

    model = WindowModel()
    incoming = "我刚完成了木刻小船"
    next_one = "我昨天完成了帆布背包"
    model.decisions = {
        incoming: {"note": "刚完成木刻小船"},
        next_one: {"note": "昨天完成帆布背包"},
    }
    native = Native(
        nested(
            {
                **DEFAULTS,
                "extract_provider": "windows",
                "mode": "keyword",
                "extract_interval_ms": 100,
                "default_scope": "session",
                "batch_messages": 2,
            }
        )
    )
    mem = Memory(SimpleNamespace(get_all_providers=lambda: [model]), native, tmp_path)
    here = replace(ME, group_id="", source_session_id="adapter:FriendMessage:author")
    another = replace(here, conversation_id="later")
    persona = replace(here, persona_id="another")

    async def change(scope):
        await mem.configure({**mem.config, "default_scope": scope}, version(mem.config))

    async def lookup(who, topic):
        return (await mem.recall(await mem.access(who), topic, explicit=True))["text"]

    def snapshot(c):
        return [
            list(map(tuple, c.execute(sql)))
            for sql in (
                "SELECT * FROM memories ORDER BY id",
                "SELECT * FROM evidence ORDER BY id",
                "SELECT * FROM memory_evidence ORDER BY memory_id,evidence_id",
                "SELECT * FROM memory_sources ORDER BY memory_id,uid",
            )
        ]

    await mem.open()
    try:
        access = await mem.access(here)
        await mem.note(access, "我喜欢喝乌龙茶", key="first")
        assert "乌龙茶" in await lookup(here, "乌龙茶")
        assert "乌龙茶" in await lookup(another, "乌龙茶")
        assert await mem.capture(access, "one", incoming)
        await mem.summarize()
        assert await asyncio.wait_for(model.started.get(), 3) == [incoming]
        assert await mem.capture(access, "two", next_one)
        # Polling and a config write may race with the preceding lookup's
        # deferred recalled_at update. Compare two settled snapshots.
        await asyncio.wait_for(mem.provider._counts.join(), 5)
        stored = await mem.db.read(snapshot)
        await change("user")
        assert stored == await mem.db.read(snapshot)
        assert "乌龙茶" in await lookup(another, "乌龙茶")
        assert not access.valid
        assert not await lookup(persona, "乌龙茶")
        assert "乌龙茶" in await lookup(here, "乌龙茶")
        assert await mem.capture(await mem.access(here), "three", "之后再聊")
        model.release.set()
        assert await asyncio.wait_for(model.started.get(), 4) == [next_one, "之后再聊"]
        async with asyncio.timeout(4):
            await model.wait_for_commit(mem, starts=0)
        assert await mem.db.read(queue.pending_count) == 0
        assert [m for _, m in model.calls] == [[incoming], [next_one, "之后再聊"]]
        assert await mem.db.read(
            lambda c: list(
                map(tuple, c.execute("SELECT text,scope FROM memories ORDER BY id"))
            )
        ) == [
            ("我喜欢喝乌龙茶", "default"),
            ("刚完成木刻小船", "default"),
            ("昨天完成帆布背包", "default"),
        ]
        assert "木刻小船" in await lookup(another, "木刻小船")
        assert not await lookup(persona, "帆布背包")
        await mem.note(await mem.access(here), "我喜欢喝乌龙茶", key="again")
        assert not await lookup(persona, "乌龙茶")
        await change("persona_user")
        assert not await lookup(persona, "乌龙茶")
        other = replace(
            here,
            group_id="elsewhere",
            user_id="guest",
            source_session_id="adapter:GroupMessage:elsewhere",
        )
        assert "乌龙茶" in await lookup(other, "乌龙茶")
        await asyncio.wait_for(mem.provider._counts.join(), 5)
        snapshot_before = await mem.db.read(snapshot)
        intake_epoch = mem.intake_epoch
        permitted = await mem.access(other)
        await change("user")
        assert not permitted.valid and mem.intake_epoch == intake_epoch
        assert await mem.db.read(snapshot) == snapshot_before
        assert not await lookup(other, "乌龙茶")
        assert not await lookup(other, "我喜欢喝什么")
        assert "乌龙茶" in await lookup(another, "乌龙茶")
        await change("session")
        assert not await lookup(other, "乌龙茶")
        await change("persona_user")
        assert "乌龙茶" in await lookup(other, "乌龙茶")
        assert (
            await mem.db.read(
                lambda c: c.execute(
                    "SELECT count(*) FROM memories WHERE scope='default'"
                ).fetchone()[0]
            )
            == 3
        )
    finally:
        model.release.set()
        await mem.close()
