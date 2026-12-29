"""Bounded, non-activating event intake shared with the LLM hook."""

import asyncio
import re
import time
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

from astrbot.api.message_components import At, Forward, Node, Nodes, Plain, Reply

from . import PLUGIN
from .access import (
    Access,
    Identity,
    admitted,
    digest,
)
from .access import (
    require_host_access as require_host_access,
)
from .ledger import UnavailableTurn
from .origin import WebOrigin, onebot_address
from .personas import WEB_DEFAULT, catalog
from .service import Memory
from .write import clean, collectible
from .write.quality import explicit_body

EDIT = re.compile(
    r"^(?:请|麻烦)?把[「“](.{1,200})[」”]改成[「“](.{1,1000})[」”][。.!！]?$"
)
CONFIRM = re.compile(r"/?同意跟进 ([a-f0-9]{10})")
COMMANDS = re.compile(r"^(?:/|同意跟进 [a-f0-9]{10}$|(?:云笺|yj|yunjian)(?:\s|$))")


@dataclass(slots=True, repr=False)
class Stamp:
    """One stable source and verified thread per event, without message text."""

    key: str
    at: float
    observed_at: float
    thread: str = ""
    persona_key: str | None = None
    intake_epoch: int = -1
    clock_known: bool = False
    consent: str = ""
    # Keep receipt ordering independent of the host's UTC timestamp precision.
    observed_tick: float = field(default_factory=time.monotonic)


def stamp(event: Any) -> Stamp:
    """Read a platform ID and seconds or milliseconds, or share a per-event nonce."""
    cached = event.get_extra("yunjian.source")
    if isinstance(cached, Stamp):
        return cached
    original = getattr(event.message_obj, "message_id", None)
    key = str(original).strip() if original is not None else ""
    if not key:
        key = uuid.uuid4().hex
    elif len(key) > 256 or not clean(key):
        key = digest(key)
    now = time.time()
    receipt_only = event.get_platform_name() == "aiocqhttp"
    times = [(getattr(event.message_obj, "timestamp", None), not receipt_only)]
    raw = getattr(event.message_obj, "raw_message", None)
    # The aiocqhttp adapter stamps receipt time. Trust a platform send time
    # only on the outer event matching this source, never a quoted message.
    if raw is not None and original is not None and receipt_only:

        def field(name: str) -> Any:
            return (
                raw.get(name) if isinstance(raw, Mapping) else getattr(raw, name, None)
            )

        ids = {
            "message_id": original,
            "user_id": event.get_sender_id(),
            "self_id": event.get_self_id(),
        }
        group = str(event.get_group_id() or "")
        if group == str(field("group_id") or "") and all(
            v is not None and str(v).strip() and str(field(k)) == str(v)
            for k, v in ids.items()
        ):
            times.insert(0, (field("time"), True))
    at = now
    clock_known = False
    for value, trusted in times:
        if value is None or isinstance(value, bool):
            continue
        try:
            seconds = float(value)
            if seconds > 1e12:
                seconds /= 1000
            if 0 < seconds <= now + 300:
                at = seconds
                clock_known = trusted and seconds <= now
                break
        except (ValueError, TypeError, OverflowError):
            continue
    # Match the host preference clock, including coarse Windows ticks.
    result = Stamp(
        key, min(now, at), datetime.now(UTC).timestamp(), clock_known=clock_known
    )
    event.set_extra("yunjian.source", result)
    return result


def own_text(event: Any, prefixes: Sequence[str] = ()) -> str:
    """Never flatten embedded quotes, forwards, media or generated components."""
    messages = event.get_messages()
    if any(isinstance(c, (Forward, Node, Nodes)) for c in messages):
        return ""
    text = clean(
        "".join(c.text for c in messages if isinstance(c, Plain))
        if messages
        else event.get_message_str()
    )
    # Accept a host-stripped wake prefix only if the remaining text agrees
    # exactly with the author's own Plain components.
    for prefix in prefixes:
        if prefix and text.startswith(prefix):
            body = text[len(prefix) :].strip()
            if body == clean(event.get_message_str()):
                return body
    return text


def _assignment(cfg: Any) -> str:
    enabled = cfg.get("plugin_set", ["*"])
    if PLUGIN in cfg.get("disabled_plugins", []) or (
        "*" not in enabled and PLUGIN not in enabled
    ):
        raise ValueError("宿主未启用本插件")
    agent = cfg.get("agent", {})
    config = agent.get("config", {})
    persona = config.get("persona", {}) if agent.get("runtime") == "astrbot" else config
    assigned = persona.get("persona_id")
    if not isinstance(assigned, str) or not assigned or assigned == "[%None]":
        raise ValueError("没有可确认的人格配置")
    return assigned


@dataclass(frozen=True, slots=True, repr=False)
class Arrival:
    """Snapshot only address, source and own text while the host owns the event."""

    platform: str
    adapter: str
    bot: str
    user: str
    group: str
    umo: str
    profile: str
    assigned: str
    trace: str
    selected_cid: str
    source: Stamp
    text: str
    reply: str
    provider: str
    web: WebOrigin | None
    sender_label: str
    group_label: str
    mention: str = ""

    @classmethod
    def read(cls, memory: Memory, event: Any, cfg: Any = None) -> "Arrival":
        """Reject non-user messages before asynchronous selection or queueing."""
        context = memory.context
        if (
            getattr(event, "event_kind", "message") != "message"
            or event.is_button_interaction()
            or event.get_ui_interaction() is not None
        ):
            raise ValueError("系统事件不参与记忆")
        umo = str(event.unified_msg_origin)
        platform, adapter = event.get_platform_name(), event.get_platform_id()
        user, bot = event.get_sender_id(), str(event.get_self_id() or "")
        group = str(event.get_group_id() or "")
        kind = event.get_message_type().value
        if (
            not all((umo, platform, adapter, user, bot))
            or kind != ("GroupMessage" if group else "FriendMessage")
            or not umo.startswith(f"{adapter}:{kind}:")
            or not event.get_session_id()
        ):
            raise ValueError("无法确认来源会话或发言者")
        sender = getattr(event.message_obj, "sender", None)
        raw = getattr(event.message_obj, "raw_message", None)
        author = (
            raw.get("author") if isinstance(raw, dict) else getattr(raw, "author", None)
        )
        if (user == bot and platform != "webchat") or any(
            (
                member.get(key)
                if isinstance(member, dict)
                else getattr(member, key, None)
            )
            is True
            for member in (sender, author, raw)
            for key in ("is_bot", "bot", "is_robot")
        ):
            raise ValueError("机器人消息不参与记忆")
        profile = context.astrbot_config_mgr.get_conf_info(umo)["id"]
        if not profile:
            raise ValueError("无法确认当前配置文件")
        effective = context.get_config(umo) if cfg is None else cfg
        assigned = _assignment(effective)
        require_host_access(
            effective, umo, platform, group, admin=event.role == "admin"
        )
        provider = event.get_extra("selected_provider")
        selected = context.conversation_manager.session_conversations.get(umo, "")
        targets = {
            str(c.qq)
            for c in event.get_messages()
            if isinstance(c, At) and c.qq and str(c.qq) != "all"
        }
        target = targets.pop() if group and len(targets) == 1 else ""
        source = stamp(event)
        if source.persona_key is None:
            source.persona_key = catalog(context).get(assigned, "")
            source.intake_epoch = memory.intake_epoch
        return cls(
            platform,
            adapter,
            bot,
            user,
            group,
            umo,
            profile,
            assigned,
            event.get_extra("_trace_persona_id") or "",
            selected,
            source,
            own_text(event, effective.get("wake_prefix", ())),
            next((str(c.id) for c in event.get_messages() if isinstance(c, Reply)), ""),
            provider if isinstance(provider, str) else "",
            WebOrigin.read(event),
            getattr(sender, "nickname", "") or "",
            getattr(getattr(event.message_obj, "group", None), "group_name", "")
            if platform == "aiocqhttp"
            else "",
            "我" if target == bot else digest("mention", target) if target else "",
        )

    async def identify(
        self, memory: Memory, req: Any = None, *, passive: bool = False
    ) -> Identity:
        """Check the effective persona and the host-owned conversation without creating it."""
        context = memory.context
        (
            selected,
            persona,
            special,
        ) = await context.persona_manager.resolve_selected_persona(
            umo=self.umo, platform_name=self.platform
        )
        if (
            not selected
            or self.profile != context.astrbot_config_mgr.get_conf_info(self.umo)["id"]
            or self.assigned != _assignment(context.get_config(self.umo))
            or (self.trace and selected != self.trace)
        ):
            raise ValueError("会话配置或运行时人格已变化")
        if special:
            if (
                self.platform != "webchat"
                or selected != WEB_DEFAULT
                or self.assigned != "default"
            ):
                raise ValueError("人格回退，已隔离本轮记忆")
        elif (
            not persona or selected != self.assigned or persona.get("name") != selected
        ):
            raise ValueError("无法确认当前人格")
        manager = context.conversation_manager
        if req is not None:
            conversation = getattr(req, "conversation", None)
            cid = getattr(conversation, "cid", None)
            if (
                not cid
                or getattr(conversation, "user_id", None) != self.umo
                or getattr(conversation, "platform_id", self.adapter) != self.adapter
                or getattr(conversation, "persona_id", None) not in (None, "", selected)
            ):
                raise ValueError("请求与当前会话身份不匹配")
        else:
            cid = await manager.get_curr_conversation_id(self.umo)
            if passive:
                if not cid or (self.selected_cid and self.selected_cid != cid):
                    raise ValueError("被动采集无法确认来源对话")
                if not self.selected_cid:
                    # The first cache miss may race with a new window or a
                    # switch to an older one. The host persists UTC timestamps.
                    choice = await manager.db.get_preference(
                        "umo", self.umo, "sel_conv_id"
                    )
                    if (
                        not choice
                        or choice.value.get("val") != cid
                        or choice.updated_at.replace(tzinfo=UTC).timestamp()
                        >= self.source.observed_at
                    ):
                        raise ValueError("无法核实消息到达时的对话")
                row = await manager.db.conversation_store.get_metadata(cid)
                if (
                    not row
                    or row.umo != self.umo
                    or row.platform_id != self.adapter
                    or row.conversation_id != cid
                    or (row.persona_id and row.persona_id != selected)
                    or await manager.get_curr_conversation_id(self.umo) != cid
                ):
                    raise ValueError("来源对话与会话或人格不匹配")
        if not special:
            directory = await memory.sync_personas()
            if (
                not self.source.persona_key
                or self.source.persona_key != directory.host.get(selected)
            ):
                raise ValueError("无法核实消息到达时的人格记录")
            selected = directory.active[selected]
        if self.source.intake_epoch != memory.intake_epoch:
            raise ValueError("消息到达后授权或人格绑定已变化")
        bot_key = quote(self.bot, safe="") + "@" + quote(str(self.profile), safe="")
        who = Identity(
            self.platform,
            self.adapter,
            bot_key,
            selected,
            self.user,
            self.group,
            str(cid or ""),
            self.umo,
        )
        if self.source.thread and self.source.thread != who.thread:
            raise ValueError("同一事件的会话或身份已变化")
        self.source.thread = who.thread
        return who

    async def collect(
        self, memory: Memory, access: Access, *, caption: str = "", provider: str = ""
    ) -> bool:
        """Submit one automatic source or one authorized explicit note, never both.

        Returns:
            Whether this event represents a committed explicit request.
        """
        if not access.valid or not access.identity.can_capture(memory.config):
            memory.activity.mark("filtered")
            return False
        if COMMANDS.match(self.text) or EDIT.fullmatch(self.text):
            return False
        if not collectible(self.text) and not caption:
            memory.activity.mark("filtered")
            return False
        if self.platform == "aiocqhttp":
            memory.qq.observe(access.identity, self.sender_label, self.group_label)
            if self.group or "群" in self.text:
                memory.qq.warm(access.identity.adapter_id, access.identity.bot_id)
        link = await self.web.bind(memory.context) if self.web else None
        if (body := explicit_body(self.text)) is not None and collectible(self.text):
            await memory.note(
                access, body, key=self.source.key, at=self.source.at, link=link
            )
            return True
        await memory.capture(
            access,
            self.source.key,
            self.text,
            caption=caption,
            reply_to=self.reply,
            label=self.sender_label,
            mention=self.mention,
            provider=provider or self.provider,
            at=self.source.at,
            clock_known=self.source.clock_known,
            link=link,
        )
        return False


async def resolve(memory: Memory, event: Any, req: Any = None) -> Identity:
    """Resolve a command or tool from the authenticated host event."""
    return await Arrival.read(memory, event).identify(memory, req)


class Intake:
    """One bounded worker per instance. Never retain host events or media."""

    def __init__(self, memory: Memory) -> None:
        self.memory = memory
        self.accounts: dict[str, tuple[Any, str]] = {}
        self.pending: asyncio.Queue[tuple[Arrival, int]] = asyncio.Queue(maxsize=256)
        self.worker: asyncio.Task[None] | None = None

    def start(self) -> None:
        """Begin consumption after storage and dashboard registration succeed."""
        if not self.worker or self.worker.done():
            self.worker = asyncio.create_task(self._run(), name="yun-passive")

    async def stop(self) -> None:
        """Detach the filter first, then join the current worker on unload."""
        if self.worker:
            self.worker.cancel()
            await asyncio.gather(self.worker, return_exceptions=True)
            self.worker = None
        while not self.pending.empty():
            self.pending.get_nowait()
            self.pending.task_done()
        try:
            await self.memory.ledger.flush()
        except UnavailableTurn:
            # The writer has already logged the failure. Finish host teardown.
            pass

    def observe(self, event: Any, cfg: Any) -> None:
        """Snapshot a qualifying event without matching a host routing filter."""
        mem = self.memory
        raw = getattr(event.message_obj, "raw_message", None)
        if (
            event.get_platform_name() == "aiocqhttp"
            and isinstance(raw, Mapping)
            and raw.get("post_type") == "notice"
        ):
            # AstrBot assigns a fresh ID to the empty notice. Only its raw outer
            # envelope carries the original ID, including valid negative IDs.
            group = str(event.get_group_id() or "")
            user = str(event.get_sender_id() or "")
            bot = str(event.get_self_id() or "")
            adapter = str(event.get_platform_id() or "")
            kind = "GroupMessage" if group else "FriendMessage"
            session = event.get_session_id()
            if (
                raw.get("notice_type") == ("group_recall" if group else "friend_recall")
                and str(raw.get("group_id") or "") == group
                and str(raw.get("self_id")) == bot
                and str(raw.get("user_id")) == user
                and bot.isascii()
                and bot.isdecimal()
                and event.get_message_type().value == kind
                and session in ((group, f"{user}_{group}") if group else (user,))
                and str(event.unified_msg_origin) == f"{adapter}:{kind}:{session}"
                and not event.get_messages()
                and not event.get_message_str()
            ):
                address = onebot_address(
                    adapter, bot, group, user, str(raw.get("message_id"))
                )
                if address:
                    mem.ledger.withdraw(address)
            return
        # Confirmations require a new, plain private message actually seen
        # during dispatch. Keep a receipt, never retain the event or its text.
        if (
            mem.ready
            and mem.config["plugin_api_enabled"]
            and getattr(mem.context, "platform_manager", None) is not None
            and not event.get_group_id()
        ):
            adapter = event.get_platform_id()
            instance = mem.context.get_platform_inst(adapter)
            if instance is not None:
                bot = str(event.get_self_id() or "")
                self.accounts[adapter] = (instance, bot)
                if (
                    event.get_message_type().value == "FriendMessage"
                    and len(parts := event.get_messages()) == 1
                    and isinstance(parts[0], Plain)
                    and CONFIRM.fullmatch(parts[0].text.strip())
                    and event.message_obj.message_id
                ):
                    stamp(event).consent = digest(
                        id(event),
                        str(event.unified_msg_origin),
                        event.get_sender_id(),
                        bot,
                        parts[0].text.strip(),
                    )
        if (
            not mem.ready
            or not mem.config["auto_capture"]
            or not mem.config["full_capture"]
        ):
            return
        item = Arrival.read(mem, event, cfg)
        if (
            not item.text
            or COMMANDS.match(item.text)
            or not admitted(mem.config, item.user, item.group, capture_session=item.umo)
        ):
            mem.activity.mark("filtered")
            return
        safety = cfg.get("content_safety", {})
        keywords = safety.get("internal_keywords", {})
        if safety.get("baidu_aip", {}).get("enable") or (
            keywords.get("enable")
            and any(
                re.search(word, item.text)
                for word in keywords.get("extra_keywords", [])
            )
        ):
            # Remote moderation must remain under host control.
            mem.activity.mark("filtered")
            return
        if self.pending.qsize() >= mem.config["queue_limit"] or self.pending.full():
            mem.activity.mark("full")
            return
        self.pending.put_nowait((item, mem.intake_epoch))

    async def _run(self) -> None:
        mem = self.memory
        task = asyncio.current_task()
        while True:
            item, epoch = await self.pending.get()
            try:
                if (
                    epoch != mem.intake_epoch
                    or not mem.ready
                    or not mem.config["full_capture"]
                    or not collectible(item.text)
                ):
                    mem.activity.mark("filtered")
                    continue
                async with asyncio.timeout(10):
                    who = await item.identify(mem, passive=True)
                    if epoch != mem.intake_epoch or not mem.ready:
                        continue
                    access = await mem.access(who)
                    provider = item.provider
                    if (
                        not provider
                        and access.valid
                        and who.can_capture(mem.config)
                        and mem.config["use_llm"]
                        and not mem.config["extract_provider"]
                    ):
                        try:
                            provider = await mem.context.get_current_chat_provider_id(
                                item.umo
                            )
                        except (Exception, asyncio.CancelledError) as exc:
                            if isinstance(exc, asyncio.CancelledError) and (
                                task is None or task.cancelling()
                            ):
                                raise
                            provider = ""
                    await item.collect(mem, access, provider=provider)
            except ValueError:
                mem.activity.mark("filtered")
            except (Exception, asyncio.CancelledError) as exc:
                # A cancelled host lookup is not necessarily a worker shutdown.
                if isinstance(exc, asyncio.CancelledError) and (
                    task is None or task.cancelling()
                ):
                    raise
                mem.activity.mark("failed")
                mem.provider.warn("passive", exc)
            finally:
                self.pending.task_done()
