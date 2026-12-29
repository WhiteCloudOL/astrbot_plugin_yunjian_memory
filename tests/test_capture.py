"""Independent policy, bounded leases and platform source withdrawal."""

import json
import time
from dataclasses import replace
from datetime import datetime
from types import SimpleNamespace

import pytest

from yun import queue
from yun.access import Access, Identity
from yun.admin.stats import jobs
from yun.backup import Backups
from yun.config import DEFAULTS, PRESETS, nested, repair_native, validate
from yun.ledger import Ledger, revoke
from yun.maintenance import prune_retained_data
from yun.origin import HostTurn, onebot_address
from yun.recall.schema import check_indexes
from yun.records import remember, source
from yun.schema import install_windows
from yun.service import Memory
from yun.write import Draft, Message, extract, local_extract
from yun.write.extract import ReviewUnavailable

ME = Identity(
    "qq", "demo", "bot@profile", "cloud", "a", "A", "c", "demo:GroupMessage:A"
)
NOW = time.time() - 10


def test_upgrade_and_preset_changes_do_not_replace_previous_access_or_expiry():
    legacy = nested(
        {
            **DEFAULTS,
            "allow_users": ["a"],
            "deny_groups": ["B"],
            "allow_groups": ["A", "B"],
            "isolated_sessions": [ME.source_session_id],
            "evidence_days": 3,
        }
    )
    for field in (
        "instant_llm",
        "full_capture",
        "capture_whitelist_enabled",
        "capture_sessions",
    ):
        del legacy["capture"][field]
    legacy["capture"].update(instant_capture=True, require_model_review=False)
    legacy["prompts"]["prompt_extract"] = "仅保留已确定的约定和爱好"
    upgraded = validate(legacy, native=True)
    assert upgraded["prompt_extract"] == legacy["prompts"]["prompt_extract"]
    assert not upgraded["instant_llm"] and upgraded["use_llm"]
    private = replace(ME, group_id="", source_session_id="demo:FriendMessage:a")
    for patch in PRESETS.values():
        config = validate(
            {**upgraded, "capture_sessions": [private.source_session_id], **patch}
        )
        assert config["full_capture"] and not config["capture_whitelist_enabled"]
        assert not config["instant_llm"] and patch["instant_llm"] is False
        assert config["evidence_days"] == 3 and config["isolated_sessions"] == [
            ME.source_session_id
        ]
        assert config["capture_sessions"] == [private.source_session_id]
        assert ME.can_capture(config) and private.can_capture(config)
        assert not any(
            who.can_capture(config)
            for who in (
                replace(ME, group_id="B"),
                replace(ME, group_id="C"),
                replace(ME, user_id="b"),
            )
        )
        config["capture_whitelist_enabled"] = True
        assert private.can_capture(config) and not ME.can_capture(config)
        assert Access(ME, config).valid
        config["capture_sessions"] = []
        assert not private.can_capture(config)
        with pytest.raises(ValueError):
            validate({**config, "capture_sessions": ["同名"]})


def test_native_config_repairs_preserve_valid_fields_and_exact_capture_targets():
    native = nested({**DEFAULTS, "capture_whitelist_enabled": True})
    native["capture"]["capture_sessions"] = [
        "同名",
        ME.source_session_id,
        12345,
        " demo:FriendMessage:a ",
        ME.source_session_id,
    ]
    native["privacy"]["deny_users"] = [123, "blocked"]
    native["privacy"]["allow_groups"] = ["A"]
    native["limits"]["extract_timeout"] = "240"
    native["limits"]["extract_concurrency"] = 99
    native["capture"]["instant_llm"] = "false"
    native["prompts"]["prompt_summary"] = "按人物和事件总结"
    repaired, fields = repair_native(native)
    assert repaired["capture_sessions"] == [
        ME.source_session_id,
        "demo:FriendMessage:a",
    ]
    assert repaired["capture_whitelist_enabled"] and ME.can_capture(repaired)
    assert not replace(ME, user_id="blocked").can_capture(repaired)
    assert not replace(ME, group_id="B").can_capture(repaired)
    assert repaired["deny_users"] == ["123", "blocked"]
    assert repaired["allow_groups"] == ["A"]
    assert repaired["extract_timeout"] == 240
    assert repaired["extract_concurrency"] == DEFAULTS["extract_concurrency"]
    assert repaired["instant_llm"] is False
    assert repaired["prompt_summary"] == "按人物和事件总结"
    assert set(fields) == {
        "capture_sessions",
        "deny_users",
        "extract_timeout",
        "extract_concurrency",
        "instant_llm",
    }
    assert repair_native(nested(repaired)) == (repaired, [])
    with pytest.raises(ValueError):
        validate({**repaired, "capture_sessions": ["同名"]})


def test_legacy_prompts_upgrade_only_exact_native_defaults_once():
    old = "分清人物和时间，转述注明来源，计划按进展引用"
    native = nested(DEFAULTS)
    native["prompts"]["prompt_inject"] = old
    native["prompts"]["prompt_summary"] = "仅保留约定和明确反馈"
    upgraded, changes = repair_native(native)
    assert changes == ["prompt_inject"]
    assert upgraded["prompt_inject"] == DEFAULTS["prompt_inject"] != old
    assert upgraded["prompt_summary"] == native["prompts"]["prompt_summary"]
    assert repair_native(nested(upgraded)) == (upgraded, [])
    # Hosts upgrading directly from v1.8.1 still carry the earlier window prompts.
    earlier = "通读全窗，用自己的话写成独立可读的回忆，交代人物、事实和当前进展。一件事合写，独立事实分开。保留关键时间和否定，区分本人自述与转述。长期偏好只写平时的习惯，略过一次性例外"
    native["prompts"]["prompt_extract"] = earlier
    upgraded, changes = repair_native(native)
    assert set(changes) == {"prompt_extract", "prompt_inject"}
    assert upgraded["prompt_extract"] == DEFAULTS["prompt_extract"] != earlier
    native["prompts"]["prompt_extract"] = earlier + " "
    for custom in (old + "。", " " + old, "仅作参考 " + old):
        native["prompts"]["prompt_inject"] = custom
        saved, changes = repair_native(native)
        assert not changes and saved["prompt_inject"] == custom
        assert saved["prompt_extract"] == earlier + " "
        assert repair_native(nested(saved)) == (saved, [])


def test_native_repair_does_not_turn_invalid_restrictions_into_unrestricted_access():
    native = nested({**DEFAULTS, "capture_whitelist_enabled": True})
    native["capture"]["capture_sessions"] = ["unresolved-session"]
    native["privacy"]["trusted_plugins"] = ["*"]
    repaired, _ = repair_native(native)
    assert repaired["capture_whitelist_enabled"] and not repaired["capture_sessions"]
    assert not ME.can_capture(repaired)
    assert not repaired["plugin_api_enabled"]

    native["privacy"]["allow_users"] = [[1, 2]]
    repaired, _ = repair_native(native)
    assert not repaired["auto_capture"]
    assert repaired["max_tokens"] == 0
    assert not repaired["commands_enabled"] and not repaired["plugin_api_enabled"]


async def test_failed_config_repair_save_does_not_block_plugin_startup(tmp_path):
    class ReadOnlyConfig(dict):
        async def save_config_async(self, updated):
            self.update(updated)
            raise OSError("read-only fixture")

    native = ReadOnlyConfig(nested(DEFAULTS))
    native["capture"]["capture_sessions"] = ["invalid", ME.source_session_id]
    memory = Memory(SimpleNamespace(), native, tmp_path)
    try:
        await memory.open()
        assert memory.ready
        assert validate(native, native=True) == memory.config
        assert memory.config["capture_sessions"] == [ME.source_session_id]
    finally:
        await memory.close()


async def test_immediate_uses_the_model_even_for_obvious_facts_and_empty_decisions():
    calls = []

    async def decide(prompt):
        rows = json.loads(prompt.splitlines()[-1])
        calls.append(rows)
        return '{"facts":[]}'

    for body in (
        "我叫小禾",
        "我是产品经理",
        "我一直喜欢喝拿铁",
        "我们约好下周去博物馆",
        "更正，我现在改喝豆浆",
        "我不再喝奶茶，改喝茶了",
        "我的生日是5月12日",
        "我可能想学法语",
        "我叫小禾，也许今年毕业",
        "你以前叫我小禾",
        "如果我喜欢乌龙茶",
        "她说我喜欢红茶",
        "我喜欢喝茶，帮我猜猜",
    ):
        count = len(calls)
        assert (
            await extract(
                [Message(11, body, NOW)], {**DEFAULTS, "instant_llm": True}, decide
            )
            == []
        )
        assert len(calls) == count + 1 and calls[-1][0]["text"] == body
    count = len(calls)
    assert not await extract([Message(12, "我叫小禾，不要记录", NOW)], DEFAULTS, decide)
    [explicit] = await extract([Message(13, "请记住我叫松子", NOW)], DEFAULTS, decide)
    assert explicit.pinned and len(calls) == count


@pytest.mark.parametrize(
    ("zone", "midnight"),
    [
        ("Asia/Shanghai", "2026-12-19T00:00:00+08:00"),
        ("America/New_York", "2026-07-03T00:00:00-04:00"),
    ],
)
async def test_event_deduplication_uses_the_admitted_calendar(db, zone, midnight):
    at = datetime.fromisoformat(midnight).timestamp()

    def exercise(conn):
        for kind in ("episode", "plan"):
            ids = []
            for index, moment in enumerate((at - 1, at, at + 1)):
                text = "准备去散步" if kind == "plan" else "沿着河边散步"
                msg = source(
                    conn, ME, f"{kind}-{index}", text, moment, zone=zone, processed=True
                )
                draft = Draft(
                    text,
                    kind,
                    (msg.id,),
                    event_at=moment,
                    attribute="plan" if kind == "plan" else "",
                    plan_status="pending" if kind == "plan" else "",
                    value="散步",
                )
                ids.append(remember(conn, ME, draft, DEFAULTS, now=at + 30))
            assert ids[0] != ids[1] == ids[2]

    await db.write(exercise)


def _reviewed(messages):
    return [Draft(m.text, "preference", (m.id,), model_reviewed=True) for m in messages]


async def test_required_model_review_rechecks_pending_instant_jobs_and_retry(db):
    quick = {**DEFAULTS, "instant_llm": True}
    strict = {**quick, "instant_llm": False}

    def switch(c):
        assert queue.capture(c, ME, "a", "我喜欢喝红茶", NOW, quick)
        instant = queue.claim(c, extraction=True, instant=True, now=NOW, config=quick)
        result = _reviewed(instant["messages"])
        assert result
        assert queue.commit_batch(c, instant, result, strict) == 0
        assert not c.execute("SELECT 1 FROM memories").fetchone()
        assert queue.schedule(c, ME.thread, NOW, strict, force=True)
        return queue.claim(c, extraction=True, instant=False, now=NOW, config=strict)

    job = await db.write(switch)

    async def unavailable(_):
        raise TimeoutError

    with pytest.raises(ReviewUnavailable):
        await extract(job["messages"], strict, unavailable)
    await db.write(lambda c: queue.finish(c, job, "ReviewUnavailable", config=strict))
    retry = await db.write(
        lambda c: queue.claim(c, extraction=True, now=NOW + 60, config=strict)
    )
    assert retry["ticket"] != job["ticket"]

    async def confirm(_):
        return '{"facts":[{"evidence":1,"quote":"我喜欢喝红茶","note":"喜欢喝红茶","kind":"preference","attribute":"preference.drink","value":"红茶","confidence":0.9,"importance":0.7}]}'

    drafts = await extract(retry["messages"], strict, confirm)
    assert await db.write(lambda c: queue.commit_batch(c, job, drafts, strict)) == 0
    assert await db.write(lambda c: queue.commit_batch(c, retry, drafts, strict)) == 1

    def admit_new(c):
        assert queue.capture(c, ME, "b", "我喜欢喝豆浆", NOW, strict)
        assert (
            queue.claim(c, extraction=True, instant=True, now=NOW + 60, config=strict)
            is None
        )
        assert list(map(tuple, c.execute("SELECT text,pinned FROM memories"))) == [
            ("喜欢喝红茶", 0)
        ]

    await db.write(admit_new)


async def test_continuing_activity_cannot_postpone_a_window_past_its_first_message_deadline(
    db,
):
    config = {**DEFAULTS, "idle_seconds": 60, "batch_messages": 25}
    at = datetime.now().replace(hour=8, minute=0, second=0).timestamp()

    def exercise(c):
        for i in range(3):
            assert queue.capture(c, ME, str(i), f"讨论了方案{i}", at + i * 25, config)
        assert c.execute("SELECT ready_at FROM buffers").fetchone()[0] == at + 60
        queue.prepare(c, config, at + 58)
        queue.tick(c, config, at + 58)
        assert not queue.claim(c, extraction=True, now=at + 59, config=config)
        queue.tick(c, config, at + 60)
        job = queue.claim(c, extraction=True, now=at + 61, config=config)
        assert len(job["messages"]) == 3

    await db.write(exercise)


@pytest.mark.parametrize("budget", [0, 1, 4])
async def test_retry_budget_survives_interruption_and_manual_requeue(db, budget):
    cfg = {**DEFAULTS, "instant_llm": True, "extract_retries": budget}

    def exercise(c):
        assert queue.capture(c, ME, "post", "今天出发去成都", NOW, cfg)
        for n in range(1, budget + 2):
            job = queue.claim(c, extraction=True, now=NOW + 500, config=cfg)
            assert job and job["attempts"] == n
            if n == 3:
                queue.recover(c, NOW, budget)
            else:
                queue.finish(c, job, "ReviewEvidence", config=cfg)
            queue.prepare(c, cfg, NOW + 500, provider_changed=True)
        assert queue.claim(c, extraction=True, now=NOW + 800, config=cfg) is None
        assert jobs(c)[0]["state"] == "failed"
        assert queue.pending_count(c) == 0
        queue.retry(c, job["id"], cfg)
        retried = queue.claim(c, extraction=True, now=NOW + 900, config=cfg)
        assert retried["id"] == job["id"] and retried["attempts"] == 1
        assert retried["ticket"] != job["ticket"]

    await db.write(exercise)


@pytest.mark.parametrize("offset", [-1, 1])
async def test_retention_reserves_pending_rows_and_breaks_timestamp_ties_by_id(
    db, offset
):
    config = {**DEFAULTS, "evidence_limit": 100}

    def exercise(c):
        assert queue.capture(c, ME, "pending", "我喜欢喝茶", NOW + offset, config)
        for i in range(100):
            assert source(c, ME, str(i), "同秒到达", NOW, processed=True)
        while prune_retained_data(c, NOW + 10, config):
            pass
        assert queue.pending_count(c) == 1
        assert c.execute("SELECT count(*) FROM evidence").fetchone()[0] == 100
        assert not c.execute("SELECT 1 FROM evidence WHERE message_id='0'").fetchone()
        assert c.execute("SELECT 1 FROM evidence WHERE message_id='1'").fetchone()

    await db.write(exercise)


async def test_failure_capacity_retry_tickets_and_retention(db):
    config = {
        **DEFAULTS,
        "queue_limit": 1,
        "instant_llm": True,
        "pending_days": 3,
        "evidence_days": 1,
    }

    def exercise(c):
        assert queue.capture(c, ME, "one", "我喜欢喝茶", NOW, config)
        for attempt in range(3):
            job = queue.claim(c, extraction=True, now=NOW + 300, config=config)
            assert job["attempts"] == attempt + 1
            queue.finish(c, job, "TimeoutError")
        failed = job["id"]
        assert not queue.claim(c, extraction=True, now=NOW + 300, config=config)
        assert queue.capture(c, ME, "two", "我喜欢喝牛奶", NOW, config)
        with pytest.raises(ValueError, match="已满"):
            queue.retry(c, failed, config)
        progress = queue.CaptureProgress()
        assert not queue.capture(
            c, ME, "three", "我喜欢喝果汁", NOW, config, progress=progress
        )
        assert progress.full
        fresh = queue.claim(c, extraction=True, now=NOW + 300, config=config)
        assert queue.commit_batch(c, fresh, _reviewed(fresh["messages"]), config) == 1
        queue.retry(c, failed, config)
        retried = queue.claim(c, extraction=True, now=NOW + 300, config=config)
        assert retried["attempts"] == 1 and retried["ticket"] != job["ticket"]
        assert queue.commit_batch(c, job, _reviewed(job["messages"]), config) == 0
        queue.recover(c, NOW)
        assert (
            queue.commit_batch(c, retried, _reviewed(retried["messages"]), config) == 0
        )
        for _ in range(2):
            job = queue.claim(c, extraction=True, now=NOW + 300, config=config)
            queue.recover(c, NOW)
        assert not queue.claim(c, extraction=True, now=NOW + 300, config=config)
        c.execute("INSERT INTO pauses VALUES (?,?)", (ME.owner, NOW))
        with pytest.raises(ValueError):
            queue.retry(c, failed, config)
        c.execute("DELETE FROM pauses")
        assert queue.capture(
            c, ME, "four", "我喜欢喝豆浆", NOW, {**config, "instant_llm": False}
        )
        c.execute(
            "INSERT INTO decisions VALUES ('confirm','other','session','清空','[]',?)",
            (NOW + 86460,),
        )
        while prune_retained_data(c, NOW + 86401, config):
            pass
        assert not c.execute("SELECT 1 FROM evidence").fetchone()
        assert not c.execute("SELECT 1 FROM jobs WHERE state='failed'").fetchone()
        assert not c.execute("SELECT 1 FROM buffers").fetchone()
        assert c.execute("SELECT sum(count) FROM activity_days").fetchone()[0] == 3
        assert c.execute("SELECT token FROM decisions").fetchone()[0] == "confirm"
        assert dict(c.execute("SELECT category,total FROM failure_counts")) == {
            "TimeoutError": 1,
            "Interrupted": 1,
            "PendingExpired": 2,
        }
        assert not queue.capture(c, ME, "one", "我喜欢喝茶", NOW + 86402, config)
        with pytest.raises(ValueError):
            queue.retry(c, failed, config)
        assert c.execute("SELECT count(*) FROM memories").fetchone()[0] == 1

    await db.write(exercise)


@pytest.mark.parametrize("capacity", [1, 10])
async def test_foreground_selection_fills_only_the_matching_passive_source(
    db, capacity
):
    config = {**DEFAULTS, "instant_llm": True, "queue_limit": capacity}

    def exercise(c):
        text = "最近开始学画画"
        assert queue.capture(c, ME, "a", text, NOW, config)
        for body, pid in ((text + "呀", "wrong"), (text, "known"), (text, "other")):
            assert not queue.capture(c, ME, "a", body, NOW, config, provider=pid)
        job = queue.claim(c, extraction=True, now=NOW, config=config)
        assert job["provider"] == "known"
        assert len(job["messages"]) == 1
        queue.finish(c, job)
        assert not queue.claim(c, extraction=True, now=NOW, config=config)

    await db.write(exercise)


async def test_provider_change_unblocks_the_oldest_window_without_resetting_retries(db):
    config = {**DEFAULTS, "instant_llm": True}

    def exercise(c):
        now = time.time()
        assert queue.capture(c, ME, "a", "最近开始学画画", now, config)
        assert queue.capture(c, ME, "b", "画了第一幅花鸟图", now, config)
        job = queue.claim(c, extraction=True, now=now, config=config)
        queue.finish(c, job, "ReviewUnavailable")
        queue.prepare(c, config, now)
        assert queue.claim(c, extraction=True, now=now, config=config) is None
        updated = {**config, "extract_provider": "new"}
        for expected in (2, 3):
            queue.prepare(c, updated, now, provider_changed=True)
            retry = queue.claim(c, extraction=True, now=now, config=updated)
            assert retry["attempts"] == expected and retry["id"] == job["id"]
            queue.finish(c, retry, "ReviewUnavailable")
        queue.prepare(c, updated, now, provider_changed=True)
        other = queue.claim(c, extraction=True, now=now, config=updated)
        assert other["messages"][0].key == "b" and other["attempts"] == 1
        assert (
            c.execute("SELECT state FROM jobs WHERE id=?", (job["id"],)).fetchone()[0]
            == "failed"
        )

    await db.write(exercise)


async def test_old_retry_stays_visible_while_running_and_after_history_rotation(db):
    """An old task ID must not hide a successful retry or evict its new report."""
    config = {**DEFAULTS, "instant_llm": True}

    def exercise(c):
        assert queue.capture(c, ME, "old", "我喜欢喝绿茶", NOW, config)
        for _ in range(3):
            job = queue.claim(c, extraction=True, now=NOW + 300, config=config)
            queue.finish(c, job, "ReviewEvidence", config=config)
        target = job["id"]
        c.executemany(
            "INSERT INTO jobs(kind,state,created_at,updated_at,ready_at) VALUES('check','done',?,?,?)",
            [(NOW, NOW, NOW)] * 270,
        )
        queue.retry(c, target, config)
        assert jobs(c)[0]["id"] == target
        job = queue.claim(c, extraction=True, now=time.time() + 1, config=config)
        assert job["id"] == target and jobs(c)[0]["state"] == "running"
        assert queue.commit_batch(c, job, _reviewed(job["messages"]), config) == 1
        queue.reap(c, config, time.time())
        history = jobs(c, include_failures=True)
        assert len(history) == 24
        assert (
            history[0]["id"] == target
            and history[0]["added"] == 1
            and history[0]["state"] == "done"
        )
        assert (
            c.execute("SELECT count(*) FROM jobs WHERE state='done'").fetchone()[0]
            == 256
        )

    await db.write(exercise)


async def test_failure_burst_is_bounded_before_periodic_cleanup(db):
    config = {**DEFAULTS, "queue_limit": 2, "instant_llm": True}

    def exercise(c):
        for key in ("first", "second", "third", "fourth"):
            assert queue.capture(c, ME, key, "我喜欢骑车", NOW, config)
            for _ in range(3):
                job = queue.claim(c, extraction=True, now=NOW + 300, config=config)
                queue.finish(c, job, "sensitive provider details", config=config)
        assert [
            tuple(r)
            for r in c.execute(
                "SELECT j.error,e.message_id FROM jobs j JOIN evidence e ON j.id=e.job_id ORDER BY j.id"
            )
        ] == [("OtherError", "third"), ("OtherError", "fourth")]
        assert dict(c.execute("SELECT category,total FROM failure_counts")) == {
            "OtherError": 4,
            "PendingExpired": 2,
        }
        assert not queue.capture(c, ME, "first", "我喜欢骑车", NOW, config)
        assert queue.capture(c, ME, "fresh", "我喜欢骑车", NOW, config)
        job = queue.claim(c, extraction=True, now=NOW + 300, config=config)
        proposals = _reviewed(job["messages"])
        c.execute("UPDATE evidence SET text='我喜欢跑步' WHERE job_id=?", (job["id"],))
        assert not queue.commit_batch(c, job, proposals, config)
        assert not c.execute("SELECT 1 FROM memories").fetchone()

    await db.write(exercise)


async def test_pending_inflight_withdrawal_cancels_lease_and_requeues_only_other_sources(
    db,
):
    config = {**DEFAULTS, "batch_messages": 2}

    def exercise(c):
        for i, body in enumerate(("我喜欢喝绿茶", "我喜欢吃苹果")):
            assert queue.capture(
                c,
                ME,
                str(i),
                body,
                NOW,
                config,
                link=HostTurn(i + 1, f"turn-{i}", f"address-{i}"),
            )
        lease = queue.claim(c, extraction=True, now=NOW + 1, config=config)
        stale = _reviewed(lease["messages"])
        uid = c.execute("SELECT uid FROM evidence WHERE turn_id='turn-0'").fetchone()[0]
        revoke(c, [uid])
        assert queue.commit_batch(c, lease, stale, config) == 0
        assert not c.execute("SELECT 1 FROM memories").fetchone()
        assert not queue.capture(
            c,
            ME,
            "replay",
            "我喜欢喝绿茶",
            NOW,
            config,
            link=HostTurn(1, "turn-0", "address-0"),
        )
        queue.tick(c, config, NOW + config["idle_seconds"] + 1)
        lease = queue.claim(
            c, extraction=True, now=NOW + config["idle_seconds"] + 1, config=config
        )
        assert [m.text for m in lease["messages"]] == ["我喜欢吃苹果"]
        assert queue.commit_batch(c, lease, _reviewed(lease["messages"]), config) == 1

    await db.write(exercise)


async def test_onebot_withdrawal_revokes_only_the_addressed_turn_and_lease(db):
    who = Identity(
        "aiocqhttp", "p", "123@host", "role", "301", "401", "c", "p:GroupMessage:401"
    )
    peer = replace(who, user_id="302")
    config = {
        **DEFAULTS,
        "batch_messages": 4,
        "image_captions": True,
        "capture_replies": True,
    }
    ledger = Ledger(None, db, lambda: None)

    def begin(c):
        assert queue.capture(c, who, "-7", "我喜欢喝绿茶", NOW, config)
        assert queue.capture(c, who, "-7", "茶杯放在书桌上", NOW, config, role="image")
        assert queue.capture(
            c,
            who,
            "reply:test",
            "给你泡一杯绿茶",
            NOW,
            config,
            role="assistant",
            reply_to="-7",
        )
        assert queue.capture(c, peer, "-7", "我喜欢吃苹果", NOW, config, reply_to="-7")
        return queue.claim(c, extraction=True, now=NOW + 1, config=config)

    lease = await db.write(begin)
    assert len(lease["messages"]) == 4
    assert await db.read(lambda c: queue.dispatchable(c, lease, config))
    address = onebot_address("p", "123", "401", "301", "-7")
    ledger.withdraw(address)
    ledger.withdraw(address)
    await ledger.flush()

    def check(c):
        assert not queue.dispatchable(c, lease, config)
        assert queue.commit_batch(c, lease, _reviewed(lease["messages"]), config) == 0
        assert [
            tuple(row) for row in c.execute("SELECT user_id,job_id FROM evidence")
        ] == [("302", None)]
        for other in [
            replace(who, adapter_id="other"),
            replace(who, bot_id="124@host"),
            replace(who, group_id="402"),
            replace(who, group_id=""),
        ]:
            assert source(c, other, "-7", "我喜欢吃苹果", NOW)
        assert not source(
            c, replace(who, conversation_id="new"), "-7", "我喜欢喝绿茶", NOW
        )
        assert source(c, who, "7", "我喜欢吃苹果", NOW)
        assert (
            c.execute("SELECT count(*) FROM erasures WHERE kind='onebot'").fetchone()[0]
            == 1
        )
        queue.tick(c, config, NOW + config["idle_seconds"] + 1)
        fresh = queue.claim(
            c, extraction=True, now=NOW + config["idle_seconds"] + 1, config=config
        )
        assert [m.text for m in fresh["messages"]] == ["我喜欢吃苹果"]

    await db.write(check)


async def test_onebot_legacy_evidence_recall_after_expiry_and_restore(db):
    who = Identity(
        "aiocqhttp", "p", "123@host", "role", "301", "", "c", "p:FriendMessage:301"
    )
    config = {**DEFAULTS, "evidence_days": 1}

    def setup(c):
        item = source(c, who, "8", "我喜欢喝果汁", NOW, processed=True)
        [draft] = local_extract([item])
        remember(c, who, draft, config, source_kind="auto")
        c.execute("DROP TABLE onebot_links")

    await db.write(setup)
    backups = Backups(db, config)
    backup = await backups.create()
    await db.write(install_windows)
    await db.write(install_windows)
    await db.write(lambda c: prune_retained_data(c, NOW + 86405, config))
    assert not await db.read(lambda c: c.execute("SELECT 1 FROM evidence").fetchone())
    assert await db.read(lambda c: c.execute("SELECT 1 FROM memories").fetchone())
    ledger = Ledger(None, db, lambda: None)
    ledger.withdraw(onebot_address("p", "123", "", "301", "8"))
    await ledger.flush()
    assert not await db.read(lambda c: c.execute("SELECT 1 FROM memories").fetchone())
    await backups.restore(backup)
    assert not await db.read(lambda c: c.execute("SELECT 1 FROM memories").fetchone())
    assert not any((await check_indexes(db)).values())


@pytest.mark.parametrize("budget", [0, 1])
async def test_partial_withdrawal_preserves_failed_window_retry_budget(db, budget):
    """Removing one source must not silently authorize a fresh round of paid calls."""
    cfg = {**DEFAULTS, "batch_messages": 2, "extract_retries": budget}

    def withdraw(c):
        for i in range(2):
            assert queue.capture(c, ME, str(i), f"我报名了课程{i}", NOW, cfg)
        job = queue.claim(c, extraction=True, now=NOW + 1, config=cfg)
        queue.finish(c, job, "ReviewJSON", config=cfg)
        first = c.execute("SELECT uid FROM evidence ORDER BY id LIMIT 1").fetchone()[0]
        revoke(c, [first])
        queue.tick(c, cfg, NOW + cfg["idle_seconds"] + 60)
        [report] = jobs(c)
        assert (report["attempts"], report["total"], report["error"]) == (
            1,
            1,
            "ReviewJSON",
        )
        if not budget:
            assert report["state"] == "failed"
            assert not queue.claim(c, extraction=True, now=NOW + 500, config=cfg)
            queue.retry(c, job["id"], cfg)
        retry = queue.claim(c, extraction=True, now=NOW + 500, config=cfg)
        assert retry["attempts"] == budget + 1
        assert [m.text for m in retry["messages"]] == ["我报名了课程1"]
        queue.finish(c, retry, "ReviewJSON", config=cfg)
        assert jobs(c)[0]["state"] == "failed"

    await db.write(withdraw)


async def test_committed_withdrawal_preserves_independent_support_after_raw_expiry_and_restore(
    db,
):
    config = {**DEFAULTS, "evidence_days": 1}

    def setup(c):
        ids = []
        for i in range(2):
            fragment = source(
                c,
                ME,
                str(i),
                "我喜欢喝果汁",
                NOW + i,
                link=HostTurn(i + 1, str(i), f"address-{i}"),
                processed=True,
            )
            ids.append(fragment.id)
            [draft] = local_extract([fragment])
            remember(c, ME, draft, config, source_kind="auto")
        remember(
            c,
            ME,
            Draft("我喜欢喝果汁；我喜欢喝果汁", "summary", tuple(ids), event_at=NOW),
            config,
            source_kind="summary",
        )
        assert c.execute("SELECT count(*) FROM memories").fetchone()[0] == 2
        return tuple(
            row[0] for row in c.execute("SELECT uid FROM evidence ORDER BY id")
        )

    first, second = await db.write(setup)
    backups = Backups(db, config)
    backup = await backups.create()
    await db.write(lambda c: prune_retained_data(c, NOW + 86405, config))
    assert not await db.read(lambda c: c.execute("SELECT 1 FROM evidence").fetchone())
    assert await db.write(lambda c: revoke(c, [first])) == 1
    assert await db.read(
        lambda c: [r[0] for r in c.execute("SELECT kind FROM memories")]
    ) == ["preference"]
    await backups.restore(backup)
    assert await db.read(
        lambda c: [r[0] for r in c.execute("SELECT uid FROM memory_sources")]
    ) == [second]
    assert await db.write(lambda c: revoke(c, [second])) == 1
    assert not await db.read(lambda c: c.execute("SELECT 1 FROM memories").fetchone())
    assert not any((await check_indexes(db)).values())


async def test_review_error_retry_retains_specific_diagnostic(db):
    config = {**DEFAULTS, "instant_llm": True, "extract_retries": 0}

    def exercise(c):
        assert queue.capture(c, ME, "review", "我整理了工作台", NOW, config)
        job = queue.claim(c, extraction=True, now=NOW + 300, config=config)
        assert job
        queue.finish(
            c, job, "ReviewEvidence", config=config, review={"time": 1, "source": 2}
        )
        report = jobs(c)[0]
        assert report["state"] == "failed" and report["review_counts"] == {
            "time": 1,
            "source": 2,
        }
        queue.retry(c, job["id"], config)
        retry = queue.claim(c, extraction=True, now=NOW + 500, config=config)
        assert retry["attempts"] == 1 and retry["error"] == "ReviewEvidence"
        queue.defer_unsent(c, retry, 10)
        resumed = queue.claim(c, extraction=True, now=NOW + 600, config=config)
        assert resumed["attempts"] == 1 and resumed["error"] == "ReviewEvidence"
        assert not c.execute(
            "SELECT 1 FROM job_review WHERE job_id=?", (job["id"],)
        ).fetchone()

    await db.write(exercise)


async def test_bulk_retry_and_ignore_leave_active_jobs_and_memories_intact(db):
    config = {**DEFAULTS, "queue_limit": 3, "instant_llm": True, "extract_retries": 0}

    def exercise(c):
        for key in ("one", "two"):
            assert queue.capture(c, ME, key, "我喜欢骑车", NOW, config)
            job = queue.claim(c, extraction=True, now=NOW + 300, config=config)
            queue.finish(c, job, "ReviewProvider", config=config)
        assert queue.capture(c, ME, "active", "我喜欢游泳", NOW, config)
        accepted, remaining = queue.retry_failed(c, {**config, "queue_limit": 2})
        assert (accepted, remaining) == (1, 1)
        assert queue.ignore_failed(c) == (1, 1)
        assert not c.execute("SELECT 1 FROM jobs WHERE state='failed'").fetchone()
        assert queue.pending_count(c) == 2
        assert not queue.capture(c, ME, "two", "我喜欢骑车", NOW, config)

    await db.write(exercise)


async def test_bulk_retry_skips_duplicate_active_administrative_task(db):
    def exercise(c):
        c.execute(
            "INSERT INTO jobs(kind,state,created_at,updated_at,ready_at) VALUES ('backup','failed',?,?,?)",
            (NOW, NOW, NOW),
        )
        c.execute(
            "INSERT INTO jobs(kind,state,created_at,updated_at,ready_at) VALUES ('backup','pending',?,?,?)",
            (NOW, NOW, NOW),
        )
        assert queue.retry_failed(c, DEFAULTS) == (0, 1)
        assert (
            c.execute(
                "SELECT count(*) FROM jobs WHERE kind='backup' AND state='pending'"
            ).fetchone()[0]
            == 1
        )

    await db.write(exercise)
