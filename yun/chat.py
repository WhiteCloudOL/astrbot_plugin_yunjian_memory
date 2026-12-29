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
from .origin import onebot_address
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
    r"^(?:我)?(?:现在|目前|最近|这阵子|从今天起|以后|其实|已经|再也){0,2}"
    r"(?:不再|不[喝吃用]|不喜欢|改[喝吃用叫]|换[成用])"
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
_MEMBER_FACT = re.compile(
    r"(?:那|那么)?(?:请问|你觉得|帮我查一下|你?还?记得|你?知道)?"
    r"(?:他|她|对方|这位|那位)?的?"
    r"(?P<topic>(?:平时|通常|最|比较|一般){0,2}(?:喜欢|爱喝|爱吃|常喝|常吃|偏好|口味|"
    r"兴趣|爱好|生日|职业|家乡|住在|常用)[^我咱你他她]{0,16}?"
    r"(?:(?:什么|哪一?[天里个儿种款些类]|几[月号]|啥|还是)[^我咱你他她]{0,10}|呢|吗)"
    r"(?:来着|呀|啊|呢|吗|嘛){0,2}|生日|职业|爱好|兴趣|口味|偏好)"
)
_OTHER_PERSON = re.compile(r"(?<!其)[他她]|这位|那位|对方|这人|群友")
_GROUP_ROLE = re.compile(r"群主|群管理员")
_DECLINE = re.compile(
    r"(?:(?<![分特个区辨])别|不用|不要|不许|不必|无需|禁止|请勿|停止)(?:再|去|继续|帮我|给我|主动|自动|尝试){0,4}"
    r"(?:查|翻|搜|调|读|访问|使用|用|参考|提取|检索|回忆).{0,12}(?:记忆|记录|历史|往事|以前|过去|云笺)"
)


def _group_target(
    memory: Memory, who: Identity, arrival: Arrival, messages: list[Any], compact: str
) -> str | None:
    """Return a verified member, an ordinary query ('') or a blocked lookup (None)."""
    focus = memory.person_focus
    impression = bool(_IMPRESSION.search(compact))
    followup = bool(_IMPRESSION_FOLLOWUP.fullmatch(compact))
    personal = _MEMBER_FACT.fullmatch(compact)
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
    if impression or followup or personal:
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
        if not targets and (followup or _OTHER_PERSON.search(compact)):
            if (previous := focus.get(who.thread)) and (
                followup or "群友" not in compact
            ):
                return previous
            if _OTHER_PERSON.search(compact):
                focus.put(who.thread, "")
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
    final_answer: tuple[int, str] | None = None
    used: int = 0
    tool_tokens: int = 0
    role_seen: set[str] = field(default_factory=set)
    calls: int = 0
    remembered: bool = False
    queries: set[str] = field(default_factory=set)
    exposed: dict[int, int] = field(default_factory=dict)
    seen: set[int] = field(default_factory=set)
    elapsed: float = 0.0
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    def mark_answer(self, run_context: Any, response: Any) -> None:
        """Bind the final reply without keeping response text on the event.

        Args:
            run_context: Host execution state at the final agent hook.
            response: Final model output, possibly absent on failure.
        """
        self.final_answer = (0, "")
        if (
            getattr(run_context, "run_end_reason", "") in ("cancelled", "error")
            or getattr(response, "role", "") != "assistant"
            or getattr(response, "tools_call_name", None)
            or getattr(response, "is_chunk", False)
        ):
            return
        chain = getattr(response, "result_chain", None)
        body = (
            "".join(part.text for part in chain.chain if isinstance(part, Plain))
            if chain
            else getattr(response, "completion_text", "")
        )
        if isinstance(body, str) and 0 < len(body) <= 32768 and body.strip():
            self.final_answer = (len(body.strip()), digest(body.strip()))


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
    if arrival.platform == "aiocqhttp" and await memory.ledger.withdrawn(
        onebot_address(
            arrival.adapter,
            arrival.bot,
            arrival.group,
            arrival.user,
            arrival.source.key,
        )
    ):
        event.set_extra("yunjian.skip_fallback.v1", True)
        if req.func_tool is not None:
            for name in TOOLS:
                req.func_tool.remove_tool(name)
        return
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
            selected = await memory.context.get_current_chat_provider_id(
                who.source_session_id
            )
            provider = selected if isinstance(selected, str) else ""
        except (Exception, asyncio.CancelledError):
            if (task := asyncio.current_task()) and task.cancelling():
                raise
            provider = ""
    turn = Turn(who.thread, digest(who.thread, key), provider, memory.epoch)
    event.set_extra(TURN, turn)
    caption = ""
    parts = req.extra_user_content_parts
    messages = event.get_messages()
    compact = re.sub(r"[\W_]+", "", text)
    if _DECLINE.search(compact):
        turn.participant = None
        memory.person_focus.put(who.thread, "")
    elif arrival.platform == "aiocqhttp" and who.group_id:
        turn.participant = _group_target(memory, who, arrival, messages, compact)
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
            event.set_extra("yunjian.delivery.v1", True)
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
    if not participant and len(text) <= 768 and collectible(text):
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
    # Keep targeted topic questions narrow. A generic impression can browse
    # the member's public contributions without adding descriptive keywords.
    topic = _MEMBER_FACT.fullmatch(compact) if participant else None
    result = await memory.recall(
        access,
        topic["topic"] if topic else "" if participant else text,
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
    if result.get("skip_fallback"):
        event.set_extra("yunjian.skip_fallback.v1", True)
    if result.get("text") and result["tokens"] <= config["max_tokens"]:
        parts.append(TextPart(text=result["text"]).mark_as_temp())
        turn.used = result["tokens"]
        if role := result.get("role_context"):
            turn.role_seen.update(digest(line) for line in role.split("\n- ")[1:])
        turn.seen.update(item["id"] for item in result["selected"])
    memory.activity.recall("chat", result, injected=turn.used)


async def sent(memory: Memory, event: Any, *, receipt: Any = None) -> None:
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
        in {
            "reasoning",
            "tool_call",
            "tool_call_result",
            "tool_direct_result",
            "agent_stats",
            "chatui_error",
            "break",
            "audio_chunk",
        }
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
    # Native 4.30 turns mark *every* completed message as an LLM result,
    # including tool preambles and localized errors. Only the final response
    # has a matching agent completion. Legacy direct sends lack TurnPrepared.
    if turn.final_answer == (0, "") or (
        turn.final_answer is None and event.get_extra("_agent_chat_model") is not None
    ):
        return
    raw = "".join(part.text for part in body)
    if receipt is not None:
        # Yunqi hands the first unit to the native responder, then sends the
        # rest before this hook. An empty receipt means incomplete delivery.
        if (
            not isinstance(receipt, tuple)
            or len(receipt) != 2
            or receipt[0] != id(result)
            or not isinstance(receipt[1], str)
            or not receipt[1]
        ):
            return
        raw = receipt[1]
    elif turn.final_answer is not None:
        # The host may prepend a configured prefix or buffer tool narration
        # in the same chain. Only the verified answer belongs in memory.
        length, signature = turn.final_answer
        raw = raw.rstrip()[-length:]
        if digest(raw) != signature:
            return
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
    event.set_extra("yunjian.delivery.v1", None)
    turn.reply_owner = None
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
