"""Real peer identity, private consent and delivery-time authorization checks."""

import asyncio
import json
import time
from dataclasses import replace
from datetime import datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo


async def check_partners(
    instance, caller, incoming, dispatch, set_policy, peer_name, post
):
    """Exercise the Python contract with a registered peer and real host events."""
    from astrbot.core.platform.platform_metadata import PlatformMetadata
    from data.plugins.astrbot_plugin_yunjian_memory.yun.intake import (
        resolve as identify,
    )
    from data.plugins.astrbot_plugin_yunjian_memory.yun.records import (
        remember,
    )
    from data.plugins.astrbot_plugin_yunjian_memory.yun.records import (
        source as store,
    )
    from data.plugins.astrbot_plugin_yunjian_memory.yun.write import extract

    context = instance.memory.context
    for invalid in [peer_name, SimpleNamespace(name=peer_name), instance]:
        try:
            instance.capabilities(caller=invalid)
        except PermissionError:
            pass
        else:
            raise AssertionError("Caller supplied an unregistered identity")
    caps = instance.capabilities(caller=caller)
    assert caps["offline_recheck"] and caps["contract_version"] == 1
    assert {"plan_status", "ids", "include_dormant"} <= set(caps["filters"])
    opts = {"caller": caller, "source": {"user_id": "speaker"}}
    event = incoming("查一下我的记录")
    first = await instance.query_memories(event, **opts, limit=1)
    assert first["next_cursor"] and len(first["items"]) == 1
    second = await instance.query_memories(
        event, **opts, limit=1, cursor=first["next_cursor"]
    )
    assert second["items"][0]["id"] != first["items"][0]["id"]
    for changed in (
        {"event": incoming("再查查", user="other")},
        {"source": {"group_id": "A"}},
        {"filters": {"subjects": ["reported"]}},
    ):
        try:
            await instance.query_memories(
                **({"event": event, **opts} | changed), cursor=first["next_cursor"]
            )
        except ValueError:
            pass
        else:
            raise AssertionError("Foreign continuation accepted")
    refs = [page["items"][0]["ref"] for page in (first, second)]
    recheck = {"caller": caller, "purpose": "recall"}
    resolved = await instance.resolve_refs(event, **recheck, refs=refs)
    assert [r["ref"] for r in resolved["items"]] == refs
    assert not (
        await instance.resolve_refs(
            incoming("看看", user="other"), **recheck, refs=refs
        )
    )["items"]
    assert not (
        await instance.resolve_refs(
            event, **recheck, refs=[{**refs[0], "revision": 9999}]
        )
    )["items"]
    assert not (
        await instance.resolve_refs(event, caller=caller, refs=refs, purpose="followup")
    )["items"]
    # The private adapter exists only inside this disposable host.
    adapter = SimpleNamespace(meta=lambda: PlatformMetadata("test", "test", "demo"))
    original = context.platform_manager
    context.platform_manager = SimpleNamespace(platform_insts=[adapter])
    unavailable = {"status": "unavailable"}
    try:
        initial = incoming("想安排一个提醒")
        await dispatch(initial)
        source = {"user_id": "speaker", "source_session_id": initial.unified_msg_origin}
        page = await instance.query_memories(
            initial,
            caller=caller,
            source=source,
            purpose="followup",
            filters={
                "query": "芒果",
                "include_participation": True,
                "include_timing": True,
            },
        )
        row = page["items"][0]
        assert row["participation"]["is_owner"] and row["target_time"] is None
        assert row["time_precision"] == "unknown"
        when = time.time()
        params = {
            "caller": caller,
            "purpose": "followup",
            "audience": "private",
            "refs": [row["ref"]],
            "due_window": {"start": when - 5, "end": when + 1800},
        }
        assert (
            await instance.bind_followup(incoming("提醒一下", group="A"), **params)
            == unavailable
        )
        assert (
            await instance.bind_followup(incoming("别人的事", user="other"), **params)
            == unavailable
        )
        assert (
            await instance.bind_followup(initial, **{**params, "audience": "group"})
            == unavailable
        )

        async def confirm():
            challenge = await instance.bind_followup(initial, **params)
            assert challenge["status"] == "consent_required", challenge
            reply = incoming(challenge["confirmation"])
            # A synthesized event without a live host receipt is insufficient.
            assert await instance.bind_followup(reply, **params) == unavailable
            await dispatch(reply)
            # Host wall-clock timestamps may round down across the challenge.
            # The new, observed event still follows issuance in process time.
            receipt = reply.get_extra("yunjian.source")
            receipt.observed_at = int(receipt.observed_at)
            assert (
                await instance.bind_followup(
                    reply,
                    **{**params, "due_window": {"start": when, "end": when + 7200}},
                )
                == unavailable
            )
            bound = await instance.bind_followup(reply, **params)
            assert bound["status"] == "ok", bound
            assert await instance.bind_followup(reply, **params) == unavailable
            return bound["handle"]

        ticket = await confirm()
        job = {"job_id": "fixture-1", "caller": caller}

        async def resolve(handle, phase="generate", **kw):
            return await instance.resolve_followup(handle, phase=phase, **(job | kw))

        assert await resolve(ticket, "send") == unavailable
        generation = await resolve(ticket)
        assert set(generation["item"]) == {"text", "plan_status", "event_at"}
        assert await resolve(ticket) == generation
        assert await resolve(ticket, "send", job_id="other") == unavailable
        sends = await asyncio.gather(resolve(ticket, "send"), resolve(ticket, "send"))
        assert sum(r["send"] for r in sends) == 1
        assert all(r["audience"] == initial.unified_msg_origin for r in sends)
        assert await resolve(ticket) == unavailable
        # A later, independently summarized event must revoke the original
        # reference and consent even after generation has succeeded.
        who = await identify(instance.memory, initial)

        midnight = (
            datetime.fromtimestamp(when, ZoneInfo("Asia/Shanghai"))
            .replace(hour=0, minute=0, second=0, microsecond=0)
            .timestamp()
        )

        async def change_plan(at, target, status):
            mem = instance.memory
            body = (
                f"我计划{target}交插画作业"
                if status == "pending"
                else f"我已取消{target}交插画作业的计划"
            )
            msg = await mem.db.write(
                lambda c: store(
                    c,
                    who,
                    f"plan-{status}-{int(at)}",
                    body,
                    at,
                    zone="Asia/Shanghai",
                    processed=True,
                )
            )

            async def decide(_):
                return json.dumps(
                    {
                        "events": [
                            {
                                "scene": "@{speaker}" + body[1:],
                                "time": target,
                                "plan_status": status,
                                "evidence": [1],
                            }
                        ]
                    }
                )

            [draft] = await extract([replace(msg, identity=who)], mem.config, decide)
            assert draft.plan_status == status and draft.event_at is not None
            return await mem.db.write(lambda c: remember(c, who, draft, mem.config))

        plan = await change_plan(midnight - 60, "后天下午三点", "pending")
        result = await instance.query_memories(
            initial,
            caller=caller,
            source=source,
            purpose="followup",
            filters={"ids": [plan]},
        )
        prior = params["refs"]
        params["refs"] = [result["items"][0]["ref"]]
        scheduled = await confirm()
        assert (await resolve(scheduled))["status"] == "ok"
        # Identical words before and after midnight refer to different days.
        other = await change_plan(midnight - 30, "明天下午三点", "cancelled")
        assert (await resolve(scheduled))["status"] == "ok"
        final = await change_plan(midnight, "明天下午三点", "cancelled")
        assert await resolve(scheduled, "send") == unavailable
        assert not (
            await instance.resolve_refs(
                initial, caller=caller, purpose="followup", refs=params["refs"]
            )
        )["items"]
        assert not (
            await instance.query_memories(
                initial,
                caller=caller,
                source=source,
                filters={"ids": [plan, final], "plan_status": "pending"},
            )
        )["items"]
        params["refs"] = prior
        await post(
            "batch", {"action": "delete", "confirm": True, "ids": [plan, other, final]}
        )
        initial = incoming("请继续核对跟进")
        await dispatch(initial)
        cancelled = await confirm()
        assert (await resolve(cancelled))["status"] == "ok"
        await instance.cancel_followup(cancelled, caller=caller)
        assert await resolve(cancelled, "send") == unavailable

        paused = await confirm()
        assert (await resolve(paused))["status"] == "ok"
        for action in ("暂停", "恢复"):
            admin = incoming("云笺 " + action)
            admin.role = "admin"
            replies = [reply async for reply in instance.yunjian(admin, action)]
            assert action in replies[0].get_plain_text()
        assert await resolve(paused, "send") == unavailable

        async def fresh():
            event = incoming("重新发起跟进")
            await dispatch(event)
            result = await instance.query_memories(
                event,
                caller=caller,
                source=source,
                purpose="followup",
                filters={"ids": [row["id"]]},
            )
            params["refs"] = [result["items"][0]["ref"]]
            return event, result

        initial, page = await fresh()
        revoked = await confirm()
        assert (await resolve(revoked))["status"] == "ok"
        await set_policy(deny_users=["another-user"])
        assert (await resolve(revoked))["status"] == "ok"
        await set_policy(deny_users=["speaker"])
        await set_policy(deny_users=[])
        assert await resolve(revoked, "send") == unavailable
        assert not (
            await instance.resolve_refs(
                incoming("查看"), caller=caller, refs=params["refs"], purpose="followup"
            )
        )["items"]
        assert (
            await instance.poll_invalidations(caller=caller, binding=page["binding"])
        )["items"] == params["refs"]

        initial, page = await fresh()
        edited = await confirm()
        assert (await resolve(edited))["status"] == "ok"
        await instance.memory.db.write(
            lambda c: (
                c.execute(
                    "UPDATE memories SET revision=revision+1 WHERE id=?", (row["id"],)
                ).rowcount
            )
        )
        assert await resolve(edited, "send") == unavailable
        assert not (
            await instance.resolve_refs(
                initial, caller=caller, refs=params["refs"], purpose="followup"
            )
        )["items"]
        initial, page = await fresh()
        row = page["items"][0]

        pending = await confirm()
        assert (await resolve(pending))["status"] == "ok"
        poll = {"caller": caller, "binding": page["binding"]}
        checkpoint = await instance.poll_invalidations(**poll)
        assert not checkpoint["reset"] and not checkpoint["items"]
        assert (await instance.poll_invalidations(caller=caller, binding="unknown"))[
            "reset"
        ]
        await set_policy(deny_users=["speaker"])
        assert await resolve(pending, "send") == unavailable
        notices = await instance.poll_invalidations(checkpoint["next_cursor"], **poll)
        assert notices["items"] == [r["ref"] for r in page["items"]]
        assert all(set(r) == {"binding", "id", "revision"} for r in notices["items"])
        assert not (await instance.poll_invalidations(notices["next_cursor"], **poll))[
            "items"
        ]
        await set_policy(deny_users=[])
        assert await resolve(pending, "send") == unavailable
        assert not (
            await instance.resolve_refs(
                incoming("查看"), caller=caller, refs=[row["ref"]], purpose="followup"
            )
        )["items"]
        await set_policy(trusted_plugins=[peer_name])
        assert await resolve(pending, "send") == unavailable
        assert (await instance.poll_invalidations(**poll))["reset"]
        await set_policy(trusted_plugins=[])
        assert instance.capabilities(caller=caller)["contract_version"] == 1
        assert (await instance.poll_invalidations(**poll))["reset"]
        for text in (
            "花园清单准备播种",
            "花园清单预约浇水",
            "花园清单明天买苗",
            "花园清单周末施肥",
        ):
            admin = incoming("云笺 记住 " + text)
            admin.role = "admin"
            saved = [reply async for reply in instance.yunjian(admin, "记住 " + text)]
            assert "已记住" in saved[0].get_plain_text()
        watched = await instance.query_memories(
            incoming("查花园清单"),
            caller=caller,
            source=source,
            filters={"query": "花园清单"},
        )
        original_refs = [r["ref"] for r in watched["items"]]
        deleted, expired, changed, kept = original_refs
        await post(
            "batch", {"action": "delete", "confirm": True, "ids": [deleted["id"]]}
        )

        def change_sources(conn):
            conn.execute(
                "UPDATE memories SET valid_to=? WHERE id=?",
                (time.time() - 1, expired["id"]),
            )
            conn.execute(
                "UPDATE memories SET conversation_id='another-window' WHERE id=?",
                (changed["id"],),
            )

        await instance.memory.db.write(change_sources)
        remaining = await instance.resolve_refs(
            incoming("再确认花园清单"),
            caller=caller,
            refs=original_refs,
            purpose="recall",
        )
        assert [r["ref"] for r in remaining["items"]] == [kept]
        invalidations = await instance.poll_invalidations(
            None, caller=caller, binding=watched["binding"]
        )
        assert {r["id"] for r in invalidations["items"]} == {
            r["id"] for r in original_refs[:-1]
        }
        await post(
            "batch",
            {
                "action": "delete",
                "confirm": True,
                "ids": [r["id"] for r in original_refs[1:]],
            },
        )
    finally:
        context.platform_manager = original
    print(
        "Plugin API: authenticated pagination, private consent, send deduplication and invalidations: OK"
    )


async def check_onebot_followup(instance, caller, incoming, dispatch):
    """Keep private delivery bound to both live messages and the current login."""
    from astrbot.core.platform.platform_metadata import PlatformMetadata
    from data.plugins.astrbot_plugin_yunjian_memory.yun.origin import onebot_address

    context = instance.memory.context
    ledger = instance.memory.ledger
    contact = {"user": "12345", "bot": "45678", "platform": "aiocqhttp"}
    adapter = SimpleNamespace(
        meta=lambda: PlatformMetadata("aiocqhttp", "test", "demo"),
        bot=SimpleNamespace(_wsr_api_clients={"45678": object()}),
    )
    original = context.platform_manager
    context.platform_manager = SimpleNamespace(platform_insts=[adapter])
    try:
        event = incoming("云笺 记住 我喜欢陶艺", key="150", **contact)
        event.role = "admin"
        [saved] = [r async for r in instance.yunjian(event, "记住 我喜欢陶艺")]
        assert "已记住" in saved.get_plain_text()
        page = await instance.query_memories(
            event,
            caller=caller,
            purpose="followup",
            source={"user_id": contact["user"]},
            filters={"query": "陶艺"},
        )
        now = time.time()
        params = {
            "caller": caller,
            "purpose": "followup",
            "audience": "private",
            "refs": [page["items"][0]["ref"]],
            "due_window": {"start": now - 5, "end": now + 600},
        }
        outcomes = {}
        for index, reason in enumerate(("request", "confirmation", "login")):
            first, second = str(151 + index), str(-152 - index)
            request = incoming("请提醒我上陶艺课", key=first, **contact)
            await dispatch(request)
            prompt = await instance.bind_followup(request, **params)
            reply = incoming(prompt["confirmation"], key=second, **contact)
            await dispatch(reply)
            result = await instance.bind_followup(reply, **params)
            job = {"caller": caller, "job_id": first, "handle": result["handle"]}
            generated = await instance.resolve_followup(**job, phase="generate")
            assert generated["status"] == "ok"
            if reason == "login":
                adapter.bot._wsr_api_clients = {"99999": object()}
            else:
                source = first if reason == "request" else second
                ledger.withdraw(onebot_address("demo", "45678", "", "12345", source))
                if reason == "request":
                    await ledger.flush()
            outcome = await instance.resolve_followup(**job, phase="send")
            outcomes[reason] = outcome["status"]
        assert set(outcomes.values()) == {"unavailable"}, outcomes
    finally:
        context.platform_manager = original
    print("OneBot follow-up withdrawal and live account binding: OK")
