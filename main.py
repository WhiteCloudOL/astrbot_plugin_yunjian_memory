"""AstrBot registration and lifetime for YunJian Memory."""

import asyncio
import time
from typing import Any, ClassVar

from astrbot import __version__ as HOST_VERSION
from astrbot.api import AstrBotConfig, logger
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.provider import ProviderRequest
from astrbot.api.star import Context, Star, StarTools
from astrbot.core.star.filter.command import GreedyStr

from .yun import PLUGIN, chat
from .yun.commands import command
from .yun.intake import Intake, resolve
from .yun.service import Memory
from .yun.tools import tool
from .yun.web import Dashboard

# In 4.30.0–4.30.3 the after-send hook also ran when every send failed.
_NEEDS_DELIVERY_CHECK = HOST_VERSION.split("-")[0] in {
    "4.30.0",
    "4.30.1",
    "4.30.2",
    "4.30.3",
}


class PassiveFilter(filter.CustomFilter):
    """Observe dispatch before activation. Never match or interrupt another handler."""

    active: ClassVar[Intake | None] = None

    def filter(self, event: AstrMessageEvent, cfg: AstrBotConfig) -> bool:
        """A filter exception would cause AstrBot to send an error and stop the event."""
        receiver = self.active
        if receiver is not None:
            try:
                receiver.observe(event, cfg)
            except ValueError:
                receiver.memory.activity.mark("filtered")
            except Exception as exc:
                receiver.memory.activity.mark("failed")
                receiver.memory.provider.warn("passive-filter", exc)
        return False


class CommandsEnabled(filter.CustomFilter):
    """Run only after AstrBot matches the command or one of its aliases."""

    def filter(self, event: AstrMessageEvent, cfg: AstrBotConfig) -> bool:
        """Keep a disabled command out of permission replies and ordinary chat."""
        receiver = PassiveFilter.active
        if receiver is not None and receiver.memory.config["commands_enabled"]:
            return True
        # AstrBot 4.30 uses True to suppress the default LLM fallback.
        event.should_call_llm(True)
        return False


class YunJianMemory(Star):
    """本地长期记忆、证据追溯与主动回忆"""

    def __init__(self, context: Context, config: AstrBotConfig) -> None:
        super().__init__(context)
        self.memory = Memory(context, config, StarTools.get_data_dir(PLUGIN))
        self.dashboard = Dashboard(self.memory)
        self.intake = Intake(self.memory)

    async def initialize(self) -> None:
        """Initialize storage before publishing any endpoint."""
        await self.memory.open()
        try:
            self.dashboard.register()
            self.intake.start()
            PassiveFilter.active = self.intake
        except BaseException:
            self.dashboard.unregister()
            await self.memory.close()
            raise

    async def terminate(self) -> None:
        """Remove this instance's routes and join all scheduled work."""
        if PassiveFilter.active is self.intake:
            PassiveFilter.active = None
        await self.intake.stop()
        self.dashboard.unregister()
        await self.memory.close()
        logger.info("YunJian Memory stopped")

    async def query_memories(
        self,
        event: AstrMessageEvent,
        *,
        user_id: str | None = None,
        group_id: str | None = None,
        source_session_id: str | None = None,
        conversation_id: str | None = None,
        query: str = "",
        limit: int = 5,
    ) -> list[dict[str, Any]]:
        """Query summaries from another plugin using an authenticated host event.

        Args:
            event: Current AstrBot event, used for identity and persona resolution.
            user_id: Exact source account ID.
            group_id: Exact source group ID.
            source_session_id: Complete AstrBot source session identifier (UMO).
            conversation_id: Exact source conversation ID.
            query: Optional literal text to find in summaries.
            limit: Maximum number of results, from 1 to 20.

        Returns:
            Summaries matching all selectors and the caller's scope. Only the
            shared recall requester list is bypassed. No tool is registered.

        Raises:
            ValueError: Identity resolution fails or selectors are missing or invalid.
        """
        target = {
            key: value
            for key, value in (
                ("user_id", user_id),
                ("group_id", group_id),
                ("source_session_id", source_session_id),
                ("conversation_id", conversation_id),
            )
            if value is not None
        }
        who = await resolve(self.memory, event)
        return await self.memory.query_memories(who, target, query, limit)

    @filter.custom_filter(PassiveFilter, False, priority=100)
    async def observe_message(self, event: AstrMessageEvent) -> None:
        """保留被动观察入口，过滤器始终返回未匹配"""

    @filter.on_llm_request(priority=50)
    async def before_chat(self, event: AstrMessageEvent, req: ProviderRequest) -> None:
        """按需检索，仅为本轮添加临时证据"""
        try:
            budget = self.memory.config["chat_recall_ms"] / 1000
            deadline = time.perf_counter() + budget
            async with asyncio.timeout(budget):
                await chat.request(self.memory, event, req, deadline=deadline)
        except TimeoutError:
            self.memory.activity.mark("chat_timeout")
        except ValueError:
            self.memory.activity.mark("filtered")
        except Exception as exc:
            self.memory.provider.warn("request", exc)

    if _NEEDS_DELIVERY_CHECK:

        @filter.on_decorating_result(priority=-1000)
        async def watch_delivery(self, event: AstrMessageEvent) -> None:
            """只读记录旧版宿主在发送前的状态"""
            turn = event.get_extra(chat.TURN)
            if isinstance(turn, chat.Turn) and turn.reply_owner:
                # Never mutate the host flag. An earlier send on this event
                # makes a successful transition impossible to authenticate.
                turn.delivery_candidate = (
                    id(event.get_result())
                    if getattr(event, "_has_send_oper", None) is False
                    else None
                )

    @filter.after_message_sent(priority=100)
    async def after_sent(self, event: AstrMessageEvent) -> None:
        """仅在宿主确认发送后采集本轮自身回复"""
        try:
            if _NEEDS_DELIVERY_CHECK:
                turn = event.get_extra(chat.TURN)
                if not isinstance(turn, chat.Turn):
                    return
                expected, turn.delivery_candidate = turn.delivery_candidate, None
                if (
                    expected != id(event.get_result())
                    or getattr(event, "_has_send_oper", None) is not True
                ):
                    return
            await chat.sent(self.memory, event)
        except ValueError:
            self.memory.activity.mark("filtered")
        except Exception as exc:
            self.memory.provider.warn("sent", exc)

    @filter.permission_type(filter.PermissionType.ADMIN)
    @filter.custom_filter(CommandsEnabled, False)
    @filter.command("云笺", alias={"yj", "yunjian"})
    async def yunjian(self, event: AstrMessageEvent, line: GreedyStr):
        """仅限 AstrBot 管理员 · 发送 /云笺 帮助 查看记忆与维护命令"""
        event.stop_event()
        try:
            reply = await command(self.memory, event, str(line))
            if reply is None:
                return
        except ValueError as exc:
            reply = (
                str(exc)
                if str(exc) and "\u4e00" <= str(exc)[0] <= "\u9fff"
                else "请检查命令参数或身份配置"
            )
        except Exception as exc:
            self.memory.provider.warn("command", exc)
            reply = "云笺暂时不可用，请稍后重试或请管理员检查插件诊断"
        yield event.plain_result(reply)

    async def _call(
        self, event: AstrMessageEvent, action: str, *args: Any
    ) -> str | None:
        try:
            return await tool(self.memory, event, action, *args)
        except Exception as exc:
            self.memory.provider.warn("tool", exc)
            return None

    @filter.llm_tool(name="yunjian_search_memory")
    async def search_memory(
        self,
        event: AstrMessageEvent,
        query: str = "",
        current_speaker: bool = False,
        start: str = "",
        end: str = "",
        exclude_seen: bool = False,
        other_sessions: bool = False,
        group_id: str = "",
    ) -> str | None:
        """按需检索授权记忆摘要。问“还记得我吗”可只选当前发言者，不猜姓名

        Args:
            query(string): 只填话题，不拼入群号或发言者昵称。回顾发言时留空
            current_speaker(boolean): 仅查当前发言者本人
            start(string): 事件起点，含。ISO 日期或时间，可留空
            end(string): 事件终点，不含。ISO 日期或时间，可留空
            exclude_seen(boolean): 续查时排除本轮已看过的条目
            other_sessions(boolean): 仅查同人格下其他群聊或私聊共享的记忆，同一会话新开的对话仍属于当前会话
            group_id(string): 已知的来源群号，仅缩小可读范围。问本人在某群说了什么时配合 current_speaker=true
        """
        return await self._call(
            event,
            "search",
            query,
            "",
            current_speaker,
            start,
            end,
            exclude_seen,
            other_sessions,
            group_id,
        )

    @filter.llm_tool(name="yunjian_remember_memory")
    async def remember_memory(
        self, event: AstrMessageEvent, content: str
    ) -> str | None:
        """仅在用户本轮明确要求记住时保存原话

        Args:
            content(string): 用户要求记住的完整原文，去掉开头的记住请求
        """
        return await self._call(event, "remember", content)

    @filter.llm_tool(name="yunjian_update_memory")
    async def update_memory(
        self,
        event: AstrMessageEvent,
        reference: str,
        content: str,
    ) -> str | None:
        """仅按用户本轮的“把「旧内容」改成「新内容」”指令修订本人记忆

        Args:
            reference(string): 本轮检索已返回的记录编号
            content(string): 指令中的新内容原文
        """
        return await self._call(event, "update", content, reference)
