"""AstrBot event identity resolution and ephemeral context handling."""

import asyncio
import re
import uuid
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote

from astrbot.api.agents import TextPart
from astrbot.api.message_components import Image, Plain, Reply

from .access import Identity, digest
from .providers import token_report
from .service import Memory
from .write import clean, collectible
from .write.quality import explicit_body

TURN = "yunjian.turn.v1"
TOOLS = {
    "yunjian_search_memory": "tool_search",
    "yunjian_remember_memory": "tool_remember",
    "yunjian_update_memory": "tool_update",
    "yunjian_read_memory_evidence": "tool_evidence",
}
_CORRECTION = re.compile(
    r"^(?:我)?(?:现在|目前|其实|已经|再也)?(?:不再|不[喝吃用]|不喜欢|改[喝吃用叫]|换[成用])"
    r"|(?:更正|纠正|说错了|记错了|请把.+改成)"
)


@dataclass(slots=True, repr=False)
class Turn:
    """Per-message tool budget. Never attach a conversation transcript to extras."""

    thread: str
    key: str
    persona: str
    provider: str
    epoch: int
    used: int = 0
    tool_tokens: int = 0
    calls: int = 0
    accounted: bool = False
    remembered: bool = False
    queries: set[str] = field(default_factory=set)
    exposed: set[int] = field(default_factory=set)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


async def resolve(context: Any, event: Any, req: Any = None) -> Identity:
    """Resolve the effective persona and configuration profile with no name fallback.

    Args:
        context: AstrBot plugin context.
        event: The actual incoming event; caller-supplied IDs are ignored.
        req: Optional current LLM request with the authoritative conversation ID.

    Raises:
        ValueError: An identity is incomplete or the runtime persona disagrees.
    """
    if getattr(event, "event_kind", "") == "agent_wakeup":
        raise ValueError("系统唤醒不参与记忆")
    umo = str(event.unified_msg_origin)
    platform = event.get_platform_name()
    adapter = event.get_platform_id()
    user = event.get_sender_id()
    bot = str(event.get_self_id() or "")
    group = str(event.get_group_id() or "")
    if not (umo and bot and user and adapter and platform) or (
        not event.is_private_chat() and not group
    ):
        raise ValueError("当前适配器未提供完整身份")
    if user == bot and platform != "webchat":
        raise ValueError("忽略机器人自身消息")
    profile = context.astrbot_config_mgr.get_conf_info(umo)["id"]
    if not profile:
        raise ValueError("无法确认当前配置文件")
    selected, persona, special = await context.persona_manager.resolve_selected_persona(
        umo=umo, platform_name=platform
    )
    runtime = context.get_config(umo).get("agent", {})
    config = runtime.get("config", {})
    assigned = (
        config.get("persona", {}) if runtime.get("runtime") == "astrbot" else config
    ).get("persona_id", "default")
    if special:
        if (
            platform != "webchat"
            or selected != "_chatui_default_"
            or assigned != "default"
        ):
            raise ValueError("人格回退，已隔离本轮记忆")
    elif (
        not persona
        or not selected
        or selected != assigned
        or persona.get("name") != selected
    ):
        raise ValueError("无法确认当前人格")
    trace = event.get_extra("_trace_persona_id")
    if trace and trace != selected:
        raise ValueError("运行时人格已变化")
    conversation = getattr(req, "conversation", None)
    cid = getattr(conversation, "cid", None)
    if req is not None and (not cid or getattr(conversation, "user_id", None) != umo):
        raise ValueError("请求与当前会话身份不匹配")
    if not cid:
        cid = await context.conversation_manager.get_curr_conversation_id(umo)
    bot_key = quote(bot, safe="") + "@" + quote(str(profile), safe="")
    return Identity(
        platform, adapter, bot_key, selected, user, group, str(cid or ""), umo
    )


def own_text(event: Any) -> str:
    """Read only top-level text and never flatten quotes, tool output or forwards."""
    messages = event.get_messages()
    text = "".join(c.text for c in messages if isinstance(c, Plain))
    if not messages:
        text = event.get_message_str()
    return clean(text)


def message_key(event: Any) -> str:
    """Prefer the platform's message identifier, falling back to a per-event nonce."""
    ident = str(getattr(event.message_obj, "message_id", "") or "")
    if not ident:
        ident = event.get_extra("yunjian.nonce") or uuid.uuid4().hex
        event.set_extra("yunjian.nonce", ident)
    return ident if len(ident) <= 256 and clean(ident) else digest(ident)


async def request(memory: Memory, event: Any, req: Any) -> None:
    """Attach only selected temporary parts to the current request, never its history."""
    if not memory.ready or isinstance(event.get_extra(TURN), Turn):
        memory.activity.debug(
            "chat skipped reason=%s", "duplicate" if memory.ready else "unavailable"
        )
        return
    config = memory.config
    if req.func_tool is not None:
        for name, option in TOOLS.items():
            if not config[option] or not config["max_tokens"]:
                req.func_tool.remove_tool(name)
    who = await resolve(memory.context, event, req)
    access = await memory.access(who)
    if not access.valid:
        memory.activity.debug("recall skipped reason=unavailable")
        if req.func_tool is not None:
            for name in TOOLS:
                req.func_tool.remove_tool(name)
        return
    text = own_text(event)
    if text.startswith(("/", "云笺 ", "yj ", "yunjian ")):
        memory.activity.debug("chat skipped reason=command")
        return
    key = message_key(event)
    provider = event.get_extra("selected_provider")
    if not isinstance(provider, str) or not provider:
        try:
            provider = await memory.context.get_current_chat_provider_id(
                who.source_session_id
            )
        except Exception:
            provider = ""
    turn = Turn(
        who.thread, digest(who.thread, key), who.persona_id, provider, memory.epoch
    )
    event.set_extra(TURN, turn)
    caption = ""
    parts = req.extra_user_content_parts
    messages = event.get_messages()
    reply = next((str(c.id) for c in messages if isinstance(c, Reply)), "")
    if (
        config["image_captions"]
        and any(isinstance(c, Image) for c in messages)
        and not reply
    ):
        for part in parts:
            body = (
                part.get("text", "")
                if isinstance(part, dict)
                else getattr(part, "text", "")
            )
            if isinstance(body, str) and (
                match := re.fullmatch(
                    r"<image_caption>(.{1,600})</image_caption>", body, re.DOTALL
                )
            ):
                caption = clean(match[1])
                break
    requested = explicit_body(text)
    try:
        if config["auto_capture"] and requested is not None and collectible(text):
            # This event has one source of truth even when a tool follows the
            # explicit user request. A queued copy could outlive a deletion.
            await memory.note(access, requested, key=key)
            turn.remembered = True
            turn.epoch = memory.epoch
            return
        await memory.capture(
            access, key, text, caption=caption, reply_to=reply, provider=provider
        )
    except Exception as exc:
        memory.provider.warn("capture", exc)
    if not text or not access.valid:
        memory.activity.debug(
            "recall skipped reason=%s", "empty" if not text else "invalidated"
        )
        return
    recent = memory.recent.get(who.thread, ())
    if len(text) <= 768 and (collectible(text) or len(text) >= 6):
        memory.recent.put(who.thread, (*recent[-2:], text[:240]))
    if requested is not None or _CORRECTION.search(text) or not config["max_tokens"]:
        memory.activity.debug(
            "recall skipped reason=%s",
            "write_only" if config["max_tokens"] else "disabled",
        )
        return
    result = await memory.recall(
        access, text, recent=recent, provider=provider, turn=turn.key
    )
    if not access.valid:
        memory.activity.debug("recall skipped reason=invalidated")
        return
    if result.get("text") and result["tokens"] <= config["max_tokens"]:
        parts.append(TextPart(text=result["text"]).mark_as_temp())
        turn.used = result["tokens"]
    memory.activity.recall("chat", result, injected=turn.used)


async def response(memory: Memory, event: Any, resp: Any) -> None:
    """Account for host usage once without admitting assistant claims as evidence."""
    turn = event.get_extra(TURN)
    if (
        not isinstance(turn, Turn)
        or turn.accounted
        or not memory.ready
        or turn.epoch != memory.epoch
        or getattr(resp, "is_chunk", False)
    ):
        return
    usage = token_report(resp)
    if usage:
        turn.accounted = True
        await memory.provider.record("chat", turn.persona, turn.provider, **usage)
