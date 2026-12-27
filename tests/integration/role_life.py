"""Verify role-owned plugin writes and same-user receipts through the live Star."""

import asyncio
import time
from types import SimpleNamespace


async def check_role_life(instance, caller, peer_name, incoming, set_policy, post):
    from data.plugins.astrbot_plugin_yunjian_memory.yun import role_life
    from data.plugins.astrbot_plugin_yunjian_memory.yun.intake import resolve
    from data.plugins.astrbot_plugin_yunjian_memory.yun.records import remember, source
    from data.plugins.astrbot_plugin_yunjian_memory.yun.write import Draft

    mem = instance.memory
    peer = mem.context.get_registered_star(peer_name)
    assert (
        instance.capabilities(caller=caller)["features"]["role_life_memory"]["enabled"]
        is True
    )
    event = incoming("你完成过什么作品")
    who = await resolve(mem, event)
    name = next(
        name for name, slot in mem.directory.active.items() if slot == who.persona_id
    )
    role = {
        "persona_name": name,
        "persona_key": role_life.host_key(mem.context, name),
        "source_world": "fixture-world",
        "scope": "persona",
    }
    at = int(time.time()) - 120
    fact = {
        "source_id": "c" * 64,
        "revision": 1,
        "kind": "work",
        "visibility": "character",
        "occurred_at": at,
        "timezone": "Asia/Shanghai",
        "title": "完成银色书签",
        "summary": "我打磨了银色书签，并放在工作台。",
        "location": "工作室",
    }

    async def write(value=fact, actor=caller):
        return await instance.write_role_life_fact(caller=actor, role=role, fact=value)

    async def deny(call):
        try:
            await call()
        except PermissionError:
            return
        raise AssertionError("Unapproved role write")

    await set_policy(trusted_plugins=["other-plugin"])
    await deny(write)
    await set_policy(trusted_plugins=[])
    caps = instance.capabilities(caller=caller)
    assert (
        caps["contract_version"] == 1
        and caps["features"]["role_life_memory"]["enabled"]
    )
    assert {"write_role_life_fact", "revoke_role_life_fact"} <= set(caps["methods"])
    await deny(lambda: write(actor=SimpleNamespace(name=peer_name)))
    peer.activated = False
    try:
        await deny(write)
    finally:
        peer.activated = True
    writes = await asyncio.gather(write(), write(), write())
    assert [r["disposition"] for r in writes].count("created") == 1
    receipt = writes[0]["receipt"]
    assert all(r["receipt"] == receipt for r in writes)
    assert (await write(fact | {"summary": "不一致"}))["status"] == "conflict"
    manager = mem.context.persona_manager
    inventory = manager.get_all_personas
    entered, release = asyncio.Event(), asyncio.Event()

    async def delayed_inventory():
        entered.set()
        await release.wait()
        return await inventory()

    manager.get_all_personas = delayed_inventory
    try:
        pending = asyncio.create_task(write(fact | {"source_id": "d" * 64}))
        await asyncio.wait_for(entered.wait(), 3)
        peer.activated = False
        release.set()
        assert (await pending)["status"] == "unavailable"
    finally:
        release.set()
        peer.activated = True
        manager.get_all_personas = inventory
    assert not await mem.db.read(
        lambda c: c.execute(
            "SELECT 1 FROM role_life WHERE source_id=?", ("d" * 64,)
        ).fetchone()
    )

    # Independent own-role context, no reference or user memory row.
    result = await mem.recall(
        await mem.access(who), "你做的银色书签怎么样", explicit=True
    )
    assert (
        "owner_kind=role" in result.get("text", "") and "银色书签" in result["text"]
    ), result
    assert all("银色书签" not in r["text"] for r in result["selected"])
    assert not (
        await mem.recall(
            await mem.access(who), "银色书签", explicit=True, other_sessions=True
        )
    ).get("role_context")
    group = await resolve(mem, incoming("你做的书签怎么样", group="A"))
    assert not (
        await mem.recall(await mem.access(group), "银色书签", explicit=True)
    ).get("role_context")
    assert (await write(fact | {"revision": 2, "visibility": "public"}))[
        "disposition"
    ] == "updated"
    assert "银色书签" in (
        await mem.recall(await mem.access(group), "银色书签", explicit=True)
    ).get("role_context", "")
    [item] = (await post("role_facts", {"q": "银色书签"}))["items"]
    assert (
        item["owner_kind"] == "role"
        and item["receipt"] == receipt
        and "user_id" not in item
    )
    await post(
        "role_fact_action",
        {
            "receipt": receipt,
            "revision": 2,
            "updated_at": item["updated_at"],
            "action": "delete",
            "confirm": True,
        },
    )
    assert (await write(fact | {"revision": 3}))["status"] == "unavailable"
    assert not (await mem.recall(await mem.access(who), "银色书签", explicit=True)).get(
        "role_context"
    )
    assert (
        await instance.revoke_role_life_fact(
            caller=caller, role=role, source_id=fact["source_id"], revision=4
        )
    )["receipt"] == receipt
    await set_policy(plugin_api_enabled=False)
    await deny(write)
    await set_policy(plugin_api_enabled=True, trusted_plugins=[])

    # Create a separate verified identity and source UMO within the isolated fixture.
    old_event = incoming("以前的会话", session="fixture-past")
    await mem.context.conversation_manager.new_conversation(
        old_event.unified_msg_origin, "demo"
    )
    old = await resolve(mem, old_event)
    assert old.user_id == who.user_id and old.source_session_id != who.source_session_id

    def add(c, identity, text, key):
        msg = source(c, identity, key, text, at, processed=True)
        assert msg
        return remember(
            c, identity, Draft(text, "episode", (msg.id,)), mem.config, scope="default"
        )

    mid = await mem.db.write(lambda c: add(c, old, "我完成了蓝色拼图", "role-api-old"))
    group_mid = await mem.db.write(
        lambda c: add(c, group, "我讨论了一次森林展览", "role-api-group")
    )
    opts = {
        "caller": caller,
        "source": {"user_id": who.user_id},
        "filters": {"ids": [mid]},
        "purpose": "recall",
    }
    event = incoming("查看我的拼图")
    page = await instance.query_memories(event, **opts)
    assert [r["id"] for r in page["items"]] == [mid], page
    exact = await instance.query_memories(
        event,
        caller=caller,
        source={"source_session_id": old.source_session_id},
        same_user_sessions=True,
        filters={"ids": [mid]},
    )
    assert [r["id"] for r in exact["items"]] == [mid]
    try:
        await instance.query_memories(
            event, caller=caller, source={"user_id": "other"}, same_user_sessions=True
        )
    except ValueError:
        pass
    else:
        raise AssertionError("Same-user query accepted an arbitrary user")

    refs = [r["ref"] for r in page["items"]]
    assert (
        await instance.resolve_refs(event, caller=caller, refs=refs, purpose="recall")
    )["items"]
    assert not (await instance.query_memories(event, **opts, same_user_sessions=False))[
        "items"
    ]
    group_event = incoming("查看本人群消息", group="A")
    gp = await instance.query_memories(
        group_event,
        caller=caller,
        source={"user_id": who.user_id},
        same_user_sessions=True,
        filters={"ids": [mid, group_mid]},
    )
    assert {item["id"] for item in gp["items"]} == {mid, group_mid}
    entry = next(item for item in gp["items"] if item["id"] == group_mid)
    assert entry["disclosure"] == {
        "group_id": "A",
        "allowed": True,
    }
    again = await instance.resolve_refs(
        group_event, caller=caller, refs=[entry["ref"]], purpose="recall"
    )
    assert again["items"][0]["disclosure"] == entry["disclosure"]
    await set_policy(default_scope="session")
    event = incoming("查看我的拼图")
    assert not (
        await instance.resolve_refs(event, caller=caller, refs=refs, purpose="recall")
    )["items"]
    assert not (await instance.query_memories(event, **opts))["items"]
    await set_policy(default_scope="persona_user")
    assert (await instance.query_memories(incoming("我的拼图"), **opts))["items"]
    print(
        "Role life API: authenticated revision receipts, independent recall, deletion, same-user sessions and group disclosure: OK"
    )
