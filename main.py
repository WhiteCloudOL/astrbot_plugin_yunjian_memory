"""AstrBot registration and lifetime for YunJian Memory."""

import asyncio
from typing import Any

from astrbot.api import AstrBotConfig, logger
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.provider import LLMResponse, ProviderRequest
from astrbot.api.star import Context, Star, StarTools
from astrbot.core.star.filter.command import GreedyStr

from .yun import PLUGIN, chat
from .yun.commands import command
from .yun.config import recall_timeout
from .yun.service import Memory
from .yun.tools import tool
from .yun.web import Dashboard


class YunJianMemory(Star):
    """本地长期记忆、证据追溯与主动回忆。"""

    def __init__(self, context: Context, config: AstrBotConfig) -> None:
        super().__init__(context)
        self.memory = Memory(context, config, StarTools.get_data_dir(PLUGIN))
        self.dashboard = Dashboard(self.memory)

    async def initialize(self) -> None:
        """Initialize storage before publishing any endpoint."""
        await self.memory.open()
        try:
            self.dashboard.register()
        except BaseException:
            self.dashboard.unregister()
            await self.memory.close()
            raise

    async def terminate(self) -> None:
        """Remove this instance's routes and join all scheduled work."""
        self.dashboard.unregister()
        await self.memory.close()
        logger.info("YunJian Memory stopped")

    @filter.on_llm_request(priority=50)
    async def before_chat(self, event: AstrMessageEvent, req: ProviderRequest) -> None:
        """按需检索，仅为本轮添加临时证据。"""
        try:
            async with asyncio.timeout(recall_timeout(self.memory.config) + 1):
                await chat.request(self.memory, event, req)
        except Exception as exc:
            self.memory.provider.warn("request", exc)

    @filter.on_llm_response()
    async def after_chat(self, event: AstrMessageEvent, resp: LLMResponse) -> None:
        """记录宿主返回的用量，机器人回复不写入事实。"""
        try:
            await chat.response(self.memory, event, resp)
        except Exception as exc:
            self.memory.provider.warn("response", exc)

    @filter.command("云笺", alias={"yj", "yunjian"})
    async def yunjian(self, event: AstrMessageEvent, line: GreedyStr):
        """管理个人记忆，发送 /云笺 帮助 查看用法。"""
        event.stop_event()
        try:
            reply = await command(self.memory, event, str(line))
        except ValueError as exc:
            reply = (
                str(exc)
                if str(exc) and "\u4e00" <= str(exc)[0] <= "\u9fff"
                else "请检查命令参数或身份配置。"
            )
        except Exception as exc:
            self.memory.provider.warn("command", exc)
            reply = "云笺暂时不可用，请稍后重试或请管理员检查插件诊断。"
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
    async def search_memory(self, event: AstrMessageEvent, query: str) -> str | None:
        """按需检索本人的相关记忆，资料仅供参考，不重复查询。

        Args:
            query(string): 简短检索主题。
        """
        return await self._call(event, "search", query)

    @filter.llm_tool(name="yunjian_remember_memory")
    async def remember_memory(
        self, event: AstrMessageEvent, content: str
    ) -> str | None:
        """仅在用户本轮明确要求记住时保存原话。

        Args:
            content(string): 用户要求记住的完整原文，去掉开头的记住请求。
        """
        return await self._call(event, "remember", content)

    @filter.llm_tool(name="yunjian_update_memory")
    async def update_memory(
        self,
        event: AstrMessageEvent,
        reference: str,
        content: str,
    ) -> str | None:
        """仅按用户本轮的“把「旧内容」改成「新内容」”指令修订本人记忆。

        Args:
            reference(string): 本轮检索已返回的记录编号。
            content(string): 指令中的新内容原文。
        """
        return await self._call(event, "update", content, reference)

    @filter.llm_tool(name="yunjian_read_memory_evidence")
    async def read_memory_evidence(
        self, event: AstrMessageEvent, reference: str
    ) -> str | None:
        """用户要求原话时，读取本人私聊记忆的有限证据。

        Args:
            reference(string): 本轮检索已返回的记录编号。
        """
        return await self._call(event, "evidence", "", reference)
