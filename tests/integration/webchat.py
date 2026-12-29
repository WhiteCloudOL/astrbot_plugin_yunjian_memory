"""Use the host's actual event journal and edit/retry projection."""

import asyncio
import uuid
from datetime import datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo


async def check_turns(instance, post):
    """Verify active WebChat user records and exact withdrawal across retries."""
    from astrbot.api.provider import ProviderRequest
    from astrbot.core.agent.conversation_events import ConversationEventWriter
    from astrbot.core.message.message_event_result import (
        MessageEventResult,
        ResultContentType,
    )
    from astrbot.core.platform.sources.webchat.webchat_adapter import WebChatAdapter
    from astrbot.core.platform.sources.webchat.webchat_queue_mgr import (
        webchat_queue_mgr,
    )

    mem = instance.memory
    settings = await post("settings")
    await post(
        "configure",
        {
            "values": {
                **settings["values"],
                "capture_whitelist_enabled": False,
                "instant_llm": True,
                "use_llm": True,
                "extract_provider": "window-fixture",
                "extract_interval_ms": 100,
            },
            "version": settings["version"],
            "confirm": True,
        },
    )
    manager = mem.context.conversation_manager
    database = manager.db
    store = database.conversation_store
    adapter = WebChatAdapter({"id": "webchat", "type": "webchat"}, {}, asyncio.Queue())
    session = "webchat-edit"
    sender = "alice"
    origin = f"webchat:FriendMessage:webchat!{sender}!{session}"
    cid = await manager.new_conversation(origin, "webchat")
    conversation = await manager.get_conversation(origin, cid)
    zone = ZoneInfo(mem.context.get_config(origin)["timezone"])

    async def deliver(body, turn, reply="", *, connected=True):
        obj = await adapter.convert_message(
            (
                sender,
                session,
                {
                    "message_id": uuid.uuid4().hex,
                    "turn_id": turn,
                    "message": [{"type": "plain", "text": body}],
                },
            )
        )
        event = adapter.create_event(obj)
        assert event.unified_msg_origin == origin and event.get_message_str() == body
        req = ProviderRequest(prompt=body, conversation=conversation)
        await instance.before_chat(event, req)
        if reply:
            event.set_result(
                MessageEventResult()
                .message(reply)
                .set_result_content_type(ResultContentType.LLM_RESULT)
            )
            request_id = str(obj.message_id)
            outgoing = (
                webchat_queue_mgr.get_or_create_back_queue(request_id, session)
                if connected
                else None
            )
            try:
                if hasattr(instance, "watch_delivery"):
                    await instance.watch_delivery(event)
                await event.send(event.get_result())
                if outgoing is not None:
                    assert outgoing.get_nowait()["data"] == reply
                await instance.after_sent(event)
            finally:
                webchat_queue_mgr.remove_back_queue(request_id)
        for _ in range(500):
            if not await mem.db.read(
                lambda c: bool(
                    c.execute(
                        "SELECT 1 FROM jobs WHERE kind='instant' AND state IN ('pending','running')"
                    ).fetchone()
                )
            ):
                return req
            await asyncio.sleep(0.01)
        raise AssertionError("Automatic WebChat job pending")

    async def create(body, replacement=None, reply="", *, connected=True):
        writer = ConversationEventWriter(store, await store.read(cid))
        turn = await writer.start_turn(
            {"kind": "im_wake"},
            event_id=replacement.turn_id if replacement else uuid.uuid4().hex,
        )
        display = replacement or await database.insert_platform_message_history(
            "webchat",
            session,
            {"type": "user", "message": [{"type": "plain", "text": body}]},
            sender_id=sender,
            turn_id=turn,
        )
        await deliver(body, turn, reply, connected=connected)
        snapshot = await store.read(cid)
        await writer.save_history(
            [*snapshot.messages, {"role": "user", "content": body}]
        )
        await writer.finish_turn("completed")
        return display

    async def rewind(display, body=None):
        snapshot = await store.read(cid)
        return await store.rewind_webchat(
            cid,
            display.id,
            expected_head=snapshot.revision.head_seq,
            expected_leaf=snapshot.revision.leaf_event_id,
            content={"type": "user", "message": [{"type": "plain", "text": body}]}
            if body
            else None,
        )

    async def matching(text):
        return await mem.db.read(
            lambda c: [
                tuple(r)
                for r in c.execute(
                    "SELECT m.id,e.turn_id FROM memories m JOIN memory_evidence l ON l.memory_id=m.id "
                    "JOIN evidence e ON l.evidence_id=e.id WHERE m.platform_id='webchat' AND e.text='' AND m.text=?",
                    (
                        f"{tomorrow}陪练最后十六小节"
                        if text == "明天我陪你练最后十六小节"
                        else text.removeprefix("我"),
                    ),
                )
            ]
        )

    first = await create("我喜欢吃芒果")
    await deliver("我喜欢吃芒果", first.turn_id)
    links = await matching("我喜欢吃芒果")
    assert len(links) == 1 and links[0][1] == first.turn_id
    second = await create("我喜欢吃芒果")
    assert len(await matching("我喜欢吃芒果")) == 2
    answer = "明天我陪你练最后十六小节"
    dropped = await create("我可能想学钢琴", reply=answer, connected=False)
    assert not await mem.db.read(
        lambda c: c.execute(
            "SELECT 1 FROM evidence WHERE turn_id=? AND role='assistant'",
            (dropped.turn_id,),
        ).fetchone()
    )
    pending = await create("我可能想学调酒", reply=answer)
    sent_at = await mem.db.read(
        lambda c: c.execute(
            "SELECT at FROM evidence WHERE turn_id=? AND role='assistant'",
            (pending.turn_id,),
        ).fetchone()[0]
    )
    tomorrow = datetime.fromtimestamp(sent_at, zone).date() + timedelta(days=1)
    assert (await matching(answer))[0][1] == pending.turn_id
    replacement = await rewind(second, "我喜欢吃葡萄")
    obj = await adapter.convert_message(
        (
            sender,
            session,
            {
                "message_id": uuid.uuid4().hex,
                "message": [{"type": "plain", "text": "云笺 我的记忆"}],
            },
        )
    )
    personal = adapter.create_event(obj)
    personal.role = "admin"
    listed = [r async for r in instance.yunjian(personal, "我的记忆")]
    assert "芒果" in listed[0].get_plain_text()
    assert await matching("我喜欢吃芒果") == links
    await mem.ledger.verify()
    assert not await matching(answer)
    assert await matching("我喜欢吃芒果") == links
    assert not await mem.db.read(
        lambda c: c.execute(
            "SELECT 1 FROM evidence WHERE turn_id IN (?,?)",
            (pending.turn_id, second.turn_id),
        ).fetchone()
    )
    await create("我喜欢吃葡萄", replacement)
    assert len(await matching("我喜欢吃葡萄")) == 1
    await rewind(first)
    answer = await deliver("我喜欢吃什么水果？", None)
    assert not any(
        "芒果" in part.text or "葡萄" in part.text
        for part in answer.extra_user_content_parts
    )
    listed = [r async for r in instance.yunjian(personal, "我的记忆")]
    assert not any(t in listed[0].get_plain_text() for t in ("葡萄", "芒果"))
    await mem.ledger.verify()
    assert not await matching("我喜欢吃芒果") and not await matching("我喜欢吃葡萄")
    await deliver("我喜欢吃芒果", first.turn_id)
    assert not await matching("我喜欢吃芒果")
    # Withdraw a live display row while extraction is outside its transaction.
    waiting, finish = asyncio.Event(), asyncio.Event()

    class Extractor:
        def meta(self):
            return SimpleNamespace(id="controlled", model="test")

        async def text_chat(self, **kwargs):
            assert not kwargs["contexts"] and "红茶" in kwargs["prompt"]
            waiting.set()
            await finish.wait()
            return SimpleNamespace(
                role="assistant",
                completion_text='{"facts":[{"evidence":2,"quote":"我喜欢喝红茶","note":"喜欢喝红茶","kind":"preference","attribute":"preference.drink","value":"红茶","importance":0.7,"confidence":0.96}],"summary":[]}',
            )

    providers = mem.context.provider_manager.provider_insts
    providers.append(Extractor())
    try:
        current = await post("settings")
        await post(
            "configure",
            {
                "values": {
                    **current["values"],
                    "batch_messages": 2,
                    "instant_llm": False,
                    "extract_provider": "controlled",
                    "use_llm": True,
                },
                "version": current["version"],
                "confirm": True,
            },
        )
        stable = await create("我喜欢游泳")
        retired = await create("我喜欢喝红茶")
        await asyncio.wait_for(waiting.wait(), 3)
        await rewind(retired, "我喜欢喝咖啡")
        finish.set()
        for _ in range(500):
            if not await mem.db.read(
                lambda c: c.execute(
                    "SELECT 1 FROM evidence WHERE turn_id=?", (retired.turn_id,)
                ).fetchone()
            ):
                break
            await asyncio.sleep(0.01)
        else:
            raise AssertionError("Withdrawn WebChat source survived extraction")
        assert not await matching("我喜欢喝红茶")
        assert await mem.db.read(
            lambda c: c.execute(
                "SELECT 1 FROM evidence WHERE turn_id=? AND job_id IS NULL AND processed=0",
                (stable.turn_id,),
            ).fetchone()
        )
        await deliver("我喜欢喝红茶", retired.turn_id)
        assert not await matching("我喜欢喝红茶")
    finally:
        finish.set()
        providers.pop()
    await adapter.terminate()
    print(
        "WebChat adapter, edit, retry, surviving source, stale replay and in-flight withdrawal: OK"
    )
