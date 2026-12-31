"""Run against an isolated AstrBot installation with no live platform or provider."""

import argparse
import asyncio
import json
import math
import os
import platform
import shutil
import sys
import tempfile
import time
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from zoneinfo import ZoneInfo

NAME = "astrbot_plugin_yunjian_memory"
ROOT = Path(__file__).resolve().parents[2]


class WindowProvider:
    """Return predefined annotations for synthetic host messages only."""

    def meta(self):
        return SimpleNamespace(id="window-fixture", model="test")

    async def text_chat(self, **kwargs):
        assert not kwargs["contexts"]
        labels = {
            "昨晚又做了个噩梦": {
                "kind": "emotion",
                "time": "昨晚",
                "note": "昨晚又做噩梦",
            },
            "明天我陪你练最后十六小节": {
                "kind": "episode",
                "note": "明天陪练最后十六小节",
            },
            "小蓝帮我调好了琴弦": {
                "kind": "episode",
                "about": "third_party",
                "note": "小蓝帮我调好琴弦",
            },
            "我叫晨星": {
                "kind": "profile",
                "attribute": "profile.name",
                "value": "晨星",
                "note": "名字是晨星",
            },
            "我喜欢玩桌游和DIY，你喜欢什么": {
                "quote": "我喜欢玩桌游和DIY",
                "note": "喜欢玩桌游和DIY",
                "kind": "preference",
                "attribute": "preference.like",
                "value": "桌游和DIY",
            },
            **{
                f"我喜欢吃{food}": {
                    "kind": "preference",
                    "attribute": "preference.food",
                    "value": food,
                    "note": f"喜欢吃{food}",
                }
                for food in ("红豆", "绿豆", "黄豆", "黑豆", "荔枝", "葡萄", "芒果")
            },
        }
        rows = json.loads(kwargs["prompt"].splitlines()[-1])
        for row in rows:
            if row["text"] == "我叫晨星":
                assert row["sender_id"] == "speaker" and row["group_id"] == "A"
                assert datetime.fromisoformat(row["date"]).utcoffset() is not None
                assert "同名" not in kwargs["prompt"]
                labels[row["text"]]["note"] = "@{" + row["sender_id"] + "}的名字是晨星"
            elif row["text"] == "昨晚又做了个噩梦":
                assert row["sender_id"] == "reader" and row["group_id"] == ""
        facts = [
            {
                "evidence": row["n"],
                "quote": row["text"],
                "importance": 0.7,
                "confidence": 0.95,
                **labels[row["text"]],
            }
            for row in rows
            if row["text"] in labels
        ]
        return SimpleNamespace(
            role="assistant",
            completion_text=json.dumps(
                {"facts": facts, "summary": []}, ensure_ascii=False
            ),
        )


async def check(
    work: Path, *, browser: bool, archive: Path | None, measure: Path | None
) -> None:
    """Exercise the real manager, handlers, dashboard adapter, reload and teardown."""
    os.environ["ASTRBOT_ROOT"] = str(work)
    os.environ["ASTRBOT_RELOAD"] = "0"
    sys.path.insert(0, str(work))
    if os.environ.get("YUNJIAN_HOST"):
        sys.path.insert(1, os.environ["YUNJIAN_HOST"])
    elif (ROOT.parents[2] / "astrbot" / "__init__.py").exists():
        sys.path.insert(1, str(ROOT.parents[2]))
    plugin = work / "data" / "plugins" / NAME
    plugin.mkdir(parents=True)
    (work / "data" / "config").mkdir()
    config_file = work / "data" / "config" / f"{NAME}_config.json"
    valid_session = "adapter:FriendMessage:reader"
    config_file.write_text(
        json.dumps(
            {
                "capture": {
                    "capture_whitelist_enabled": False,
                    "capture_sessions": ["unresolved-session", valid_session],
                },
                "limits": {"extract_timeout": "180"},
            }
        ),
        encoding="utf-8",
    )
    if archive is not None:
        import zipfile

        with zipfile.ZipFile(archive) as z:
            for file in z.infolist():
                basename = Path(file.filename)
                assert not basename.is_absolute() and ".." not in basename.parts
                assert basename.parts[0] == NAME
            z.extractall(plugin.parent)
    else:
        for filename in (
            "main.py",
            "metadata.yaml",
            "requirements.txt",
            "_conf_schema.json",
            "logo.png",
        ):
            shutil.copy2(ROOT / filename, plugin)
        for directory in ("yun", "views"):
            if (ROOT / directory).exists():
                shutil.copytree(
                    ROOT / directory,
                    plugin / directory,
                    ignore=shutil.ignore_patterns("__pycache__"),
                )

    import astrbot
    from astrbot.api.event import AstrMessageEvent
    from astrbot.api.message_components import Plain
    from astrbot.api.provider import ProviderRequest
    from astrbot.api.star import Context
    from astrbot.core import astrbot_config, db_helper, sp
    from astrbot.core.agent.tool import ToolSet
    from astrbot.core.astrbot_config_mgr import AstrBotConfigManager
    from astrbot.core.conversation_mgr import ConversationManager
    from astrbot.core.log import LogBroker, LogManager
    from astrbot.core.persona_mgr import PersonaManager
    from astrbot.core.platform.astrbot_message import AstrBotMessage, MessageMember
    from astrbot.core.platform.message_type import MessageType
    from astrbot.core.platform.platform_metadata import PlatformMetadata
    from astrbot.core.provider.register import llm_tools
    from astrbot.core.star.star_manager import PluginManager
    from astrbot.core.umop_config_router import UmopConfigRouter
    from astrbot.dashboard.api.plugins import _call_plugin_extension
    from native_providers import probe
    from starlette.requests import Request

    print("AstrBot", astrbot.__version__, "Python", sys.version.split()[0])
    await db_helper.initialize()
    await sp.initialize()
    router = UmopConfigRouter(sp)
    await router.initialize()
    configs = AstrBotConfigManager(astrbot_config, router, sp)
    await configs.initialize()
    personas = PersonaManager(db_helper, configs)
    await personas.initialize()
    conversations = ConversationManager(db_helper, configs)

    async def no_provider(**kwargs):
        return None

    providers = SimpleNamespace(
        get_using_provider_async=no_provider,
        llm_tools=llm_tools,
        provider_insts=[],
        embedding_provider_insts=[],
        rerank_provider_insts=[],
    )
    context = Context(
        asyncio.Queue(),
        astrbot_config,
        db_helper,
        providers,
        None,
        conversations,
        None,
        personas,
        configs,
        None,
        None,
    )
    manager = PluginManager(context, astrbot_config)
    app = SimpleNamespace(
        state=SimpleNamespace(core_lifecycle=SimpleNamespace(star_context=context))
    )
    account = astrbot_config["dashboard"]["username"]

    def event(text, user="reader"):
        msg = AstrBotMessage()
        msg.type = MessageType.FRIEND_MESSAGE
        msg.self_id = "dev-bot"
        msg.session_id = user
        msg.message_id = uuid.uuid4().hex
        msg.sender = MessageMember(user, "同名测试")
        msg.message = [Plain(text)]
        msg.message_str = text
        msg.raw_message = {}
        ev = AstrMessageEvent(
            text, msg, PlatformMetadata("test", "test", "adapter"), user
        )
        ev.is_at_or_wake_command = True
        return ev

    async def post(endpoint, payload=None, username=account, expected=200):
        raw = json.dumps(payload or {}, ensure_ascii=False).encode()

        async def receive():
            return {"type": "http.request", "body": raw, "more_body": False}

        path = NAME + "/" + endpoint
        req = Request(
            {
                "type": "http",
                "method": "POST",
                "app": app,
                "scheme": "http",
                "server": ("test", 80),
                "path": "/api/v1/plugins/extensions/" + path,
                "query_string": b"",
                "headers": [(b"content-type", b"application/json")],
            },
            receive=receive,
        )
        response = await _call_plugin_extension(path, req, username)
        assert response.status_code == expected, (
            endpoint,
            response.status_code,
            response.body[:200],
        )
        return json.loads(response.body)

    try:
        success, error = await manager.load(specified_dir_name=NAME)
        assert success, error
        meta = context.get_registered_star(NAME)
        assert meta and meta.activated and meta.star_cls.memory.ready
        assert Path(sys.modules[meta.module_path].__file__).parent == plugin
        instance = meta.star_cls
        assert instance.memory.db.path.parent == work / "data" / "plugin_data" / NAME
        assert instance.memory.config["capture_sessions"] == [valid_session]
        assert instance.memory.config["capture_whitelist_enabled"] is False
        repaired = json.loads(config_file.read_text(encoding="utf-8-sig"))
        assert repaired["capture"]["capture_sessions"] == [valid_session]
        assert repaired["limits"]["extract_timeout"] == 180
        print("Malformed persisted settings repaired during host loading: OK")
        assert len(context.registered_web_apis) == 1
        assert (
            len([t for t in llm_tools.func_list if t.name.startswith("yunjian_")]) == 3
        )
        await post("overview", {"username": account}, username="viewer", expected=403)
        await post("overview", username=None, expected=403)
        await post("overview", {"username": account}, expected=422)
        empty = await post("overview")
        assert empty["total"] == 0 and set(empty["providers"]) == {
            "extract_provider",
            "embedding_provider",
            "rerank_provider",
            "deep_provider",
        }
        assert not any(empty["providers"].values())

        broker = LogBroker()
        LogManager.set_queue_handler(instance.logger, broker)
        LogManager.set_plugin_log_level(NAME, "INFO")
        prompt_event = event("云笺 记住 我喜欢喝奶茶")
        prompt_event.role = "admin"
        origin = prompt_event.unified_msg_origin
        await conversations.new_conversation(origin, "adapter")
        response = [
            r async for r in instance.yunjian(prompt_event, "记住 我喜欢喝奶茶")
        ]
        assert "已记住" in response[0].get_plain_text()
        new = await conversations.new_conversation(origin, "adapter")
        conversation = await conversations.get_conversation(origin, new)
        ev = event("我喜欢喝什么？")
        req = ProviderRequest(
            prompt=ev.message_str,
            conversation=conversation,
            system_prompt="Keep this prefix.",
        )

        async def replaced_provider(_):
            pending = asyncio.get_running_loop().create_future()
            pending.cancel()
            return await pending

        # A model switch can cancel just the registry lookup. Plain local
        # recall must remain available and the host chat must survive.
        with patch.object(context, "get_current_chat_provider_id", replaced_provider):
            await instance.before_chat(ev, req)
        assert req.system_prompt == "Keep this prefix." and req.contexts == []
        assert len(req.extra_user_content_parts) == 1
        part = req.extra_user_content_parts[0]
        assert "奶茶" in part.text and part._no_save
        active = [e for e in broker.log_cache if e["plugin_name"] == NAME]
        assert any(e["body"].startswith("YunJian write source=manual") for e in active)
        assert any(
            e["body"].startswith(
                "YunJian recall source=chat hits=1 injected_est_tokens="
            )
            for e in active
        )
        assert {e["level"] for e in active} == {"INFO"}
        await instance.before_chat(ev, req)
        assert len(req.extra_user_content_parts) == 1
        wrong = event("我喜欢喝什么？", user="another")
        req2 = ProviderRequest(prompt=wrong.message_str, conversation=conversation)
        await instance.before_chat(wrong, req2)
        assert not req2.extra_user_content_parts
        foreign = await conversations.new_conversation(
            wrong.unified_msg_origin, "adapter"
        )
        other_conv = await conversations.get_conversation(
            wrong.unified_msg_origin, foreign
        )
        mismatch = event("我喜欢喝什么？")
        untrusted = ProviderRequest(
            prompt=mismatch.message_str, conversation=other_conv
        )
        await instance.before_chat(mismatch, untrusted)
        assert not untrusted.extra_user_content_parts
        print(
            "Access, native command, cross-conversation temporary context and zero cross-user disclosure: OK"
        )

        if measure:
            report = {
                "astrbot": astrbot.__version__,
                "python": platform.python_version(),
                "os": platform.system() + " " + platform.machine(),
                "network": False,
                "records": 1,
                "samples_per_case": 100,
                "warmup": 5,
                "scenarios": {},
            }
            for case, text in [
                ("chat", "晚安"),
                ("unrelated", "跟我讲个笑话吧"),
                ("recall", "我喜欢喝什么？"),
            ]:
                costs, tokens, tool_bytes = [], [], []
                for trial in range(105):
                    request_event = event(text)
                    tools = ToolSet(
                        tools=[
                            t
                            for t in llm_tools.func_list
                            if t.name.startswith("yunjian_")
                        ]
                    )
                    turn_request = ProviderRequest(
                        prompt=text, conversation=conversation, func_tool=tools
                    )
                    started = time.perf_counter()
                    await instance.before_chat(request_event, turn_request)
                    duration = (time.perf_counter() - started) * 1000
                    if trial < 5:
                        continue
                    costs.append(duration)
                    tokens.append(
                        sum(
                            len(p.text.encode("utf8"))
                            for p in turn_request.extra_user_content_parts
                        )
                    )
                    assert (
                        len(tools.tools) == 1
                        and tools.tools[0].name == "yunjian_search_memory"
                    )
                    tool_bytes.append(
                        len(
                            json.dumps(
                                tools.openai_schema(),
                                ensure_ascii=False,
                                separators=(",", ":"),
                            ).encode("utf8")
                        )
                    )
                assert bool(max(tokens)) == (case == "recall")
                report["scenarios"][case] = {
                    "text": text,
                    "calls": 0,
                    "p50_ms": round(sorted(costs)[49], 3),
                    "p95_ms": round(sorted(costs)[94], 3),
                    "p99_ms": round(sorted(costs)[98], 3),
                    "mean_injection_bytes": math.fsum(tokens) / len(tokens),
                    "search_tool_schema_bytes": max(tool_bytes),
                }
            assert not await instance.memory.db.read(
                lambda c: c.execute("SELECT SUM(calls) FROM quotas").fetchone()[0]
            )
            # Ordinary questions enter the persistent window. The first
            # request was replayed once, while the warmup and timed events
            # each have their own stable ID. None may trigger a foreground model.
            pending = await instance.memory.db.read(
                lambda c: tuple(
                    c.execute(
                        "SELECT count(*), count(DISTINCT message_id) FROM evidence WHERE processed=0"
                    ).fetchone()
                )
            )
            expected = 1 + len(report["scenarios"]) * (
                report["samples_per_case"] + report["warmup"]
            )
            assert pending == (expected, expected), pending
            report["pending_sources"] = pending[0]
            await asyncio.to_thread(
                measure.write_text,
                json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                encoding="utf8",
                newline="\n",
            )
        LogManager.set_plugin_log_level(NAME, "DEBUG")
        await probe(instance.memory)
        calls = [
            e["body"]
            for e in broker.log_cache
            if e["plugin_name"] == NAME
            and e["level"] == "DEBUG"
            and e["body"].startswith("YunJian model ")
        ]
        assert sum("model started" in line for line in calls) == 8
        assert sum("outcome=ok" in line for line in calls) == 6
        assert sum("outcome=truncated" in line for line in calls) == 1
        assert sum("outcome=context_limit" in line for line in calls) == 1
        assert "task=extract reason=quota" in calls[-1]
        LogManager.set_plugin_log_level(NAME, None)
        print(
            "Dashboard broker: INFO recalls and writes, DEBUG provider calls and quota skips: OK"
        )
        initial = await post("overview")
        identity = initial["identities"][0]
        first_detail = await post("detail", {"id": initial["recent"][0]["id"]})
        assert (
            "evidence" not in first_detail and "奶茶" in first_detail["memory"]["text"]
        )
        form = {
            "identity": identity,
            "text": "我在做一个叫青禾的课程表项目",
            "kind": "fact",
            "entities": [{"name": "青禾", "kind": "project", "relation": "负责"}],
        }
        row = (await post("save", form))["memory"]
        assert (await post("memories", {"q": "青禾"}))["total"] == 1
        item = {
            **form,
            "text": "我完成了青禾课程表项目的导出模块",
            "id": row["id"],
            "revision": row["revision"],
        }
        revised = (await post("save", item))["memory"]
        await post("save", item, expected=400)
        assert (await post("detail", {"id": revised["id"]}))["versions"][0][
            "id"
        ] == row["id"]
        await post("batch", {"ids": [revised["id"]], "action": "delete"}, expected=400)
        for action in ("archive", "restore"):
            await post(
                "batch", {"ids": [revised["id"]], "action": action}, expected=422
            )
        for action in ("pin", "unpin"):
            await post("batch", {"ids": [revised["id"]], "action": action})
        assert (await post("people"))["total"] == 1
        await post(
            "profile",
            {
                "identity": identity,
                "name": "雨帆",
                "aliases": ["小帆"],
                "confirm": True,
            },
        )
        assert (await post("person", {"identity": identity}))["person"][
            "name"
        ] == "雨帆"
        graph = await post("graph")
        assert graph["nodes"] and graph["edges"]
        room_records = []
        for gid in ("hiking", "art"):
            example = {
                **identity,
                "group_id": gid,
                "conversation_id": gid,
                "source_session_id": f"{identity['adapter_id']}:GroupMessage:{gid}",
            }
            added = await post(
                "save",
                {
                    "identity": example,
                    "text": f"雨帆参加了 {gid} 的展览",
                    "kind": "episode",
                },
            )
            room_records.append(added["memory"]["id"])
        await post("graph", {"kind": "group"}, username="viewer", expected=403)
        local = await post("graph", {"group_id": "art"})
        room = next(n for n in local["nodes"] if n["kind"] == "group")
        assert not any(e.get("kind") == "shared" for e in local["edges"])
        opened = await post("graph", {"focus": room["id"]})
        assert any(
            e.get("kind") == "shared" and set(e["memory_ids"]) == set(room_records)
            for e in opened["edges"]
        )
        scope = {"focus": room["id"], "snapshot": ""}
        packed = await post("graph", scope)
        assert "edges" not in packed
        nodes = packed["nodes"]
        link = next(row for row in packed["links"] if row[3] == "shared")
        assert {nodes[i]["kind"] for i in link[:2]} == {"group"}
        assert set(link[5]) == set(room_records)
        assert [nodes[i]["kind"] for i in link[6]] == ["person"]
        scope["snapshot"] = packed["snapshot"]
        assert await post("graph", scope) == {
            "snapshot": packed["snapshot"],
            "unchanged": True,
        }
        await post("graph", scope, username="viewer", expected=403)
        home = await post("overview", {"snapshot": ""})
        refreshed = await post("overview", {"snapshot": home["snapshot"]})
        assert (
            refreshed["unchanged"] and "recent" not in refreshed and "jobs" in refreshed
        )
        await post("batch", {"ids": room_records, "action": "delete", "confirm": True})
        assert not (await post("graph", {"focus": room["id"]}))["nodes"]
        after = await post("graph", scope)
        assert after["snapshot"] != packed["snapshot"] and after["nodes"] == []
        print(
            "Graph room selection, shared account, authorization and cache invalidation: OK"
        )
        assert (await post("lifecycle", {"days": 90}))["curves"]
        assert (await post("diagnostics"))["schema_version"] >= 1
        before = await post("usage")
        assert (await post("lab", {"identity": identity, "text": "我喜欢喝什么？"}))[
            "selected"
        ]
        assert await post("usage") == before
        await post(
            "lab",
            {"identity": identity, "text": "我喜欢喝什么？", "mode": "deep"},
            expected=400,
        )
        settings = await post("settings")
        assert settings["values"]["activity_log"] == "标准"
        assert settings["values"]["use_llm"] and not settings["values"]["instant_llm"]
        sample = {
            "field": "prompt_extract",
            "values": {
                "prompt_extract": "仅选明确自述 {literal}",
                "prompt_summary": "只选完成的经历",
            },
        }
        await post("preview_prompt", sample, username="viewer", expected=403)
        demo = await post("preview_prompt", sample)
        assert (
            "仅选明确自述 {literal}" in demo["text"]
            and "只选完成的经历" in demo["text"]
        )
        assert "奶茶" not in demo["text"] and "陶艺课" in demo["text"]
        from astrbot.core.agent.context.token_counter import EstimateTokenCounter
        from astrbot.core.agent.message import Message

        estimate = EstimateTokenCounter().count_tokens(
            [Message(role="user", content=demo["text"])]
        )
        assert demo["estimated_tokens"] == estimate and demo["counter"] == "AstrBot"
        before_tokens = (await post("diagnostics"))["counter"]["hits"]
        assert (await post("preview_prompt", sample))["estimated_tokens"] == estimate
        assert (await post("diagnostics"))["counter"]["hits"] >= before_tokens + 1
        await post(
            "preview_prompt",
            {**sample, "values": {"prompt_extract": "字" * 2401}},
            expected=400,
        )
        await post(
            "preview_prompt", {**sample, "values": {"deny_users": []}}, expected=400
        )
        assert (await post("settings"))["version"] == settings["version"]
        scheduler = instance.memory.scheduler
        for level in ("关闭", "详细"):
            settings = await post(
                "configure",
                {
                    "values": {**settings["values"], "activity_log": level},
                    "version": settings["version"],
                    "confirm": True,
                },
            )
            assert instance.memory.scheduler is scheduler
            assert settings["values"]["activity_log"] == level
        print("Logging updates preserve running workers: OK")
        settings = await post(
            "configure",
            {
                "values": {
                    **settings["values"],
                    "prompt_search": "先找当前发言者的相关线索",
                    "prompt_inject": "只引用可靠片段 <线索>",
                },
                "version": settings["version"],
                "confirm": True,
            },
        )
        registered = next(
            t for t in llm_tools.func_list if t.name == "yunjian_search_memory"
        )
        previous = registered.description
        lookup = event("我喜欢喝什么？")
        customized = ProviderRequest(
            prompt=lookup.message_str,
            conversation=conversation,
            system_prompt="Fixed",
            func_tool=ToolSet(tools=[registered]),
        )
        await instance.before_chat(lookup, customized)
        assert registered.description == previous
        assert (
            customized.func_tool.get_tool(registered.name).description
            == "先找当前发言者的相关线索"
        )
        assert customized.system_prompt == "Fixed" and not customized.contexts
        assert (
            "只引用可靠片段 &lt;线索&gt;" in customized.extra_user_content_parts[0].text
        )
        print(
            "Admin preview, literal guidance, request-local tools and temporary context: OK"
        )
        for preset, values in settings["presets"].items():
            settings = await post(
                "configure",
                {
                    "values": {**settings["values"], **values},
                    "version": settings["version"],
                    "confirm": True,
                },
            )
            assert settings["values"]["max_tokens"] == values["max_tokens"], preset
            assert settings["values"]["activity_log"] == "详细", preset
            assert settings["values"]["default_scope"] == "persona_user"
            same = await post(
                "lab",
                {
                    "identity": identity,
                    "text": "我喜欢喝什么？",
                    "mode": values["mode"],
                    "allow_models": True,
                },
            )
            assert "联合选择" in same["stages"] and "奶茶" in same["text"], (
                preset,
                same,
            )
            assert same["tokens"] <= min(same["budget"], values["max_tokens"])
            for field in (
                "user_id",
                "persona_id",
                "bot_id",
                "adapter_id",
                "platform_id",
            ):
                foreign = await post(
                    "lab",
                    {
                        "identity": {**identity, field: "unrelated"},
                        "text": "我喜欢喝什么？",
                        "mode": values["mode"],
                        "allow_models": True,
                    },
                )
                assert not any(
                    foreign[k] for k in ("selected", "text", "candidates", "paths")
                ), (preset, field)
            idle = await post(
                "lab",
                {
                    "identity": identity,
                    "text": "晚安",
                    "mode": values["mode"],
                    "allow_models": True,
                },
            )
            assert not idle["text"] and not idle["tokens"] and not idle["budget"]
        settings = await post(
            "configure",
            {
                "values": {
                    **settings["values"],
                    **settings["presets"]["balanced"],
                    "tool_remember": True,
                },
                "version": settings["version"],
                "confirm": True,
            },
        )
        reminder = event("请记住我叫小云")
        req = ProviderRequest(prompt=reminder.message_str, conversation=conversation)
        await instance.before_chat(reminder, req)
        assert await instance.remember_memory(reminder, "我叫小云") == "已记住"
        assert not await instance.remember_memory(reminder, "我叫别人")
        note = await post("memories", {"q": "小云"})
        assert note["total"] == 1
        details = await post("detail", {"id": note["items"][0]["id"]})
        assert "evidence" not in details and "小云" in details["memory"]["text"]
        await post(
            "batch",
            {"action": "delete", "confirm": True, "ids": [note["items"][0]["id"]]},
        )
        assert not await instance.remember_memory(reminder, "我叫小云")
        replay = event("请记住我叫小云")
        replay.message_obj.message_id = reminder.message_obj.message_id
        await instance.before_chat(
            replay,
            ProviderRequest(prompt=replay.message_str, conversation=conversation),
        )
        assert not (await post("memories", {"q": "小云"}))["items"]
        context.provider_manager.provider_insts.append(WindowProvider())
        await post(
            "configure",
            {
                "values": {
                    **settings["values"],
                    "tool_remember": False,
                    "extract_provider": "window-fixture",
                    "extract_interval_ms": 100,
                    "use_llm": True,
                    "instant_llm": False,
                },
                "version": settings["version"],
                "confirm": True,
            },
        )
        print("Explicit capture, tool deduplication, deletion and redelivery: OK")
        # Simulate a second plugin appending transport metadata to a Plain chain.
        incoming = event("昨晚又做了个噩梦")
        incoming.message_obj.message.append(Plain(" [MSG_ID:-123456789]"))
        await instance.before_chat(
            incoming,
            ProviderRequest(prompt=incoming.message_str, conversation=conversation),
        )
        assert not (await post("memories", {"q": "噩梦"}))["items"]
        queued = await post("maintenance", {"action": "summarize"})
        assert "已安排整理" in queued["message"]
        for _ in range(200):
            if found := (await post("memories", {"q": "噩梦"}))["items"]:
                break
            await asyncio.sleep(0.05)
        else:
            raise AssertionError("Automatic memory did not appear in the Dashboard")
        zone = ZoneInfo(context.get_config(incoming.unified_msg_origin)["timezone"])
        sent = datetime.fromtimestamp(incoming.message_obj.timestamp, zone)
        previous = sent.date() - timedelta(days=1)
        assert (
            len(found) == 1 and found[0]["text"] == f"同名测试{previous}晚上又做噩梦"
        ), found
        assert found[0]["subject_name"] == "同名测试"
        assert any(
            entry["plugin_name"] == NAME
            and entry["level"] == "INFO"
            and entry["body"].startswith("YunJian write source=automatic applied=1")
            for entry in broker.log_cache
        )
        question = event("我昨晚睡得怎么样？")
        question.message_obj.message.append(Plain(" [MSG_ID:123456790]"))
        followup = ProviderRequest(
            prompt=question.message_str, conversation=conversation
        )
        await instance.before_chat(question, followup)
        [context_part] = followup.extra_user_content_parts
        assert "噩梦" in context_part.text and "MSG_ID" not in context_part.text
        assert context_part._no_save
        await post(
            "batch", {"action": "delete", "confirm": True, "ids": [found[0]["id"]]}
        )
        print("Automatic short-message write, INFO notification and dated recall: OK")
        await post("maintenance", {"action": "backup"})
        for _ in range(200):
            if (await post("diagnostics"))["backups"]:
                break
            await asyncio.sleep(0.05)
        else:
            raise AssertionError("Backup did not appear in the Dashboard")
        print(
            "Native Dashboard route, 3 presets, CRUD, graphs, lab, profiles and backup: OK"
        )
        if browser:
            from browser_flow import run_browser

            await run_browser(manager, post)
        success, error = await manager.reload(NAME)
        assert success, error
        assert not instance.memory.ready and len(context.registered_web_apis) == 1
        reloaded = await post("settings")
        assert reloaded["values"]["activity_log"] == "详细"
        assert reloaded["values"]["prompt_search"] == "先找当前发言者的相关线索"
        if browser:
            assert (
                reloaded["values"]["prompt_inject"]
                == reloaded["schema"]["prompt_inject"]["default"]
            )
        assert (
            len([t for t in llm_tools.func_list if t.name.startswith("yunjian_")]) == 3
        )
        assert (await post("memories", {"q": "青禾"}))["total"] == 2
        await post(
            "batch", {"action": "delete", "confirm": True, "ids": [revised["id"]]}
        )
        assert not (await post("memories", {"q": "青禾"}))["items"]
        assert not (await post("memories", {"q": "小云"}))["items"]
        scope = {"user_id": identity["user_id"]}
        summary = await post("purge", scope)
        assert summary["count"] == summary["profile_count"] == 1
        # The two drink queries and the follow-up are collected for the model.
        # Replaying the same request never creates a second message.
        assert summary["evidence_count"] == 4 + (315 if measure else 0), summary
        await post(
            "profile", {"identity": identity, "name": "另一个名字", "confirm": True}
        )
        await post("purge", {**scope, **summary, "confirm": True}, expected=400)
        summary = await post("purge", scope)
        assert await post("purge", {**scope, **summary, "confirm": True}) == summary
        assert (await post("overview"))["total"] == 0
        print("Hot reload, persistence, version-chain erasure and tool uniqueness: OK")
        from dispatch import check_dispatch
        from personas import check_personas
        from webchat import check_turns

        await check_dispatch(
            context.get_registered_star(NAME).star_cls, manager, plugin, post
        )
        await check_turns(context.get_registered_star(NAME).star_cls, post)
        await check_personas(context.get_registered_star(NAME).star_cls, event, post)
    finally:
        loaded = context.get_registered_star(NAME)
        if loaded and loaded.star_cls:
            await manager._terminate_plugin(loaded)
            await manager._unbind_plugin(NAME, loaded.module_path)
        await sp.close()
        await db_helper.engine.dispose()
        assert not context.registered_web_apis
        assert not [
            task for task in asyncio.all_tasks() if task.get_name().startswith("yun-")
        ]
        assert not [t for t in llm_tools.func_list if t.name.startswith("yunjian_")]
        print("Unload and teardown: OK")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--browser", action="store_true")
    parser.add_argument("--archive", type=Path)
    parser.add_argument("--measure", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="yunjian-host-") as temp:
        asyncio.run(
            check(
                Path(temp).resolve(),
                browser=args.browser,
                archive=args.archive,
                measure=args.measure,
            )
        )
