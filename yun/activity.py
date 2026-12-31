"""Report committed memory writes and completed retrievals through AstrBot."""

from collections import Counter, deque
from time import time
from typing import Literal

from astrbot.api import logger

from .records import Row, WriteCounts

_STAGES = {
    "意图识别": "intent",
    "本地检索": "local",
    "向量检索": "vector",
    "权限与融合": "fusion",
    "证据复核": "evidence",
    "重排序": "rerank",
    "模型校验": "verification",
    "联合选择": "selection",
}
_REJECTIONS = {
    "语义与其他候选区分度不足": "semantic_tie",
    "只有相关话题，未提供所问的值": "missing_value",
    "主题相关，未覆盖所问属性": "missing_attribute",
    "未覆盖关键线索": "missing_terms",
    "只有局部重合，证据不足": "partial_match",
    "缺少所问人物的依据": "missing_subject",
    "仅人物匹配，缺少所问事项的依据": "subject_only",
    "休眠记录缺少强语义或多项精确匹配": "dormant",
    "相关性不足": "weak",
    "超出预算": "budget",
    "现行事实冲突，暂不采用": "conflict",
    "未通过证据校验": "review",
    "已有覆盖更多线索的证据": "covered",
    "重复或同一版本链": "duplicate",
    "新增信息不足": "redundant",
}


class ActivityLog:
    """Keep verbosity local to this plugin, independent of the host logger threshold."""

    def __init__(self, level: str) -> None:
        self.level = level
        self.recent: deque[Row] = deque(maxlen=32)

    def mark(self, state: str) -> None:
        """Keep a bounded, in-memory trail containing only statuses and timestamps."""
        self.recent.appendleft({"state": state, "at": time()})
        self.debug("activity state=%s", state)

    def debug(self, message: str, *args: int | float | str) -> None:
        """Send intermediate steps to the plugin logger only at DEBUG."""
        if self.level != "关闭":
            logger.debug("YunJian " + message, *args)

    def write(
        self,
        source: Literal["automatic", "manual", "dashboard", "instant"],
        counts: WriteCounts,
    ) -> None:
        """Report only successfully committed operations, including consolidation."""
        total = counts.added + counts.revised + counts.merged
        if total:
            self.mark(source)
        if not total or self.level == "关闭":
            return
        if self.level == "详细":
            logger.info(
                "YunJian write source=%s applied=%d added=%d revised=%d merged=%d",
                source,
                total,
                counts.added,
                counts.revised,
                counts.merged,
            )
        else:
            logger.info("YunJian write source=%s applied=%d", source, total)

    def recall(
        self,
        source: Literal["chat", "command", "tool"],
        result: Row,
        *,
        injected: int = 0,
    ) -> None:
        """Log a search outcome after authorization, not a query or model response.

        Args:
            source: Calling path. Commands and tools do not append a chat part.
            result: Final authorized result, empty if a stale read was rejected.
            injected: Estimated tokens actually appended to the current chat request.
        """
        self.mark(
            "recalled" if result.get("selected") or result.get("role_hits") else "miss"
        )
        if self.level == "关闭":
            return
        if not result or (not result["budget"] and not result.get("miss_reason")):
            self.debug(
                "recall skipped reason=%s", "invalidated" if not result else "no_budget"
            )
            return
        selected = len(result["selected"])
        summary = f"YunJian recall source={source} hits={selected}"
        if result.get("role_hits"):
            summary += f" role_hits={result['role_hits']}"
        if source == "chat":
            summary += f" injected_est_tokens={injected}"
            if "mode" in result:
                semantic = sum("语义" in item["paths"] for item in result["selected"])
                summary += f" mode={result['mode']} semantic_hits={semantic}"
        if result.get("group_filter"):
            summary += " scope=group"
        if not selected and not result.get("role_hits") and result.get("miss_reason"):
            summary += f" reason={result['miss_reason']}"
        if result["degraded"]:
            summary += " degraded=true"
        if self.level == "详细":
            summary += (
                f" candidates={len(result['candidates'])} budget={result['budget']}"
                f" elapsed_ms={result['elapsed_ms']:.1f}"
                f" vector_candidates={len(result.get('paths', {}).get('语义', ()))}"
            )
            rejects = Counter(
                _REJECTIONS.get(c.get("reason", ""), "other")
                for c in result["candidates"]
                if not c.get("reason", "").endswith("命中")
            )
            if rejects:
                summary += " filtered=" + ",".join(
                    f"{k}:{n}" for k, n in rejects.most_common()
                )
        logger.info(summary)
        stages, cache = result["stages"], result["cache"]
        if len(stages) == 1 and not result["degraded"]:
            self.debug(
                "search stopped reason=%s",
                result.get("miss_reason", "no_visible_memory"),
            )
            return
        self.debug(
            "search cache_hits=%d/%d stages_ms %s",
            sum(bool(hit) for hit in cache.values()),
            len(cache),
            " ".join(
                f"{_STAGES[k]}={v:.1f}" for k, v in stages.items() if k in _STAGES
            ),
        )
