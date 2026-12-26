"""AstrBot event identity resolution and ephemeral context handling."""

import asyncio
import re
import time
from copy import copy
from dataclasses import dataclass, field
from typing import Any

from astrbot.api.agents import TextPart
from astrbot.api.message_components import At, Forward, Image, Node, Nodes, Plain, Reply

from .access import Identity, digest
from .intake import COMMANDS, Arrival
from .prompts import TOOL_PROMPTS, guidance
from .service import Memory
from .write import clean, collectible
from .write.quality import explicit_body

TURN = "yunjian.turn.v1"
TOOLS = {
    "yunjian_search_memory": "tool_search",
    "yunjian_remember_memory": "tool_remember",
    "yunjian_update_memory": "tool_update",
}
_CORRECTION = re.compile(
    r"^(?:我)?(?:现在|目前|其实|已经|再也)?(?:不再|不[喝吃用]|不喜欢|改[喝吃用叫]|换[成用])"
    r"|(?:更正|纠正|说错了|记错了|请把.+改成)"
)
_GROUP_REPAIR = re.compile(
    r"(?:你)?(?:是不是|是否|可能)?(?:记错|说错)(?:了|吗|吧)?|"
    r"(?:这|那|完全|一点都|全都|都)?不对(?:啊|吧|呀|呢|哦)?|答非所问"
)
_IMPRESSION = re.compile(
    r"印象|形象|长相|长什么样|(?:认识|了解|记得)(?:他|她|这位|那位|这个人|这人|群友|吗|么|嘛|$)"
    r"|(?:他|她|对方|这位|那位|群友)的?记忆"
)
_IMPRESSION_FOLLOWUP = re.compile(
    r"(?:你|可以|能|请|帮我|再|那){0,4}(?:查(?:看|找)?(?:一?下|一查|查)?"
    r"(?:他|她|对方|那位)?的?记忆|(?:别|不要|不用)用?(?:他|她|对方)?的?头像"
    r"|用(?:你|聊天)?的?印象)(?:吧|吗|呀|呢|啊|了)?"
)
_GROUP_ROLE = re.compile(r"群主|群管理员")
_DECLINE = re.compile(
    r"(?:别|不用|不要|不许|不必|无需|禁止|请勿|停止)(?:再|去|继续|帮我|给我|主动|自动){0,4}"
    r"(?:查|翻|搜|调|读取|使用|用|参考|提取|检索|回忆).{0,12}(?:记忆|记录|历史|往事|以前|过去)"
)


def _group_target(
    memory: Memory, who: Identity, arrival: Arrival, messages: list[Any]
) -> str | None:
    """Return a verified member, an ordinary query ('') or a blocked lookup (None)."""
    compact = re.sub(r"[\W_]+", "", arrival.text)
    focus = memory.person_focus
    impression = bool(_IMPRESSION.search(compact))
    followup = bool(_IMPRESSION_FOLLOWUP.fullmatch(compact))
    if (
        _GROUP_REPAIR.fullmatch(compact)
        or (arrival.reply and not compact)
        or (
            _GROUP_ROLE.search(compact)
            and (impression or re.search(r"是谁|谁是|哪个|哪位|是不是", compact))
        )
    ):
        focus.put(who.thread, "")
        return None
    if impression or followup:
        targets = {
            str(part.qq if isinstance(part, At) else part.sender_id)
            for part in messages
            if isinstance(part, (At, Reply))
        } - {arrival.bot}
        if targets and not re.search(r"对我|我的(?:形象|长相|记忆)|记得我", compact):
            if len(targets) != 1 or not re.fullmatch(
                r"[1-9][0-9]{0,19}", target := targets.pop()
            ):
                focus.put(who.thread, "")
                return None
            focus.put(who.thread, target)
            return target
        if not targets and followup:
            if previous := focus.get(who.thread):
                return previous
            if re.search(r"他|她|对方|那位", compact):
                return None
    focus.put(who.thread, "")
    return ""


@dataclass(slots=True, repr=False)
class Turn:
    """Per-message tool budget. Never attach a conversation transcript to extras."""

    thread: str
    key: str
    provider: str
    epoch: int
    participant: str | None = ""
    reply_owner: Identity | None = None
    reply_to: str = ""
    delivery_candidate: int | None = None
    used: int = 0
    tool_tokens: int = 0
    calls: int = 0
    remembered: bool = False
    queries: set[str] = field(default_factory=set)
    exposed: dict[int, int] = field(default_factory=dict)
    seen: set[int] = field(default_factory=set)
    elapsed: float = 0.0
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


async def request(memory: Memory, event: Any, req: Any, *, deadline: float) -> None:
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
            elif registered := req.func_tool.get_tool(name):
                # AstrBot reuses registered tool objects across users and requests.
                local = copy(registered)
                local.description = guidance(config, TOOL_PROMPTS[name])
                req.func_tool.add_tool(local)
    arrival = Arrival.read(memory, event)
    who = await arrival.identify(memory, req)
    access = await memory.access(who)
    if not access.valid:
        memory.activity.debug("recall skipped reason=unavailable")
        if req.func_tool is not None:
            for name in TOOLS:
                req.func_tool.remove_tool(name)
        return
    text = arrival.text
    if COMMANDS.match(text):
        memory.activity.debug("chat skipped reason=command")
        return
    key = arrival.source.key
    provider = arrival.provider
    if not isinstance(provider, str) or not provider:
        try:
            provider = await memory.context.get_current_chat_provider_id(
                who.source_session_id
            )
        except Exception:
            provider = ""
    turn = Turn(who.thread, digest(who.thread, key), provider, memory.epoch)
    event.set_extra(TURN, turn)
    caption = ""
    parts = req.extra_user_content_parts
    messages = event.get_messages()
    if _DECLINE.search(text):
        turn.participant = None
        memory.person_focus.put(who.thread, "")
    elif arrival.platform == "aiocqhttp" and who.group_id:
        turn.participant = _group_target(memory, who, arrival, messages)
    if turn.participant != "":
        # Optional signal for context plugins. Never export the target or text.
        event.set_extra("yunjian.skip_fallback.v1", True)
        if turn.participant is None and req.func_tool is not None:
            req.func_tool.remove_tool("yunjian_search_memory")
    if (
        config["image_captions"]
        and any(isinstance(c, Image) for c in messages)
        and not any(isinstance(c, (Forward, Node, Nodes, Reply)) for c in messages)
        and (
            not any(isinstance(c, Plain) and c.text.strip() for c in messages)
            or collectible(text)
        )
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
        if await arrival.collect(memory, access, caption=caption, provider=provider):
            event.set_extra("yunjian.skip_fallback.v1", True)
            turn.remembered = True
            turn.epoch = memory.epoch
            return
        if (
            config["capture_replies"]
            and who.can_capture(config)
            and collectible(text)
            and requested is None
            and access.valid
        ):
            turn.reply_owner, turn.reply_to = who, key
    except ValueError:
        memory.activity.mark("filtered")
    except Exception as exc:
        memory.provider.warn("capture", exc)
    if not text or not access.valid:
        memory.activity.debug(
            "recall skipped reason=%s", "empty" if not text else "invalidated"
        )
        return
    participant = turn.participant
    if participant is None:
        memory.activity.debug("recall skipped reason=context_only")
        return
    recent = memory.recent.get(who.thread, ())
    if len(text) <= 768 and (collectible(text) or len(text) >= 6):
        memory.recent.put(who.thread, (*recent[-2:], text[:240]))
    verifying = re.search(
        r"比较|对比|原文|核实|求证|对不对|是不是|以前.{0,8}现在|现在.{0,8}以前", text
    )
    if (
        requested is not None
        or (_CORRECTION.search(text) and not verifying)
        or not config["max_tokens"]
    ):
        event.set_extra("yunjian.skip_fallback.v1", True)
        memory.activity.debug(
            "recall skipped reason=%s",
            "write_only" if config["max_tokens"] else "disabled",
        )
        return
    result = await memory.recall(
        access,
        "" if participant else text,
        recent=() if participant else recent,
        provider=provider,
        turn=turn.key,
        deadline=deadline,
        group_id=who.group_id if participant else "",
        participant=participant,
    )
    if not access.valid or time.perf_counter() >= deadline:
        memory.activity.debug("recall skipped reason=invalidated")
        return
    if result.get("text") and result["tokens"] <= config["max_tokens"]:
        parts.append(TextPart(text=result["text"]).mark_as_temp())
        turn.used = result["tokens"]
        turn.seen.update(item["id"] for item in result["selected"])
    memory.activity.recall("chat", result, injected=turn.used)


async def sent(memory: Memory, event: Any) -> None:
    """Collect a delivered text answer bound to a previously admitted request.

    The host's post-send hook acknowledges at least one segment. A partial
    multi-segment delivery cannot certify the entire answer. Stream previews,
    runner errors, tool messages and plugin commands have no such receipt.
    """
    sent_at = time.time()
    turn = event.get_extra(TURN)
    result = event.get_result()
    if (
        not memory.ready
        or not isinstance(turn, Turn)
        or not turn.reply_owner
        or turn.epoch != memory.epoch
        or not memory.config["capture_replies"]
        or not result
        or not result.is_llm_result()
        or getattr(result, "type", None)
        in {"reasoning", "tool_call", "agent_stats", "break", "audio_chunk"}
    ):
        return
    body = [part for part in result.chain if not isinstance(part, (At, Reply))]
    if not body or not all(isinstance(part, Plain) for part in body):
        return
    cfg = memory.context.get_config(str(event.unified_msg_origin))
    # Voice components are detached by the host and can succeed independently
    # of a failed text send. Do not infer delivery from that aggregate receipt.
    if cfg.get("provider_tts_settings", {}).get("enable") or (
        len(body) > 1
        and cfg.get("platform_settings", {}).get("segmented_reply", {}).get("enable")
    ):
        return
    raw = "".join(part.text for part in body)
    reasoning = event.get_extra("_llm_reasoning_content")
    if isinstance(reasoning, str) and reasoning.strip() and reasoning in raw:
        return
    text = clean(raw)
    if not collectible(text, "assistant"):
        return
    arrival = Arrival.read(memory, event, cfg)
    if turn.remembered or turn.reply_to != arrival.source.key:
        return
    if arrival.platform == "webchat":
        # WebChat's send can complete normally after a client disconnects.
        # Require the request to still be routed to this exact view.
        from astrbot.core.platform.sources.webchat.webchat_queue_mgr import (
            webchat_queue_mgr,
        )

        view = event.get_extra("view_session_id")
        if not view or str(event.message_obj.message_id) not in (
            webchat_queue_mgr.list_back_request_ids(view)
        ):
            return
    who = await arrival.identify(memory)
    if not who.conversation_id or who != turn.reply_owner:
        return
    link = await arrival.web.bind(memory.context) if arrival.web else None
    access = await memory.access(who)
    if turn.epoch != memory.epoch or not access.valid:
        return
    # The adapter does not expose a universal outgoing message ID. Use the
    # authenticated parent message plus role, never a digest of answer text.
    await memory.capture(
        access,
        "reply:" + turn.key,
        text,
        provider=turn.provider,
        reply_to=turn.reply_to,
        label=arrival.sender_label,
        link=link,
        own_reply=True,
        at=sent_at,
    )
