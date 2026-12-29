"""Real message dispatch on a disposable host, including a second plugin."""

import asyncio
import re
import time
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


async def check_dispatch(instance, manager, plugin: Path, post) -> None:
    """Exercise host routing and independent capture without invoking a chat provider."""
    from aiocqhttp import Event
    from astrbot.api.agents import TextPart
    from astrbot.api.event import AstrMessageEvent
    from astrbot.api.message_components import At, Forward, Image, Plain, Reply
    from astrbot.api.provider import ProviderRequest
    from astrbot.core.message.message_event_result import (
        MessageEventResult,
        ResultContentType,
    )
    from astrbot.core.pipeline.context import PipelineContext
    from astrbot.core.pipeline.process_stage.stage import ProcessStage
    from astrbot.core.pipeline.respond.stage import RespondStage
    from astrbot.core.pipeline.result_decorate.stage import ResultDecorateStage
    from astrbot.core.pipeline.scheduler import PipelineScheduler
    from astrbot.core.pipeline.waking_check.stage import WakingCheckStage
    from astrbot.core.platform.astrbot_message import (
        AstrBotMessage,
        Group,
        MessageMember,
    )
    from astrbot.core.platform.message_type import MessageType
    from astrbot.core.platform.platform_metadata import PlatformMetadata
    from astrbot.core.platform.sources.aiocqhttp.aiocqhttp_platform_adapter import (
        AiocqhttpAdapter,
    )
    from astrbot.core.star.star_handler import EventType, star_handlers_registry

    context = manager.context
    conversations = context.conversation_manager
    mem = instance.memory
    settings = await post("settings")
    for name, values in settings["presets"].items():
        assert values["mode"] == ("deep" if name == "deep" else "hybrid")
        assert values["full_capture"] and not values["capture_whitelist_enabled"]
        assert not values["instant_llm"] and not settings["values"]["instant_llm"]
        assert (
            values["extract_detail"]
            == {"light": "精简", "balanced": "日常", "deep": "细致"}[name]
        )
        assert (
            values["batch_messages"],
            values["extract_limit"],
            values["idle_seconds"],
        ) == {
            "light": (100, 6, 7200),
            "balanced": (50, 8, 3600),
            "deep": (30, 10, 1800),
        }[name]
        assert not {
            "capture_sessions",
            "commands_enabled",
            "allow_groups",
            "allow_users",
            "custom_rules",
            "evidence_days",
        } & set(values)

    async def set_policy(**changes):
        nonlocal settings
        settings = await post(
            "configure",
            {
                "values": {
                    **settings["values"],
                    "use_llm": True,
                    "extract_provider": "window-fixture",
                    "extract_interval_ms": 100,
                    "embedding_provider": "",
                    "mode": "keyword",
                    "rerank": False,
                    "deep_llm": False,
                    **changes,
                },
                "version": settings["version"],
                "confirm": True,
            },
        )

    class ObservedEvent(AstrMessageEvent):
        sends = 0
        stops = 0

        def stop_event(self):
            self.stops += 1
            super().stop_event()

        async def send(self, message):
            self.sends += 1
            if self.get_extra("fixture.failure"):
                raise OSError("Simulated delivery failure")
            await super().send(message)

    def incoming(
        text,
        *,
        group="",
        user="speaker",
        key=None,
        bot="robot",
        adapter="demo",
        session="",
        platform="test",
    ):
        obj = AstrBotMessage()
        obj.type = MessageType.GROUP_MESSAGE if group else MessageType.FRIEND_MESSAGE
        obj.self_id = bot
        obj.session_id = session or group or user
        obj.message_id = uuid.uuid4().hex if key is None else key
        obj.sender = MessageMember(user, "同名")
        obj.message = [Plain(text)]
        obj.message_str = text
        obj.raw_message = {}
        if group:
            obj.group = Group(group)
        return ObservedEvent(
            text, obj, PlatformMetadata(platform, "test", adapter), obj.session_id
        )

    async def read(sql, *params):
        return await mem.db.read(lambda c: [dict(r) for r in c.execute(sql, params)])

    async def dispatch(event, *, peer=False):
        await pipeline.execute(event)
        assert bool(event.is_wake) is peer
        assert not event.is_at_or_wake_command
        assert event.is_stopped() is not peer
        matches = event.get_extra("activated_handlers")
        assert len(matches) == int(peer)
        # The host stops unawakened events with an empty result of its own.
        assert event.stops == int(not peer) and not event.sends and not runtime_calls
        assert not event.get_result() or not event.get_result().chain
        if peer:
            assert peer_name in matches[0].handler_module_path
            assert event.get_extra("peer.handled") == 1
        await asyncio.wait_for(instance.intake.pending.join(), 5)

    async def chat(event, *, caption=""):
        umo = event.unified_msg_origin
        cid = await conversations.get_curr_conversation_id(umo)
        conversation = await conversations.get_conversation(umo, cid)
        req = ProviderRequest(prompt=event.message_str, conversation=conversation)
        if caption:
            req.extra_user_content_parts.append(
                TextPart(text=f"<image_caption>{caption}</image_caption>")
            )
        await instance.before_chat(event, req)
        return req

    async def drain():
        for _ in range(500):
            if not await read(
                "SELECT id FROM jobs WHERE kind='instant' AND state IN ('pending','running')"
            ):
                return
            await asyncio.sleep(0.01)
        raise AssertionError("Automatic job pending")

    private = incoming("我叫星河")
    group = incoming("我喜欢喝茉莉茶", group="A")
    for event in (
        private,
        group,
        incoming("备用", group="B"),
        incoming("备用", user="other"),
        incoming("备用", group="A", adapter="alternate"),
    ):
        await conversations.new_conversation(
            event.unified_msg_origin, event.get_platform_id()
        )
    cfg = context.get_config(group.unified_msg_origin)
    sessions = (await post("settings"))["sessions"]
    assert {group.unified_msg_origin, private.unified_msg_origin} <= set(sessions)
    cfg["platform_settings"]["friend_message_needs_wake_prefix"] = True
    cfg["wake_prefix"] = ["/"]
    runtime_calls = []

    class NoChat:
        def active_turn(self, umo):
            runtime_calls.append(umo)
            raise AssertionError("Passive observation must not start a chat")

    ctx = PipelineContext(
        cfg, manager, "default", conversations.db, agent_runtimes={"astrbot": NoChat()}
    )
    pipeline = PipelineScheduler(ctx)
    wake = WakingCheckStage()
    await wake.initialize(ctx)
    process = ProcessStage()
    await process.initialize(ctx)
    pipeline.stages = [wake, process]
    peer_name = "astrbot_plugin_yunjian_peer"
    directory = plugin.parent / peer_name
    directory.mkdir()
    (directory / "metadata.yaml").write_text(
        f"name: {peer_name}\nauthor: Test\ndesc: Test\nversion: 1.0.0\n",
        encoding="utf-8",
    )
    (directory / "main.py").write_text(
        "from astrbot.api.star import Star\nfrom astrbot.api.event import filter\n"
        "class Peer(Star):\n    @filter.regex('^同伴指令')\n"
        "    async def handle(self,event):\n"
        "        event.set_extra('peer.handled',event.get_extra('peer.handled',0)+1)\n",
        encoding="utf-8",
    )
    success, error = await manager.load(specified_dir_name=peer_name)
    assert success, error
    try:
        await set_policy(
            full_capture=True,
            instant_llm=False,
            capture_whitelist_enabled=False,
            capture_sessions=["demo:GroupMessage:other"],
        )
        # A cold selection loaded from the host is valid only if it already
        # existed at the time of dispatch.
        conversations.session_conversations.pop(private.unified_msg_origin)
        await dispatch(private)
        # An independently cancelled host dependency must not stop later events.
        with patch.object(mem, "access", side_effect=asyncio.CancelledError):
            await dispatch(incoming("这次查找被取消了", group="A"))
        await dispatch(group)
        await dispatch(incoming("同伴指令", group="A"), peer=True)
        rows = await read("SELECT * FROM evidence ORDER BY id")
        assert [r["text"] for r in rows] == [
            "我叫星河",
            "我喜欢喝茉莉茶",
            "同伴指令",
        ], list(mem.activity.recent)
        assert all(
            r["conversation_id"] and not r["processed"] and not r["job_id"]
            for r in rows
        )
        assert not await read("SELECT id FROM memories")
        await dispatch(incoming("我叫新用户", user="missing-cid"))
        await instance.intake.stop()
        unseen = incoming("我叫旧消息", user="late-cid")
        await pipeline.execute(unseen)
        assert instance.intake.pending.qsize() == 1
        await conversations.new_conversation(
            unseen.unified_msg_origin, unseen.get_platform_id()
        )
        instance.intake.start()
        await asyncio.wait_for(instance.intake.pending.join(), 5)
        unknown = incoming("我喜欢唱歌", group="A")
        unknown.set_extra("_trace_persona_id", "missing")
        await dispatch(unknown)
        await dispatch(incoming("我喜欢唱歌", group="A", user="robot"))
        cfg["disabled_plugins"] = [plugin.name]
        await dispatch(incoming("我喜欢唱歌", group="A"))
        cfg["disabled_plugins"] = []
        cfg["platform_settings"]["id_blacklist"] = [group.unified_msg_origin]
        await dispatch(incoming("我喜欢唱歌", group="A"))
        cfg["platform_settings"]["id_blacklist"] = []
        assert not await read(
            "SELECT 1 FROM evidence WHERE message_id=?", unseen.message_obj.message_id
        ), "Post-dispatch selection accepted"
        assert len(await read("SELECT id FROM evidence")) == 3
        await set_policy(full_capture=False)
        llm = incoming("我喜欢收集邮票", group="B")
        await dispatch(llm)
        assert len(await read("SELECT id FROM evidence")) == 3
        await chat(llm)
        assert len(await read("SELECT id FROM evidence")) == 4
        await set_policy(auto_capture=False, full_capture=True)
        blocked = incoming("我喜欢爬山", group="A")
        await dispatch(blocked)
        await chat(blocked)
        assert len(await read("SELECT id FROM evidence")) == 4
        await set_policy(
            auto_capture=True, capture_whitelist_enabled=True, capture_sessions=[]
        )
        await dispatch(incoming("我叫小白", group="A"))
        await chat(incoming("我叫小黄"))
        await set_policy(capture_sessions=[group.unified_msg_origin], deny_groups=["A"])
        await dispatch(incoming("我叫小蓝", group="A"))
        assert len(await read("SELECT id FROM evidence")) == 4
        await set_policy(deny_groups=[], instant_llm=True, queue_limit=10)
        await instance.intake.stop()
        for _ in range(12):
            await pipeline.execute(incoming("我喜欢滑雪", group="B"))
        assert instance.intake.pending.empty()
        for _ in range(12):
            await pipeline.execute(incoming("我喜欢滑雪", group="A", user="burst"))
        assert instance.intake.pending.qsize() == 10
        states = (await post("diagnostics"))["activity"]
        assert [r["state"] for r in states].count("full") == 2
        assert all(set(r) == {"state", "at"} for r in states)
        pause = incoming("/云笺 暂停", group="A", user="burst")
        pause.role = "admin"
        await pipeline.execute(pause)
        assert "暂停" in pause.get_result().get_plain_text()
        instance.intake.start()
        await asyncio.wait_for(instance.intake.pending.join(), 5)
        await dispatch(incoming("我喜欢滑雪", group="A", user="burst"))
        assert not await read("SELECT id FROM evidence WHERE user_id='burst'")
        await dispatch(incoming("我叫小红"))
        reply = incoming("我叫晨星", group="A")
        reply.message_obj.message.insert(
            0, Reply(id="foreign", sender_id="another", chain=[Plain("我叫他人")])
        )
        await dispatch(reply)
        await drain()
        only = await read("SELECT * FROM memories")
        assert [r["text"] for r in only] == ["同名的名字是晨星"] and not only[0][
            "pinned"
        ], only
        assert (
            await read(
                "SELECT reply_to FROM evidence WHERE reply_to='foreign' AND text='' AND processed=1"
            )
        ) == [{"reply_to": "foreign"}]
        answer = await chat(incoming("我叫什么名字？", group="A"))
        assert (
            answer.extra_user_content_parts
            and "晨星" in answer.extra_user_content_parts[-1].text
        )
        await set_policy(default_scope="session")
        for other in (
            incoming("我叫什么名字？"),
            incoming("我叫什么名字？", group="B"),
            incoming("我叫什么名字？", group="A", bot="different"),
            incoming("我叫什么名字？", group="A", adapter="alternate"),
            incoming("我叫什么名字？", group="A", user="other"),
        ):
            assert not (await chat(other)).extra_user_content_parts
        await set_policy(default_scope="persona_user")
        for order, text in enumerate(
            ("我喜欢吃红豆", "我喜欢吃绿豆", "我喜欢吃黄豆", "我喜欢吃黑豆")
        ):
            item = incoming(
                text, group="A", key="" if order == 3 else f"delivery-{order}"
            )
            if order == 0:
                await dispatch(item)
                await chat(item)
            elif order == 1:
                await chat(item)
                await dispatch(item)
            else:
                await asyncio.gather(dispatch(item), chat(item))
            if order != 3:
                await dispatch(
                    incoming(text, group="A", key=item.message_obj.message_id)
                )
            await drain()
            assert (
                len(
                    await read(
                        "SELECT e.id FROM evidence e JOIN memory_evidence l ON l.evidence_id=e.id JOIN memories m ON m.id=l.memory_id WHERE e.text='' AND m.text=?",
                        "同名" + text.removeprefix("我"),
                    )
                )
                == 1
            )
            assert await read(
                "SELECT reinforcements FROM memories WHERE text=?",
                "同名" + text.removeprefix("我"),
            ) == [{"reinforcements": 0}]
        uncertain = incoming("我可能会喜欢帆船运动", group="A")
        await dispatch(uncertain)
        await drain()
        assert await read(
            "SELECT processed FROM evidence WHERE text='' AND message_id=?",
            uncertain.message_obj.message_id,
        ) == [{"processed": 1}]
        assert not await read(
            "SELECT id FROM memories WHERE text=?", uncertain.message_str
        )
        mixed = incoming("我喜欢玩桌游和DIY，你喜欢什么", group="A")
        await dispatch(mixed)
        await drain()
        assert await read(
            "SELECT text,pinned FROM memories WHERE text LIKE '%桌游%'"
        ) == [{"text": "同名喜欢玩桌游和DIY", "pinned": 0}]
        reminder = incoming("请记住我叫星露", group="A")
        await asyncio.gather(dispatch(reminder), chat(reminder))
        assert reminder.get_extra("yunjian.skip_fallback.v1") is True
        await dispatch(
            incoming(
                reminder.message_str, group="A", key=reminder.message_obj.message_id
            )
        )
        assert await read(
            "SELECT pinned,reinforcements FROM memories WHERE text='我叫星露'"
        ) == [{"pinned": 1, "reinforcements": 0}]
        await instance.intake.stop()
        await pipeline.execute(incoming("请记住我住在成都", group="A"))
        await pipeline.execute(incoming("我喜欢吃荔枝", group="A", user="other"))
        instance.intake.start()
        await asyncio.wait_for(instance.intake.pending.join(), 5)
        await drain()
        assert await read(
            "SELECT text,pinned FROM memories WHERE text IN ('我住在成都','同名喜欢吃荔枝') ORDER BY id"
        ) == [
            {"text": "我住在成都", "pinned": 1},
            {"text": "同名喜欢吃荔枝", "pinned": 0},
        ]
        print(
            "Host passive dispatch, peer routing, no wake, admission, cross-origin isolation and idempotence: OK"
        )
        cfg["wake_prefix"] = ["!"]
        assert settings["values"]["commands_enabled"]
        for text in ("!云笺 帮助", "!yj remember 不应写入", "!yunjian clear"):
            denied_event = incoming(text, group="A")
            await pipeline.execute(denied_event)
            assert denied_event.is_stopped() and not runtime_calls
            assert not await read(
                "SELECT id FROM evidence WHERE message_id=?",
                denied_event.message_obj.message_id,
            )
        # Direct invocation must still reject a member even if the host changes
        # the registered permission, including personal and destructive commands.
        for arg in (
            "帮助",
            "remember 不应写入",
            "我的记忆",
            "暂停",
            "清空",
            "确认 123456",
        ):
            blocked = [r async for r in instance.yunjian(incoming("yj " + arg), arg)]
            assert "仅限 AstrBot 管理员" in blocked[0].get_plain_text()
        scheduler = mem.scheduler
        await set_policy(commands_enabled=False)
        for role in ("admin", "member"):
            for text in ("!云笺", "!yj help", "!yunjian 记住 不应写入"):
                silent = incoming(text)
                silent.role = role
                await pipeline.execute(silent)
                assert not silent.sends and not runtime_calls
                assert not silent.get_extra("activated_handlers")
                assert not silent.get_result() or not silent.get_result().chain
                assert not [r async for r in instance.yunjian(silent, "帮助")]
        await asyncio.wait_for(instance.intake.pending.join(), 5)
        assert not await read(
            "SELECT id FROM evidence WHERE text LIKE '%不应写入%' OR text='云笺'"
        )
        await dispatch(incoming("同伴指令", group="A"), peer=True)
        await set_policy(commands_enabled=True)
        assert mem.scheduler is scheduler
        print("Administrator permission, silent aliases and live command switch: OK")
        help_event = incoming("!云笺 帮助", group="A")
        help_event.role = "admin"
        await pipeline.execute(help_event)
        guide = help_event.get_result().get_plain_text()
        assert "!云笺 回忆 乌龙茶" in guide and "管理员工具" in guide
        assert "。" not in guide
        admin = incoming("云笺 帮助")
        admin.role = "admin"
        admin_guide = [r async for r in instance.yunjian(admin, "帮助")]
        assert "!云笺 诊断" in admin_guide[0].get_plain_text()
        cfg["wake_prefix"] = ["!", "/"]
        explicit = incoming("!云笺 记住 我喜欢喝普洱茶", group="A")
        explicit.role = "admin"
        await pipeline.execute(explicit)
        assert explicit.is_wake and explicit.get_message_str().startswith("云笺")
        await asyncio.wait_for(instance.intake.pending.join(), 5)
        assert "已记住" in explicit.get_result().get_plain_text() and not runtime_calls
        assert await read(
            "SELECT role,text FROM evidence WHERE message_id=?",
            explicit.message_obj.message_id,
        ) == [{"role": "manual", "text": ""}]
        cfg["wake_prefix"] = ["/"]
        for note, extra, keep in (
            ("不要记录这张图片", [], False),
            ("", [Forward(id="forwarded")], False),
            ("", [Reply(id="external", sender_id="other")], False),
            ("", [], True),
        ):
            picture = incoming(note, group="A")
            picture.message_obj.message.extend([*extra, Image(file=None)])
            await dispatch(picture)
            assert not await read("SELECT id FROM evidence WHERE role='image'")
            await chat(picture, caption="河岸边的三棵柳树和一座石桥")
            rows = await read("SELECT text FROM evidence WHERE role='image'")
            assert rows == ([{"text": "河岸边的三棵柳树和一座石桥"}] if keep else [])
        print("Custom wake prefix, explicit command, existing captions and refusal: OK")
        caller = context.get_registered_star(peer_name).star_cls
        assert not instance.memory.config["trusted_plugins"]
        assert instance.capabilities(caller=caller)["contract_version"] == 1
        for policy in (
            {"plugin_api_enabled": False},
            {"plugin_api_enabled": True, "trusted_plugins": ["another_plugin"]},
        ):
            await set_policy(**policy)
            try:
                instance.capabilities(caller=caller)
            except PermissionError:
                pass
            else:
                raise AssertionError("Restricted plugin was accepted")
        await set_policy(
            trusted_plugins=[],
            auto_capture=False,
            tool_search=True,
            tool_calls=3,
            tool_update=True,
            max_tokens=2400,
            tool_tokens=1800,
            tool_ms=2000,
        )
        for body in (
            "我喜欢吃芒果",
            "我的生日是八月三日",
            "我是产品经理",
            "我喜欢看悬疑剧",
            "我住在杭州",
        ):
            command_event = incoming("云笺 记住 " + body)
            command_event.role = "admin"
            replies = [r async for r in instance.yunjian(command_event, "记住 " + body)]
            assert "已记住" in replies[0].get_plain_text()
        notes = incoming("给我看看证据和原话")
        await chat(notes)
        speaker = await instance.search_memory(notes, current_speaker=True)
        assert speaker and "荔枝" not in speaker
        refs = re.findall(r"\[(\d+)\]", speaker)
        assert 1 <= len(refs) <= 3, speaker
        assert not hasattr(instance, "read_memory_evidence")
        continuation = await instance.search_memory(
            notes, current_speaker=True, exclude_seen=True
        )
        assert continuation and all(f"[{r}]" not in continuation for r in refs)
        outside = await instance.search_memory(
            notes, current_speaker=True, end="2000-01-01"
        )
        assert outside == "暂无可靠记忆"
        assert not await instance.search_memory(notes, "芒果")
        assert sum(len(r.encode()) for r in (speaker, continuation, outside)) <= 1800
        private_event = incoming("你还记得我吗？")
        own = await chat(private_event)
        assert own.extra_user_content_parts
        first = await instance.search_memory(private_event, "芒果")
        assert first and "芒果" in first
        [ref] = re.findall(r"\[(\d+)\]", first)
        stranger = incoming("请给我看原话", user="other")
        await chat(stranger)
        personal = await instance.search_memory(stranger, "你还记得我吗？")
        assert "荔枝" in personal and "芒果" not in personal, personal
        assert (
            await instance.search_memory(private_event, "芒果", other_sessions=True)
            == "暂无可靠记忆"
        )
        await conversations.new_conversation(
            private.unified_msg_origin, private.get_platform_id()
        )
        another = incoming("请给我看看另一个窗口说过的原话")
        await chat(another)
        assert (
            await instance.search_memory(another, "芒果", other_sessions=True)
            == "暂无可靠记忆"
        )
        current = await instance.search_memory(another, "芒果")
        assert current and "芒果" in current and f"[{ref}]" in current
        assert "芒果" in await instance.search_memory(
            stranger, "芒果", other_sessions=True
        )

        async def lookup(event, *, query="", limit=5, **source):
            page = await instance.query_memories(
                event,
                caller=caller,
                source=source,
                filters={"query": query},
                limit=limit,
            )
            return page["items"]

        for invalid in (
            {},
            {"user_id": " "},
            {"group_id": "*"},
            {"user_id": "speaker", "limit": 21},
        ):
            try:
                await lookup(stranger, **invalid)
            except ValueError:
                pass
            else:
                raise AssertionError("Invalid plugin query accepted")
        source = private.unified_msg_origin
        assert await lookup(
            stranger, user_id="speaker", source_session_id=source, query="芒果"
        )
        [summary] = await lookup(
            another, user_id="speaker", source_session_id=source, query="芒果"
        )
        assert summary["user_id"] == "speaker" and "芒果" in summary["text"]
        assert "evidence" not in summary and "owner_id" not in summary
        assert not await lookup(stranger, user_id="speaker", group_id="A", query="芒果")
        assert await lookup(stranger, group_id="A", query="普洱茶")
        denied = incoming("只查这个来源的普洱茶", user="other")
        await chat(denied)
        assert "普洱茶" in await instance.search_memory(denied, "普洱茶", group_id="A")
        assert not await lookup(stranger, user_id="同名", query="芒果")
        await set_policy(default_scope="session")
        assert not await lookup(stranger, user_id="speaker", query="芒果")
        await set_policy(default_scope="persona_user")
        scoped = incoming("帮忙查普洱茶", user="other")
        await chat(scoped)
        scoped_result = await instance.search_memory(scoped, "普洱茶", group_id="A")
        assert (
            scoped_result and "普洱茶" in scoped_result and "所问群聊" in scoped_result
        )
        assert (
            await instance.search_memory(scoped, "普洱茶", group_id="B")
            == "暂无可靠记忆"
        )
        own_group = await instance.search_memory(
            scoped, group_id="A", current_speaker=True
        )
        assert own_group and "荔枝" in own_group and "普洱茶" not in own_group
        stranger = incoming("请查一下芒果", user="other")
        await chat(stranger)
        personal = await instance.search_memory(stranger, "你还记得我吗？")
        assert personal and "荔枝" in personal and "芒果" not in personal, personal
        cross = await instance.search_memory(stranger, "芒果", other_sessions=True)
        assert "芒果" in cross, cross
        assert (
            await instance.search_memory(
                stranger, "芒果", other_sessions=True, current_speaker=True
            )
            == "暂无可靠记忆"
        )
        await set_policy(default_scope="user")
        assert not await instance.search_memory(stranger, "杭州")
        blocked = incoming("请查一下芒果", user="other")
        assert not (await chat(blocked)).extra_user_content_parts
        assert (
            await instance.search_memory(blocked, "芒果", other_sessions=True)
            == "暂无可靠记忆"
        )
        assert not await lookup(blocked, user_id="speaker", query="芒果")
        await set_policy(deny_users=["speaker"])
        assert not await lookup(
            incoming("查询芒果", user="other"), user_id="speaker", query="芒果"
        )
        await set_policy(deny_users=[], default_scope="persona_user")
        from partners import check_partners

        await check_partners(
            instance, caller, incoming, dispatch, set_policy, peer_name, post
        )
        print(
            "Host UMO, retrieval scopes, exact plugin targets and speaker filters: OK"
        )
        # Simulate slow host authorization. Failures and no-result calls share the same budget.
        await set_policy(tool_ms=250)
        limited = incoming("请给我看看原话")
        await chat(limited)
        original_access = mem.access

        async def slow_access(who):
            await asyncio.sleep(0.155)
            return await original_access(who)

        mem.access = slow_access
        try:
            began = time.perf_counter()
            first = await instance.search_memory(limited, "杭州")
            assert first and "杭州" in first, (first, time.perf_counter() - began)
            assert not await instance.search_memory(limited, "芒果")
            assert not await instance.search_memory(limited, "生日")
            assert time.perf_counter() - began < 0.33
        finally:
            mem.access = original_access
        # Measure the real hook, with the only model slot occupied before it starts.
        entered, release = asyncio.Event(), asyncio.Event()

        class BlockedEncoder:
            def meta(self):
                return SimpleNamespace(id="busy", model="stub")

            async def get_embeddings(self, texts):
                if texts == ["occupy"]:
                    entered.set()
                    await release.wait()
                return [[1.0, 0.0] for _ in texts]

            async def get_embedding(self, text):
                raise AssertionError("Foreground query escaped the shared slot limit")

        encoders = context.provider_manager.embedding_provider_insts
        encoders.append(BlockedEncoder())
        try:
            await set_policy(
                mode="dense",
                embedding_provider="busy",
                model_concurrency=1,
                chat_recall_ms=400,
                model_timeout=90,
            )
            for _ in range(500):
                if (await mem.engine.index_status())["state"] == "ready":
                    break
                await asyncio.sleep(0.01)
            else:
                raise AssertionError(await mem.engine.index_status())
            async with asyncio.TaskGroup() as tasks:
                tasks.create_task(
                    mem.provider.embed(["occupy"], query=False, persona_id="stub")
                )
                try:
                    await asyncio.wait_for(entered.wait(), 2)
                    lookup = incoming("我住在哪里？")
                    address = lookup.unified_msg_origin
                    cid = await conversations.get_curr_conversation_id(address)
                    req = ProviderRequest(
                        prompt=lookup.message_str,
                        conversation=await conversations.get_conversation(address, cid),
                    )
                    started = time.perf_counter()
                    await asyncio.wait_for(instance.before_chat(lookup, req), 1)
                    elapsed = (time.perf_counter() - started) * 1000
                    assert elapsed <= 400, elapsed
                    assert len(req.extra_user_content_parts) == 1
                    assert "杭州" in req.extra_user_content_parts[0].text
                    assert "成都" not in req.extra_user_content_parts[0].text
                    states = {item["state"] for item in mem.activity.recent}
                    assert {
                        "online_wait",
                        "online_timeout",
                        "local_fallback",
                    } <= states, states
                finally:
                    release.set()
            await instance.before_chat(lookup, req)
            assert len(req.extra_user_content_parts) == 1 and not req.system_prompt
            assert not any(
                h.handler_module_path == type(instance).__module__
                for h in star_handlers_registry.get_handlers_by_event_type(
                    EventType.OnLLMResponseEvent
                )
            )
            await asyncio.wait_for(mem.provider._counts.join(), 5)
            assert not await read("SELECT 1 FROM usage WHERE task='chat'")
            assert await read("SELECT 1 FROM usage WHERE task='recall' AND injected>0")
            print(
                "Plugin-only accounting, temporary injection and no host response hook: OK"
            )
            print(
                f"Busy provider, full request hook ({elapsed:.1f} ms / 400 ms) and one local injection: OK"
            )
        finally:
            encoders.pop()
            await set_policy(auto_capture=True, chat_recall_ms=2000)
        print(
            "Speaker tools, continuation, event bounds, access controls and shared budgets: OK"
        )
        await set_policy(
            auto_capture=True,
            capture_whitelist_enabled=False,
            capture_replies=True,
            queue_limit=100,
            instant_llm=False,
            batch_messages=16,
            idle_seconds=600,
        )
        decorate = ResultDecorateStage()
        await decorate.initialize(ctx)
        stage = RespondStage()
        await stage.initialize(ctx)

        async def send_answer(
            turn,
            *,
            error=False,
            ordinary=False,
            text="明天我陪你练最后十六小节",
            receipt=None,
        ):
            result = MessageEventResult().message(text)
            if not ordinary:
                result.set_result_content_type(ResultContentType.LLM_RESULT)
            turn.set_result(result)
            turn.set_extra("fixture.failure", error)
            async for _ in decorate.process(turn):
                pass
            if receipt is not None:
                assert turn.get_extra("yunjian.delivery.v1") is True
                turn.set_extra("yunqi.delivery.v1", (id(turn.get_result()), receipt))
            await stage.process(turn)
            assert turn.get_extra("yunqi.delivery.v1") is None

        delivered = incoming("小蓝帮我调好了琴弦")
        await chat(delivered)
        await send_answer(delivered)
        assert delivered.sends == 1
        await send_answer(delivered)
        for special in ("failed", "prior_send", "ordinary", "draft", "sensitive"):
            attempt = incoming(
                "不要记录这条" if special == "sensitive" else "今晚练琴吗"
            )
            await chat(attempt)
            if special == "prior_send":
                await attempt.send(MessageEventResult().message("进度提示"))
            if special != "draft":
                await send_answer(
                    attempt,
                    error=special in ("failed", "prior_send"),
                    ordinary=special == "ordinary",
                )
        sent_rows = await read(
            "SELECT sender,reply_to,user_id FROM evidence WHERE role='assistant'"
        )
        assert sent_rows == [
            {
                "sender": "robot",
                "reply_to": delivered.message_obj.message_id,
                "user_id": "speaker",
            }
        ], sent_rows
        denied = [r async for r in instance.yunjian(private, "总结 进度")]
        assert "仅限" in denied[0].get_plain_text()
        started = [r async for r in instance.yunjian(admin, "总结")]
        assert "已安排整理" in started[0].get_plain_text()
        for _ in range(300):
            if not await read("SELECT id FROM evidence WHERE processed=0"):
                break
            await asyncio.sleep(0.025)
        status = [r async for r in instance.yunjian(admin, "总结 进度")]
        assert "新增 2" in status[0].get_plain_text(), status[0].get_plain_text()
        assert (
            await read("SELECT subject FROM memories WHERE source='assistant'")
        ) == [{"subject": "assistant"}]
        assert (
            await read(
                "SELECT subject FROM memories WHERE text='同名提到小蓝帮我调好琴弦'"
            )
        ) == [{"subject": "reported"}]
        repeat = [r async for r in instance.yunjian(admin, "总结")]
        assert "没有待整理" in repeat[0].get_plain_text()
        await set_policy(capture_replies=False)
        disabled = incoming("后天也一起练吗")
        await chat(disabled)
        await send_answer(disabled)
        assert len(await read("SELECT id FROM evidence WHERE role='assistant'")) == 1
        await set_policy(capture_replies=True)
        # A plugin-owned generation cannot consume the user's request on the
        # same event. Tool narration and localized errors can both look like
        # LLM_RESULT to RespondStage, even without a delivery partner.
        plugin_event = incoming("你打算陪我练什么曲子")
        uid = plugin_event.unified_msg_origin
        subrequest = ProviderRequest(
            prompt="其他插件的生成任务",
            conversation=await conversations.get_conversation(
                uid, await conversations.get_curr_conversation_id(uid)
            ),
        )
        subrequest._plugin_id = peer_name
        await instance.before_chat(plugin_event, subrequest)
        assert not subrequest.extra_user_content_parts
        assert not plugin_event.get_extra("yunjian.turn.v1")
        final = "好呀，明天我陪你练春曲。"
        split = "好呀，\n\n明天我陪你练春曲。"
        for mode in ("narration", "failed", "buffer", "partial", "complete"):
            attempt = plugin_event if mode == "buffer" else incoming("下次练什么曲子")
            await chat(attempt)
            attempt.set_extra("_agent_chat_model", "fixture")
            if mode != "narration":
                await instance.finish_chat(
                    attempt,
                    SimpleNamespace(
                        run_end_reason="error" if mode == "failed" else "completed"
                    ),
                    SimpleNamespace(role="assistant", completion_text=final),
                )
            if mode in {"complete", "partial"}:
                await send_answer(
                    attempt, text="好呀，", receipt=split if mode == "complete" else ""
                )
            else:
                await send_answer(
                    attempt,
                    text="我先查一下练习安排。" + final if mode == "buffer" else final,
                )
            answers = await read(
                "SELECT text FROM pending_window WHERE role='assistant' AND reply_to=?",
                attempt.message_obj.message_id,
            )
            expected = {"buffer": final, "complete": split}.get(mode)
            assert answers == ([{"text": expected}] if expected else []), mode
        print("Plugin requests, preambles, errors, buffered and segmented answers: OK")
        # Exercise the real adapter's Plain conversion without opening a socket.
        sent_at = int(time.time()) - 180
        cq = AiocqhttpAdapter.__new__(AiocqhttpAdapter)
        outer = Event(
            dict(
                post_type="message",
                message_type="group",
                sub_type="normal",
                message_id=-48,
                time=sent_at,
                user_id=12345,
                self_id=45678,
                group_id=65432,
                sender={"user_id": 12345},
                message=[{"type": "text", "data": {"text": "明天下午三点交稿"}}],
            )
        )
        for expected in (True, False):
            obj = await cq.convert_message(outer)
            assert obj
            if not expected:
                obj.message_id = "different"
            evt = ObservedEvent(
                obj.message_str,
                obj,
                PlatformMetadata("aiocqhttp", "test", "demo"),
                obj.session_id,
            )
            if expected:
                await conversations.new_conversation(
                    evt.unified_msg_origin, evt.get_platform_id()
                )
            await dispatch(evt)
            source = await read(
                "SELECT at,timezone,clock_known FROM evidence WHERE message_id=?",
                obj.message_id,
            )
            assert len(source) == 1 and source[0]["at"] == (
                sent_at if expected else obj.timestamp
            ), source
            assert bool(source[0]["clock_known"]) is expected
            assert source[0]["timezone"] == context.get_config(
                evt.unified_msg_origin
            ).get("timezone", "")
        print("OneBot clock binding with mismatched-envelope fallback: OK")
        # Real OneBot notices have a new synthetic envelope ID and no text.
        # Group moderators are not the original authors. A friend withdrawal
        # can arrive before either plugin hook admits the delayed message.
        notice = {
            "post_type": "notice",
            "notice_type": "group_recall",
            "message_id": -48,
            "time": int(time.time()),
            "operator_id": 11111,
            "user_id": 12345,
            "self_id": 45678,
            "group_id": 65432,
        }

        async def convert(data):
            obj = await cq.convert_message(Event(data))
            assert obj
            return ObservedEvent(
                obj.message_str,
                obj,
                PlatformMetadata("aiocqhttp", "test", "demo"),
                obj.session_id,
            )

        mismatched = await convert(dict(notice))
        mismatched.message_obj.sender.user_id = "12346"
        await dispatch(mismatched)
        wrong_group = await convert(dict(notice))
        wrong_group.session_id = "65433"
        await dispatch(wrong_group)
        await mem.ledger.flush()
        assert await read("SELECT id FROM evidence WHERE message_id='-48'")
        recall = await convert(dict(notice))
        assert recall.message_obj.message_id != "-48"
        recall.session_id = "12345_65432"
        await dispatch(recall)
        await mem.ledger.flush()
        assert not await read("SELECT id FROM evidence WHERE message_id='-48'")
        assert await read("SELECT id FROM evidence WHERE message_id='different'")
        direct = dict(outer, message_type="private", sub_type="friend", message_id=49)
        direct.pop("group_id")
        original = await convert(direct)
        await conversations.new_conversation(
            original.unified_msg_origin, original.get_platform_id()
        )
        friend_notice = dict(notice, notice_type="friend_recall", message_id=49)
        friend_notice.pop("group_id")
        friend_notice.pop("operator_id")
        await dispatch(await convert(friend_notice))
        await dispatch(original)
        await chat(original)
        await mem.ledger.flush()
        assert not await read("SELECT id FROM evidence WHERE message_id='49'")
        assert original.get_extra("yunjian.skip_fallback.v1") is True
        assert original.get_extra("yunjian.turn.v1") is None
        assert len(await read("SELECT key FROM erasures WHERE kind='onebot'")) == 2
        print("OneBot group, mismatched and out-of-order friend withdrawals: OK")
        from partners import check_onebot_followup

        await check_onebot_followup(instance, caller, incoming, dispatch)
        question = incoming("能帮我看看相册打不开的原因吗", group="A", user="visitor")
        reply = incoming("看了日志，建议先检查网关", group="A", user="helper")
        reply.message_obj.message.insert(
            0,
            Reply(
                id=question.message_obj.message_id,
                sender_id="visitor",
                chain=[Plain("quoted")],
            ),
        )
        await dispatch(question)
        await dispatch(reply)
        grouped = await read(
            "SELECT bucket,thread,reply_to,text FROM pending_window "
            "WHERE message_id IN (?,?) ORDER BY id",
            question.message_obj.message_id,
            reply.message_obj.message_id,
        )
        assert len(grouped) == 2 and grouped[0]["bucket"] == grouped[1]["bucket"]
        assert grouped[0]["thread"] != grouped[1]["thread"]
        assert grouped[1]["reply_to"] == question.message_obj.message_id
        assert grouped[1]["text"] == reply.message_str
        print("Passive group window, separate actors and reply attribution: OK")
        from role_life import check_role_life

        await check_role_life(instance, caller, peer_name, incoming, set_policy, post)
        prior_policy = settings["values"]
        await set_policy(
            default_scope="persona_user",
            auto_capture=False,
            deny_users=[],
            deny_groups=[],
            allow_users=[],
            allow_groups=[],
            max_tokens=1000,
        )
        room = {"group": "76543", "bot": "33333", "platform": "aiocqhttp"}
        target = incoming("云笺 记住 喜欢合作闯关", user="11111", **room)
        target.role = "admin"
        await conversations.new_conversation(
            target.unified_msg_origin, target.get_platform_id()
        )
        [saved] = [r async for r in instance.yunjian(target, "记住 喜欢合作闯关")]
        assert "已记住" in saved.get_plain_text()
        impression = incoming("画一个群友的形象", user="22222", **room)
        impression.message_obj.message = [
            At(qq="33333"),
            Plain(impression.message_str),
            At(qq="11111"),
        ]
        for evt in (impression, incoming("可以查一下记忆", user="22222", **room)):
            request = await chat(evt)
            assert evt.get_extra("yunjian.skip_fallback.v1") is True
            assert any(
                "喜欢合作闯关" in part.text for part in request.extra_user_content_parts
            )
        assert "喜欢合作闯关" in (
            await instance.search_memory(impression, "合作闯关") or ""
        )
        assert not await instance.search_memory(
            impression, "合作闯关", current_speaker=True
        )
        followup = incoming("你对他的印象呢？", user="22222", **room)
        assert any(
            "喜欢合作闯关" in p.text
            for p in (await chat(followup)).extra_user_content_parts
        )
        unrelated = incoming("那他的生日是几号？", user="22222", **room)
        assert not (await chat(unrelated)).extra_user_content_parts
        assert unrelated.get_extra("yunjian.skip_fallback.v1") is True
        redirected = incoming("查一下他的记忆", user="22222", **room)
        redirected.message_obj.message.insert(
            0, Reply(id="66", sender_id="44444", chain=[Plain("大家好")])
        )
        assert not (await chat(redirected)).extra_user_content_parts
        assert "喜欢合作闯关" not in (
            await instance.search_memory(redirected, "合作闯关") or ""
        )
        self_question = incoming("你还记得我吗", user="22222", **room)
        self_question.message_obj.message.insert(0, At(qq="11111"))
        assert not (await chat(self_question)).extra_user_content_parts
        for body in ("别查记忆了", "请 不要再 访问云笺", "群主是谁"):
            repeat = incoming("你对这位的印象如何", user="22222", **room)
            repeat.message_obj.message.append(At(qq="11111"))
            assert (await chat(repeat)).extra_user_content_parts
            decline = incoming(body, user="22222", **room)
            assert not (await chat(decline)).extra_user_content_parts
            assert decline.get_extra("yunjian.skip_fallback.v1") is True
            assert not await instance.search_memory(decline, "合作闯关")
        unresolved = incoming("你对他还有印象吗？", user="22222", **room)
        assert not (await chat(unresolved)).extra_user_content_parts
        assert not await instance.search_memory(unresolved, "合作闯关")
        for body in ("我最近改喝无糖乌龙茶了", "最近改喝无糖乌龙茶，下午尽量不喝咖啡"):
            change = incoming(body, user="22222", **room)
            assert not (await chat(change)).extra_user_content_parts
            assert change.get_extra("yunjian.skip_fallback.v1") is True
        named = incoming("你还记得小林喜欢喝什么吗？", user="22222", **room)
        assert not (await chat(named)).extra_user_content_parts
        assert named.get_extra("yunjian.skip_fallback.v1") is True
        ambiguous = incoming("分别说说他们的印象", user="22222", **room)
        ambiguous.message_obj.message.extend([At(qq="11111"), At(qq="44444")])
        assert not (await chat(ambiguous)).extra_user_content_parts
        assert not await instance.search_memory(ambiguous, "合作闯关")
        correction = incoming("一点都不对啊", user="22222", **room)
        correction.message_obj.message.insert(
            0, Reply(id="70", sender_id="33333", chain=[Plain("我刚才说的猜测")])
        )
        assert not (await chat(correction)).extra_user_content_parts
        assert correction.get_extra("yunjian.skip_fallback.v1") is True
        decline = incoming("请不要查我的记忆")
        assert not (await chat(decline)).extra_user_content_parts
        assert not await instance.search_memory(decline, "芒果")
        for actor, drink in (("11111", "红茶"), ("22222", "乌龙茶")):
            preference = incoming(f"云笺 记住 我喜欢喝{drink}", user=actor, **room)
            preference.role = "admin"
            [saved] = [
                r async for r in instance.yunjian(preference, f"记住 我喜欢喝{drink}")
            ]
            assert "已记住" in saved.get_plain_text()
        for question in ("最喜欢喝哪种茶？", "你记得他喜欢喝什么饮料吗？"):
            ask = incoming(question, user="22222", **room)
            ask.message_obj.message.insert(0, At(qq="11111"))
            addressed = await chat(ask)
            assert ask.get_extra("yunjian.skip_fallback.v1") is True
            body = "".join(p.text for p in addressed.extra_user_content_parts)
            assert "红茶" in body and "乌龙茶" not in body and "合作闯关" not in body
        await set_policy(**prior_policy)
        print("OneBot exact mention, impression follow-up and correction context: OK")
        print(
            "RespondStage delivery, failure, deduplication, attribution and summary command: OK"
        )
    finally:
        peer = context.get_registered_star(peer_name)
        await manager._terminate_plugin(peer)
        await manager._unbind_plugin(peer_name, peer.module_path)
