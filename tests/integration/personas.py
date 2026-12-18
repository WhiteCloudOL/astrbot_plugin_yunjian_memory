"""Verify the plugin's persona continuity against a disposable AstrBot database."""

from astrbot.core.db.po import Persona
from sqlalchemy import update


async def check_personas(instance, event, post):
    """Exercise host refresh, replacement and admin rebind using real conversations."""
    mem = instance.memory
    context = mem.context
    personas = context.persona_manager
    user = "persona-reader"
    umo = event("test", user).unified_msg_origin
    await context.conversation_manager.new_conversation(umo, "adapter")
    agent = context.get_config(umo)["agent"]
    runner = agent["config"]
    cfg = runner["persona"] if agent["runtime"] == "astrbot" else runner
    original = cfg["persona_id"]

    async def command(arg, ev=None):
        incoming = ev or event("云笺 " + arg, user)
        incoming.role = "admin"
        replies = [r async for r in instance.yunjian(incoming, arg)]
        return replies[0].get_plain_text()

    before = "晨光"
    after = "晨曦"
    row = await personas.create_persona(before, "Fixture")
    try:
        cfg["persona_id"] = before
        assert "已记住" in await command("记住 我喜欢喝桂花乌龙茶")
        assert "桂花乌龙茶" in await command("我的记忆")

        # The stock UI cannot rename a row. Emulate a host migration while
        # keeping the original primary key, creation time and conversation.
        async with personas.db.get_db() as session, session.begin():
            await session.execute(
                update(Persona).where(Persona.id == row.id).values(persona_id=after)
            )
        await personas.initialize()
        cfg["persona_id"] = after
        assert "桂花乌龙茶" in await command("我的记忆")
        assert (await post("overview"))["persona_labels"][before] == after
        assert mem.directory.active[after] == before

        await personas.delete_persona(after)
        await personas.create_persona(after, "Fixture")
        retry_event = event("云笺 我的记忆", user)
        assert "暂时没有" in await command("我的记忆", retry_event)
        await post("personas", username="viewer", expected=403)
        items = (await post("personas"))["items"]
        old = next(x for x in items if x["slot"] == before)
        new = next(x for x in items if x["name"] == after and x["active"])
        assert not old["active"] and old["memories"] == 1 and not new["memories"]
        move = {
            "source": before,
            "target": new["slot"],
            "source_version": old["version"],
            "target_version": new["version"],
            "confirm": True,
        }
        await post("rebind_persona", move, username="viewer", expected=403)
        await post("rebind_persona", {**move, "confirm": False}, expected=400)
        await post("rebind_persona", {**move, "target_version": "stale"}, expected=400)
        assert "暂时没有" in await command("我的记忆")
        scope = {"persona_id": before}
        preview = await post("purge", scope)
        assert preview["count"] == 1
        assert "已重新绑定" in (await post("rebind_persona", move))["message"]
        await post("purge", {**scope, **preview, "confirm": True}, expected=400)
        assert "桂花乌龙茶" not in await command("我的记忆", retry_event)
        assert "桂花乌龙茶" in await command("我的记忆")
        await post("rebind_persona", move, expected=400)
        print("Persona row rename, replacement, stale event and confirmed transfer: OK")
    finally:
        cfg["persona_id"] = original
