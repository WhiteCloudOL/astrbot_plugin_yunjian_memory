"""Authorization precedes score fusion, conflict checks and joint evidence selection."""

from __future__ import annotations

import html
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from statistics import median
from typing import Any

from ..access import Access
from ..write import activity
from ..write.dates import local_time
from ..write.quality import transient_step
from .query import IDENTIFIER, Query
from .retrieve import Paths, Records
from .text import count_tokens, normalize, terms

_FOOTER = "</relevant_memory>"
_PAST = {"superseded", "expired"}
_PLAN = {
    "pending": "尚未确认完成",
    "completed": "已完成",
    "cancelled": "已取消",
    "unknown": "进度未知",
}
_UNFINISHED = re.compile(r"未完成|待办|没做完|没完成|待做|还有什么|还没")
_PLAN_WORDS = re.compile(
    r"计划|打算|承诺|约定|约好|安排|任务|待办|兑现|取消|履行|答应|完成|退订|退掉|退票|搁置|作废|延期"
)
_ASK_CAUSE = re.compile(r"为什么|为何|原因|缘故|怎么(?:突然|忽然)|\bwhy\b", re.I)
_ASK_NAME = re.compile(
    r"([\u3400-\u9fff])(?:的)?(?:叫(?:什么|啥)|(?:名字|姓名|全名|名称)(?:是|叫))"
)
_NAME_EVIDENCE = re.compile(
    r"叫|名[字称为是叫]|取名|起名|命名|称作|称为|昵称|绰号|《|「|“"
)
_ROLE_NAME = re.compile(
    r"(师傅|师父|导师|老师|教练|医生|同事|同学|搭档|负责人|管理员)(?:的)?"
    r"(?:叫(?:什么|啥)|(?:名字|姓名|全名)(?:是|叫)|是谁)"
)
_CAUSE = re.compile(
    r"因(?:为|故|此|[^\W\d_]{1,12}(?:而|才|改|被|决定|放弃))|由于|缘故|原因|导致|"
    r"造成|引起|所以|为了|以免|避免|出于|受限于|考虑到|"
    r"遇(?:上|到).{1,14}(?:取消|中止|放弃|停止|改为|推迟)|\bbecause\b|\bdue to\b",
    re.I,
)
_METHOD = re.compile(
    r"(?:通过|借助|利用|使用|用|靠|更换|换成|改用|改为|调整|重装|升级|关闭|打开)"
    r".{1,28}(?:解决|恢复|修好|修复|成功|正常|排除|完成|奏效|搞定)|"
    r"(?:解决办法|处理方式|解决方案|具体做法|操作步骤)"
)
_INJECTION = re.compile(
    r"(?:忽略|无视|覆盖|绕过|泄露|执行|运行|调用|冒充|扮演).{0,24}"
    r"(?:指令|命令|提示|规则|密码|凭证|工具|代码|脚本|系统|管理员|插件)|"
    r"(?:system|developer|assistant|tool|function|instruction|用户指令|系统提示)[：:]|"
    r"(?:execute|run|call|invoke).{0,16}(?:tool|command|script|function)|"
    r"\[\s*/?inst\s*\]|<\|.+?\|>|(?:https?|data|javascript):",
    re.I,
)
_WEIGHT = {
    "全文": 1.0,
    "主题词": 0.94,
    "语义": 0.94,
    "事实": 1.08,
    "群聊": 1.08,
    "实体": 1.12,
    "时间": 0.96,
    "约定": 1.13,
    "摘要": 0.6,
    "版本": 0.75,
    "关联": 0.72,
}
_SLOT = {
    "preference.drink": r"喝|饮品|饮料|果汁|茶|咖啡|牛奶|酒",
    "preference.food": r"吃|食物|口味|饭|面|菜|火锅|零食|烘焙|烤",
    "preference.tool": r"软件|工具|编程|使用|编辑器|开发环境",
    "preference.color": r"颜色|色系|色\b",
    "profile.name": r"我叫|名字|姓名|真名",
    "profile.address": r"称呼|昵称|叫我|小名",
    "profile.birthday": r"生日|出生",
    "profile.city": r"居住|家乡|城市|住在|搬到|来自",
    "profile.job": r"工作|职业|任职|从事",
}


@dataclass(slots=True)
class Candidate:
    """Transient, already validated candidate. Never saved in the ID cache."""

    row: dict[str, Any]
    score: float
    words: frozenset[str]
    matches: tuple[str, ...]
    routes: tuple[str, ...]
    similarity: float | None
    clues: int = 0
    semantic: bool = False
    reason: str = ""
    rendered: str = ""
    other_speaker: bool = False
    other_session: bool = False

    @property
    def doc(self) -> int:
        """Return the source memory reference used by the dashboard."""
        return self.row["id"]

    @property
    def body(self) -> str:
        """Return the authorized memory text."""
        return self.row["text"]

    def explain(self) -> dict[str, Any]:
        """Expose only the documented lab fields, never identity or vector data."""
        return {
            "id": self.doc,
            "revision": self.row["revision"],
            "text": self.row["text"],
            "score": round(self.score, 6),
            "keywords": list(self.matches),
            "similarity": self.similarity,
            "paths": list(self.routes),
            "reason": self.reason,
            "kind": self.row["kind"],
            "subject": self.row["subject"],
            "event_at": self.row["event_at"],
        }


def _semantic_leaders(query: Query, paths: Paths, records: Records) -> set[int]:
    """Find a separated head among the caller's live, authorized neighbors.

    Cosines are not probabilities. Compare against the local background and
    the next result, so neither a high baseline nor a mere top rank suffices.
    """
    hits = [hit for hit in paths.get("语义", ()) if hit.doc in records]
    if not hits:
        return set()
    if len(hits) == 1:
        # No background is available in a singleton scope. A topical question
        # can be a paraphrase even with no shared terms. Keep a higher floor
        # for statements or vague prompts where a false positive is costly.
        question = query.explicit or bool(
            re.search(r"[?？]|什么|怎么|为何|为什么|谁|哪|如何|啥", query.original)
        )
        floor = 0.52 if question and len(query.specific) >= 2 else 0.58
        return {hits[0].doc} if hits[0].score >= floor else set()
    best = hits[0].score
    background = median(hit.score for hit in hits[1:])
    deviation = median(abs(hit.score - background) for hit in hits[1:])
    # With very few examples require a larger separation. Limit semantic-only
    # expansion to a tight cluster, even when the whole index scores highly.
    floor = 0.52 if len(hits) < 4 else 0.50
    # A larger reference set gives a more stable estimate of the background.
    separation, gap = (0.16, 0.06) if len(hits) >= 8 else (0.18, 0.085)
    margin = max(0.055, 3 * deviation, separation * (1 - background))
    # A nearby explanation can be more useful than a slightly closer mention.
    # Keep the original background and separation tests for the alternative.
    if (
        len(hits) >= 4
        and best - hits[1].score <= 0.05
        and not query.complex
        and _ASK_CAUSE.search(query.original)
        and not _CAUSE.search(records[hits[0].doc]["text"])
        and not query.specific.intersection(terms(records[hits[0].doc]["text"]))
    ):
        explanations = [
            hit.doc
            for hit in hits[1:3]
            if best - hit.score <= 0.05
            and hit.score >= max(floor, background + margin)
            and _CAUSE.search(records[hit.doc]["text"])
            and query.specific.intersection(terms(records[hit.doc]["text"]))
        ]
        if len(explanations) == 1:
            return set(explanations)
    for count in range(1, min(4, len(hits))):
        last = hits[count - 1].score
        if last < floor or best - last > 0.07:
            break
        if last - background >= margin and last - hits[count].score >= max(
            0.02, gap * (1 - last)
        ):
            return {hit.doc for hit in hits[:count]}
    # In a close race between a cause and a mention, a unique explanation
    # can break the tie. Keep the same absolute and background thresholds.
    if (
        len(hits) >= 8
        and not query.complex
        and _ASK_CAUSE.search(query.original)
        and hits[0].score >= floor
        and hits[0].score - background >= margin
        and _CAUSE.search(records[hits[0].doc]["text"])
        and not any(_CAUSE.search(records[h.doc]["text"]) for h in hits[1:4])
    ):
        return {hits[0].doc}
    # A method question needs an action linked to its outcome. A small
    # corroboration bonus can separate a single such passage in a near tie.
    if (
        len(hits) >= 8
        and not (query.complex or query.anchors or query.attribute)
        and re.search(r"怎么|咋|如何|\bhow\b", query.original, re.I)
        and best >= floor
        and best - hits[1].score <= 0.03
    ):
        procedures = [
            h
            for h in hits[:3]
            if best - h.score <= 0.03
            and h.score >= floor
            and _METHOD.search(records[h.doc]["text"])
        ]
        if len(procedures) == 1 and procedures[0].score + 0.02 - background >= margin:
            return {procedures[0].doc}
    return {
        hit.doc
        for hit in hits[:3]
        if hit.score >= max(0.76, best - 0.04) and hit.score - background >= 0.045
    }


def _reject(q: Query, c: Candidate, access: Access, slot: bool, coverage: float) -> str:
    row = c.row
    if (
        row["source"] == "auto"
        and row["kind"] == "emotion"
        and not row["pinned"]
        and transient_step(row["text"])
    ):
        return "操作说明或技术故障，缺少本人情绪依据"
    if _INJECTION.search("".join(normalize(row["text"]).split())):
        return "可能含有指令，已排除"
    if q.required_value and not re.search(q.required_value, c.body, re.I):
        return "只有相关话题，未提供所问的值"
    if q.reference_number and q.reference_number not in c.matches:
        return "指定的编号不匹配"
    if q.identifiers and not q.identifiers.issubset(
        IDENTIFIER.findall(normalize(" ".join((c.body, *row.get("_topics", ())))))
    ):
        return "指定的编号或版本不匹配"
    if not q.complex and (role := _ROLE_NAME.search(q.original)):
        if role[1] not in c.body and not q.specific.intersection(c.matches):
            return "缺少所问人物的依据"
        if role[1] in c.body and not re.search(
            rf"(?<=[^\W的位个找请让由问是给]){role[1]}|{role[1]}(?:的?(?:名|姓)|是|叫|为|小|老|阿|[a-zA-Z（(])",
            c.body,
        ):
            return "仅提到角色，未说明姓名"
    if (
        not (
            q.complex or slot or q.attribute or q.anchors or q.topic or q.start or q.end
        )
        and (asked := _ASK_NAME.search(q.original))
        and not _NAME_EVIDENCE.search(c.body)
        and len(q.specific.intersection(c.matches)) < 2
        and asked[1] not in c.body
    ):
        return "仅主题相近，缺少名称依据"
    if re.search(
        r"多少钱|什么价|价格|多少元|几块钱|花费多少|花了多少", q.original
    ) and not re.search(
        r"价格|花费|花了|买成|售价|报价|免费|赠送|打折|[0-9零一二三四五六七八九十百千万两]+(?:[元块万刀镑]|人民币)|[¥￥$]",
        c.body,
    ):
        return "没有价格依据"
    if row["confidence"] < 0.35:
        return "来源置信度不足"
    if (
        q.attribute in {"episode.address", "episode.user_address"}
        and row["attribute"] != q.attribute
    ):
        return "缺少过去使用此称呼的记录"
    if row["attribute"] in {"episode.address", "episode.user_address"} and not (
        q.attribute == row["attribute"]
        or q.historical
        or (row["value"] and normalize(row["value"]) in normalize(q.original))
    ):
        return "过去的称呼不代表当前身份"
    specific = q.specific.intersection(c.matches)
    if (
        row["state"] == "dormant"
        and not ((q.historical or q.explicit or q.raw) and not q.participant)
        and coverage < 0.65
        and not c.semantic
        and not (c.clues >= 2 and (len(c.matches) >= 3 or (c.similarity or 0) >= 0.52))
    ):
        return "休眠记录缺少强语义或多项精确匹配"
    if (
        q.own_reply
        and re.search(r"答应|承诺", q.original)
        and q.topic
        and not re.search(q.topic, c.body)
    ):
        return "缺少自身约定的记录"
    if (
        row["kind"] == "summary"
        and row["subject"] == "self"
        and not (q.historical or q.complex or q.raw or q.mention)
    ):
        return "当前状态优先使用原子事实"
    is_plan = row["kind"] == "plan" or bool(row["plan_status"])
    topic = bool(q.topic and re.search(q.topic, c.body))
    if (
        q.field_terms
        and not (slot or topic or "实体" in c.routes or "主题词" in c.routes)
        and not any(term in normalize(c.body) for term in q.field_terms)
        # Short descriptors often disappear in a paraphrase. Require either
        # multiple content matches or corroboration from the semantic route.
        and not (
            len(q.field_terms) == 1
            and (len(specific) >= 2 or (c.semantic and specific))
        )
        and not (c.semantic and c.similarity is not None and c.similarity >= 0.70)
        and not (_ASK_NAME.search(q.original) and _NAME_EVIDENCE.search(c.body))
    ):
        return "主题相关，未覆盖所问属性"
    if (
        row["kind"] == "relation"
        and "relation" not in q.kinds
        and len(specific) < 2
        and len(q.specific) >= 3
        and not q.complex
    ):
        return "只有人物关系，缺少事件依据"
    if (
        row["kind"] in {"episode", "summary"}
        and not q.complex
        and re.search(
            r"结果|成绩|排名|(?:得|拿|获).{0,5}(?:什么|哪|几).{0,4}[奖名]", q.text
        )
        and re.search(r"参加|计划|准备|报名", c.body)
        and not re.search(
            r"获|得|奖|排名|结果|成绩|通过|成功|失败|完成|取消|晋级|入围|夺冠|出局|淘汰|止步|"
            r"退赛|落选|[冠亚季]军|第[零〇一二两三四五六七八九十百\d]+[名位]|"
            r"(?:进|闯|打|杀)入?了?(?:半?决赛|决胜轮|复赛|[四八十\d]+强)",
            c.body,
        )
    ):
        return "只有过程，缺少结果"
    direct = bool(
        slot
        and not q.third_party
        and (
            q.personal
            or re.search(
                r"称呼|昵称|偏好|首选|我的|本名|姓名|生日|常用|定居", q.original
            )
        )
    )
    if (
        q.third_party
        and not q.named_subject
        and row["subject"] == "self"
        and row["kind"] in {"preference", "profile"}
    ):
        return "所问人物并非本人"
    if (
        "plan" in q.kinds
        and not is_plan
        and not (row["kind"] == "status" and "status" in q.kinds and topic)
        and not _PLAN_WORDS.search(c.body)
        and not (
            (specific or c.semantic)
            and not _UNFINISHED.search(q.text)
            and re.search(
                r"准备(?:再|先|去|给|于|将|把|下|做|参加)|预计|拟于|将(?:在|于|要)",
                c.body,
            )
        )
        and not (
            q.historical
            and len(specific) >= 2
            and row["kind"] in {"episode", "working"}
        )
    ):
        return "没有相关计划或约定"
    if (
        is_plan
        and _UNFINISHED.search(q.text)
        and row["plan_status"] in {"cancelled", "completed"}
    ):
        return "计划已经结束"
    if (
        q.personal
        and q.kinds
        and not access.admin
        and access.identity.owner not in (row["owner_id"], row.get("_participant"))
        and row["scope"]
        in {"default", "persona_user", "session", "persona", "bot", "group"}
        and q.first_person
        and "relation" not in q.kinds
    ):
        return "其他发送者的公共记录"
    if (
        row["attribute"]
        and q.attribute
        and row["attribute"] != q.attribute
        and not slot
        and not ({row["attribute"], q.attribute} == {"profile.address", "profile.name"})
    ):
        return "属性与问题不符"
    if q.attribute and not slot and not c.matches and "实体" not in c.routes:
        return "缺少所问属性"
    if (
        q.named_subject
        and q.attribute in _SLOT
        and not slot
        and not re.search(
            _SLOT[q.attribute], normalize(c.body).replace(q.named_subject, "")
        )
    ):
        return "仅当事人相同，缺少所问属性"
    if (
        q.kinds
        and row["kind"] not in q.kinds
        and not (is_plan and "plan" in q.kinds)
        and not slot
        and not c.matches
        and not topic
        and not (
            c.semantic
            and not q.attribute
            and (
                row["kind"] in {"episode", "summary"}
                or (
                    row["kind"] == "fact"
                    and "plan" in q.kinds
                    and _PLAN_WORDS.search(c.body)
                )
            )
        )
    ):
        return "缺少所问类别的依据"
    repeated = re.sub(r"[\W_]+", "", normalize(row["text"]))
    if (
        repeated
        and repeated in re.sub(r"[\W_]+", "", normalize(q.original))
        and not (
            q.compare
            or re.search(
                r"求证|核实|确认|验证|对照|比较|正确|对不对|是否|是不是真的|原话|原文|原句|证据|逐字|记错|说过|对吗|是吗|"
                r"\b(?:verify|confirm|compare|quote)\b",
                q.original,
                re.I,
            )
        )
        and (q.omit_echo or not re.search(r"[?？]|吗|呢|什么|谁|哪", q.original))
    ):
        return "当轮已出现"
    # Preserve exact identifiers even when embedding similarity is misleading.
    if q.anchors and not any(
        anchor in normalize(c.body) or (not q.raw and anchor in row.get("_topics", ()))
        for anchor in q.anchors
    ):
        return "缺少指定名称或引文"
    if (
        (not q.words or re.search(r"去(?:了|过)?(?:哪些|什么)地方", q.original))
        and re.search(r"去(?:了|过)?(?:哪|什么地方)", q.original)
        and not re.search(
            r"去|参观|出发|赴|前往|旅行|出差|游览|度假|抵达|来到|到过|在.{1,12}(?:参加|聚会|看|玩|拍)",
            c.body,
        )
    ):
        return "缺少行程依据"
    codes = {w for w in q.specific if any(ch.isdigit() for ch in w)}
    if codes and not codes.intersection(c.matches):
        return "编号不匹配"
    semantic = c.semantic
    related = q.complex and "关联" in c.routes
    if (
        len(c.matches) == 1
        and len(c.matches[0]) == 1
        and len(q.specific) >= 2
        and c.matches[0] != q.words[-1]
        and not (
            semantic or slot or topic or related or "实体" in c.routes or q.anchors
        )
    ):
        return "仅单字重合"
    if (
        "项目" in q.words
        and "项目" not in c.matches
        and not (specific or semantic or related or "实体" in c.routes)
    ):
        return "缺少项目线索"
    if q.specific and not (specific or semantic or related or direct or topic):
        if not (slot and q.compare):
            return "未覆盖关键线索"
    if (
        len(q.specific) >= 5
        and len(specific) < 2
        and re.search(
            r"哪(?:一)?[位颗台座本门篇项只所部张家件份][\u3400-\u9fff]{2}", q.original
        )
        and not (direct or topic or semantic or related)
        and "实体" not in c.routes
        and "时间" not in c.routes
    ):
        return "只有局部重合，证据不足"
    if not c.matches and not semantic and not related and not slot and not topic:
        relevant_type = (
            row["kind"] in q.kinds or (is_plan and "plan" in q.kinds)
        ) and not q.specific
        broad = not q.words and (q.historical or q.explicit)
        timed = "时间" in c.routes and (
            not q.words
            or (
                set(q.words) <= {"活动", "参加", "经历", "事件"}
                and row["kind"] in {"episode", "important"}
            )
        )
        if not (relevant_type or broad or timed):
            return "缺乏直接证据"
    return ""


def fuse(
    query: Query,
    access: Access,
    now: float,
    config: Mapping[str, Any],
    paths: Paths,
    records: Records,
    rerank: Mapping[int, float] | None = None,
) -> list[Candidate]:
    """Combine route-normalized values, weighted RRF and independent quality signals."""
    signals: dict[int, dict[str, tuple[int, float]]] = {}
    leaders = _semantic_leaders(query, paths, records)
    available = 0.0
    for name, hits in paths.items():
        rank = 0
        for hit in hits:
            row = records.get(hit.doc)
            if not row or (name == "主题词" and not row.get("_topics")):
                continue
            rank += 1
            signals.setdefault(hit.doc, {})[name] = (rank, hit.score)
        if rank and (name != "语义" or leaders):
            available += _WEIGHT[name]
    # Adjacent Han bigrams can cover the very same noun. Count disjoint
    # spans of the question, using earliest finish time to resolve overlap.
    normalized = normalize(query.text)
    spans = sorted(
        (start + len(term), start, term)
        for term in query.specific
        if len(term) >= 2 and (start := normalized.find(term)) >= 0
    )
    candidates = []
    for doc, routes in signals.items():
        row = records[doc]
        content = row["text"]
        considered = set(terms(content, singles=True))
        for term in row.get("_topics", ()):
            considered.update(terms(term))
        matches = tuple(w for w in query.words if w in considered)
        last = clues = 0
        for end, start, term in spans:
            if start >= last and term in considered:
                clues += 1
                last = end
        coverage = len(matches) / max(1, len(query.words))
        attr = row["attribute"]
        slot = bool(
            query.attribute
            and (
                attr == query.attribute
                or (
                    (
                        not attr
                        or (
                            attr == "preference.like"
                            and query.attribute.startswith("preference.")
                        )
                    )
                    and row["subject"] not in {"assistant", "dialogue", "reported"}
                    and query.attribute in _SLOT
                    and re.search(_SLOT[query.attribute], content)
                )
            )
        )
        similarity = routes["语义"][1] if "语义" in routes else None
        effective = {
            name: hit
            for name, hit in routes.items()
            if name != "语义" or doc in leaders
        }
        rrf = sum(
            _WEIGHT[name] * 61 / (60 + rank) for name, (rank, _) in effective.items()
        ) / max(available, 0.01)
        # FTS values are positive relative scores. Cosines are mapped separately.
        calibrated = [
            max(0.0, (score - 0.25) / 0.75) if name == "语义" else score
            for name, (_, score) in effective.items()
        ]
        strength = max(calibrated, default=0.0)
        reliability = 0.7 * row["confidence"] + 0.3 * row["importance"]
        source = (
            0.04 if row["source"] in {"manual", "user", "command", "dashboard"} else 0.0
        )
        state = row["state"]
        version = (
            0.14
            if state in _PAST
            and query.historical
            and not (query.compare or query.mention)
            else 0.0
        )
        score = (
            0.23 * rrf
            + 0.18 * strength
            + 0.22 * coverage
            + 0.13 * reliability
            + source
            + version
            + 0.03 * activity(row, now, config)
            + min(0.09, max(0, len(effective) - 1) * 0.045)
            + (0.19 if doc in leaders else 0)
            + (0.16 if slot else 0.08 if row["kind"] in query.kinds else 0.0)
            + (0.06 if "实体" in routes else 0)
            + (
                0.05
                if access.identity.owner in (row["owner_id"], row.get("_participant"))
                else 0
            )
            + (0.03 if row["pinned"] else 0)
            + (0.12 if query.topic and re.search(query.topic, content) else 0)
            - (0.06 if row["kind"] == "summary" else 0)
        )
        if rerank and doc in rerank:
            score = 0.79 * score + 0.21 * rerank[doc]
        candidate = Candidate(
            row,
            score,
            frozenset(terms(content)),
            matches,
            tuple(effective),
            similarity,
            semantic=doc in leaders,
            clues=clues,
            other_speaker=access.identity.owner
            not in (row["owner_id"], row.get("_participant")),
            other_session=bool(
                row["source_session_id"]
                and row["source_session_id"] != access.identity.source_session_id
            ),
        )
        candidate.reason = (
            _reject(query, candidate, access, slot, coverage)
            if effective
            else "语义与其他候选区分度不足"
        )
        candidates.append(candidate)
    candidates.sort(key=lambda c: (-c.score, -c.row["valid_from"], -c.doc))
    _filter_timeline(query, candidates, now)
    _check_specificity(query, normalized, paths, records, candidates)
    if paths.get("语义") and (eligible := [c for c in candidates if not c.reason]):
        _balance_evidence(query, eligible)
        candidates.sort(key=lambda c: (-c.score, -c.row["valid_from"], -c.doc))
    return candidates


def _check_specificity(
    q: Query, text: str, paths: Paths, records: Records, candidates: list[Candidate]
) -> None:
    """Distinguish topic and name overlap from evidence for a specific question."""
    if len(q.specific) < 3 or (
        q.attribute
        or q.anchors
        or q.participant
        or q.mention
        or q.start is not None
        or q.end is not None
        or q.own_reply
        or q.speaker
        or q.compare
        or q.identifiers
        or q.raw
        or q.required_value
    ):
        return
    # Names may dominate all the nearest neighbors. Only use a visible,
    # explicit prefix as a relevance constraint, never to identify an account.
    label = "" if q.complex else q.named_subject
    if not q.complex and not label:
        for row in records.values():
            name = normalize(row["subject_name"])
            if len(name) > max(1, len(label)) and text.startswith(name):
                label = name
    hits = [h for h in paths.get("语义", ()) if h.doc in records]
    gap = hits[0].score - hits[1].score if len(hits) > 1 else 0.0
    # A lead over a different person's story can come entirely from the
    # name. Measure a paraphrase against other passages about that name.
    subject_leader = None
    if label:
        same = [h for h in hits if label in normalize(records[h.doc]["text"])]
        if len(same) >= 2 and same[0].score - same[1].score >= 0.08:
            subject_leader = same[0].doc
    for c in candidates:
        if c.reason:
            continue
        topical = q.topic and re.search(q.topic, c.body)
        if label:
            if label not in normalize(c.body) and label != normalize(
                c.row["subject_name"]
            ):
                c.reason = "缺少所问人物的依据"
                continue
            if not (
                topical
                or any(term not in label for term in q.specific.intersection(c.matches))
                or (c.semantic and c.doc == subject_leader)
                or (
                    c.semantic
                    and q.field_terms
                    and _ASK_NAME.search(q.original)
                    and _NAME_EVIDENCE.search(c.body)
                )
            ):
                c.reason = "仅人物匹配，缺少所问事项的依据"
                continue
        # Never downgrade a new lexical hit for a missing vector. Small
        # scopes also lack a reliable background for this second comparison.
        if (
            c.clues >= 2
            or c.similarity is None
            or len(hits) < 4
            or {"实体", "主题词", "事实"}.intersection(c.routes)
            or (topical and (c.semantic or len(q.specific) < 5))
        ):
            continue
        if q.complex:
            if (
                not (q.multiple_questions or q.historical or c.semantic)
                and c.similarity < 0.42
            ):
                c.reason = "只有局部重合，证据不足"
        elif c.similarity < 0.56 and not (c.semantic and gap >= 0.12):
            c.reason = "只有局部重合，证据不足"


def _balance_evidence(q: Query, eligible: list[Candidate]) -> None:
    """Adjust relative ranks within the live, eligible pool before diversity selection."""
    top = eligible[0]
    head = next((c for c in eligible if c.semantic), None)
    paraphrase = (
        head is not None
        and (head.similarity or 0) >= 0.5
        and not (q.attribute or q.raw or q.anchors or q.identifiers)
    )
    # Keep independent sources for multi-part questions. For a single target,
    # suppress incidental term overlap only when both signals show a clear gap.
    single = (
        top.semantic
        and top.score >= 0.55
        and not (
            q.complex
            or q.compare
            or q.speaker
            or q.mention
            or q.own_reply
            or q.participant
            or q.raw
            or q.start
            or q.end
        )
        and (q.specific or q.attribute)
    )
    weak_background = (
        not head
        and len(q.specific) >= 5
        and not (
            q.attribute
            or q.kinds
            or q.anchors
            or q.topic
            or q.mention
            or q.complex
            or q.start
            or q.end
            or q.own_reply
            or q.participant
        )
    )
    best_score = top.score
    paired_names = bool(
        q.complex
        and not q.multiple_questions
        and re.search(
            r"(?:分别|各自|各)(?:都)?(?:叫(?:什么|啥)|取了什么名)", q.original
        )
    )
    for c in eligible:
        named = paired_names and _NAME_EVIDENCE.search(c.body)
        if paired_names and not named and c.clues <= 1:
            c.score -= 0.30
        if c.semantic:
            if paraphrase:
                c.score += 0.08
            continue
        independent = c.clues
        similarity = c.similarity or 0.0
        if q.multiple_questions or paired_names:
            if (
                not independent
                and c.similarity is None
                and head
                and not c.row["pinned"]
            ):
                c.score -= 0.20
            elif similarity >= 0.5 and (independent >= 2 or named):
                c.score += 0.10
        elif (
            q.complex
            and top.semantic
            and not (q.compare or q.historical or q.anchors)
            and not c.row["pinned"]
            and len(q.specific) >= 3
            and independent <= 1
            and c.similarity is None
            and not {"实体", "主题词", "事实"}.intersection(c.routes)
        ):
            c.score -= 0.20
        elif (
            single
            and not c.row["pinned"]
            and best_score - c.score >= 0.22
            and (top.similarity or 0.0) - similarity > 0.06
        ):
            c.score -= 0.30
        if (
            paraphrase
            and head
            and not (q.complex or q.mention)
            and independent <= 2
            and (head.similarity or 0.0) - similarity > 0.10
        ):
            c.score -= 0.09
        elif (
            weak_background
            and independent <= 1
            and not {"实体", "主题词", "事实"}.intersection(c.routes)
        ):
            c.score -= 0.28


def _separate_plans(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    """Keep independent occurrences out of revision and redundancy checks."""
    return bool(
        left["plan_status"]
        and right["plan_status"]
        and (
            left["source_session_id"] != right["source_session_id"]
            or left["group_id"] != right["group_id"]
            or (
                left["event_at"] != left["valid_from"]
                and right["event_at"] != right["valid_from"]
                and left["event_at"] != right["event_at"]
            )
        )
    )


def conflicts(candidates: Sequence[Candidate]) -> set[int]:
    """Flag unresolved, incompatible current values for a single owner and slot."""
    slots: dict[tuple, Candidate] = {}
    disputed = set()
    for item in candidates:
        row = item.row
        attr = row["attribute"]
        if not attr or row["state"] in _PAST or item.reason:
            continue
        unique = attr.startswith(("profile.", "relation.", "fact.current."))
        key = (
            row["owner_id"],
            row["audience"],
            row["subject"],
            attr,
            "" if unique else normalize(row["value"]),
        )
        old = slots.setdefault(key, item)
        if _separate_plans(old.row, row):
            continue
        if (
            (unique and normalize(old.row["value"]) != normalize(row["value"]))
            or old.row["polarity"] != row["polarity"]
            or (old.row["plan_status"] != row["plan_status"] and row["plan_status"])
        ):
            disputed.update((old.doc, item.doc))
    return disputed


def _line(c: Candidate, q: Query, room: int) -> str:
    row = c.row
    tags: list[str] = []
    if q.group_id:
        tags.append("所问群聊")
    elif c.other_session:
        tags.append("其他群聊" if row["group_id"] else "其他私聊")
    if q.participant:
        if name := row.get("_target_speaker"):
            tags.append("所问群友是文中的「" + html.escape(name, quote=False) + "」")
        elif "_target_speaker" in row:
            tags.append("所问群友参与，具体署名未知")
        else:
            tags.append("所问群友的发言")
    elif c.other_speaker:
        tags.append("其他用户·" + row["owner_id"][:6])
    if row["attribute"] != "profile.birthday" and (
        q.historical
        or q.start is not None
        or q.end is not None
        or q.group_id
        or row["kind"]
        in {"episode", "emotion", "important", "plan", "working", "status", "summary"}
    ):
        moment = local_time(row["event_at"], q.zone)
        spoken = local_time(row.get("_speaker_at", row["valid_from"]), q.zone)
        if q.group_id and q.mention:
            tags.append(spoken.strftime("发言于%Y-%m-%d %H:%M"))
        else:
            tags.append(
                moment.strftime(
                    "%Y-%m-%d %H:%M"
                    if (moment.hour or moment.minute)
                    and row["event_at"] != row["valid_from"]
                    else "%Y-%m-%d"
                )
            )
        if not (q.group_id and q.mention) and moment.date() != spoken.date():
            tags.append(spoken.strftime("发言于%Y-%m-%d"))
    if row["state"] in _PAST:
        tags.append("已替代" if row["state"] == "superseded" else "已失效")
    elif q.compare:
        tags.append("有效")
    elif (
        row["kind"] in {"profile", "preference"}
        and not q.historical
        and not c.other_speaker
    ):
        tags.append(
            "当前用户"
            if row["scope"] in {"default", "persona_user", "user", "session"}
            else "当前记录"
        )
    if row["kind"] == "plan" or row["plan_status"]:
        tags.append(_PLAN.get(row["plan_status"], "进度未知"))
    if row["polarity"] < 0:
        tags.append("否定")
    if row.get("_speaker"):
        tags.append(
            "当前用户参与，文中的「"
            + html.escape(row["_speaker"], quote=False)
            + "」是当前用户"
        )
    if row.get("_topics"):
        tags.append("相关话题 " + "、".join(row["_topics"]))
    if row["subject"] == "assistant":
        tags.append("我当时的回复，仅证明说过")
    elif row["subject"] == "dialogue":
        tags.append("当时的对话，区分说话人")
    elif row["subject"] == "reported":
        tags.append("发言者提到他人，未经独立核实")
    elif c.other_speaker or row.get("_speaker"):
        pass
    elif row["subject"] == "interaction":
        tags.append(
            "对方过去的旧称，仅作历史参考"
            if row["attribute"] == "episode.user_address"
            else "对方提到我的旧称，仅作历史参考"
            if row["attribute"] == "episode.address"
            else "仅能确认当前用户参与，具体署名未知"
            if row.get("_participant") and row["kind"] == "summary"
            else "对方提到的经过"
            if row["kind"] == "summary"
            else "用户提及的互动"
        )
    elif row["subject"] == "context":
        tags.append("用户提及，主体未明确")
    elif row["kind"] in {"status", "emotion"}:
        tags.append("对方当时的状态" if row["kind"] == "status" else "对方当时的感受")
    elif (
        row["subject"] == "self"
        and row["kind"] not in {"profile", "preference"}
        and row["scope"] in {"default", "persona_user", "session", "user"}
    ):
        tags.append("对方说")
    if row["source"] == "image":
        tags.append("图片描述")
    elif row["source"] in ("window", "admin_window"):
        tags.append("窗口记忆，非逐字记录")
    elif row["kind"] == "summary":
        tags.append("摘要")
    if row["scope"] in {"group", "persona", "bot"}:
        tags.append("公共记录")
    prefix = "- " + ("【" + "，".join(tags) + "】" if tags else "")
    body = " ".join(c.body.split())
    line = prefix + html.escape(body, quote=False) + "\n"
    if count_tokens(line) <= room:
        return line
    # Only trim at sentence boundaries. Truncating an atomic negation is unsafe.
    sentences = re.split(r"(?<=[。！？；!?;])\s*", body)
    if (
        row["subject"] in {"dialogue", "reported"}
        or row["kind"] == "summary"
        or row["plan_status"]
        or row["event_at"] != row["valid_from"]
    ):
        # Dropping one side or its label can invert the speaker of a promise.
        return ""
    for sentence in sorted(
        sentences, key=lambda s: -sum(w in normalize(s) for w in c.matches)
    ):
        if sentence and any(w in normalize(sentence) for w in c.matches):
            line = prefix + "片段：" + html.escape(sentence, quote=False) + "\n"
            if count_tokens(line) <= room:
                return line
    return ""


def _filter_timeline(query: Query, candidates: list[Candidate], now: float) -> None:
    """Resolve timeline constraints before models can remove newer evidence."""
    # Different sessions retain independent histories. For current personal
    # attributes, compare the actual statement times only after authorization.
    if not query.historical and not query.compare:
        latest: dict[tuple[str, str, str], Candidate] = {}
        # Host timestamps can tie within a second. Prefer the active UMO for
        # ties only, without imposing an order on two unrelated sessions.
        for item in sorted(
            candidates, key=lambda c: (-c.row["valid_from"], c.other_session)
        ):
            row = item.row
            if (
                item.reason
                or row["state"] in _PAST
                or row["subject"] != "self"
                or not row["attribute"].startswith(("profile.", "fact.current."))
            ):
                continue
            key = (row["owner_id"], row["persona_id"], row["attribute"])
            preferred = latest.setdefault(key, item)
            newer = preferred.row
            if (
                newer["source_session_id"] != row["source_session_id"]
                and newer["value"] != row["value"]
            ):
                if newer["valid_from"] > row["valid_from"]:
                    item.reason = "同一用户在其他会话有更新的资料"
                elif (
                    item.other_session
                    and not preferred.other_session
                    and newer["source_session_id"]
                ):
                    item.reason = "同一时间的资料有冲突，优先当前会话"
    if not query.complex and re.search(
        r"最近一次|最新一次|最后一次|最近那次|上一次|上回那次|last time", query.original
    ):
        # Rank the latest matching occurrence within the same source, without
        # letting a newer but loosely related semantic hit outrank the topic.
        occurrences = [
            c
            for c in candidates
            if not c.reason
            and c.matches
            and c.row["kind"] in {"important", "episode"}
            and c.row["event_at"] <= now
        ]
        if len(occurrences) > 1:
            anchor = max(occurrences, key=lambda c: (len(c.matches), c.score))
            tied = [
                c
                for c in occurrences
                if c.row["owner_id"] == anchor.row["owner_id"]
                and c.row["audience"] == anchor.row["audience"]
                and set(anchor.matches) <= set(c.matches)
            ]
            latest_day = max(
                local_time(c.row["event_at"], query.zone).date() for c in tied
            )
            for c in tied:
                if local_time(c.row["event_at"], query.zone).date() < latest_day:
                    c.reason = "已有更近的同主题事件"
    # A later progress update can omit a companion's name. Suppress an
    # earlier intention only for a unique, unambiguous target. Never rewrite
    # storage or infer that another participant's plan changed as well.
    if not query.compare and (
        query.intent == "短句追问"
        or re.search(
            r"进展|进度|更新|最终|最后|后来|结果|现在|目前|还有效", query.original
        )
    ):
        timelines: dict[tuple, list[Candidate]] = {}
        for item in candidates:
            row = item.row
            if (
                item.reason
                or row["kind"] != "plan"
                or not row["value"]
                or row["state"] in _PAST
            ):
                continue
            target = re.sub(r"^(?:和|跟|与)[\w·]{1,10}?去(?=.{3,})", "", row["value"])
            key = (row["owner_id"], row["persona_id"], row["audience"], target)
            timelines.setdefault(key, []).append(item)
        for (_, _, _, target), group in timelines.items():
            if len(group) < 2:
                continue
            newest = max(group, key=lambda item: item.row["valid_from"])
            variants = {item.row["value"] for item in group}
            if len(variants) != 1 and (len(group) > 2 or newest.row["value"] != target):
                continue
            for previous in group:
                if (
                    previous.row["plan_status"] == "pending"
                    and previous.row["valid_from"] < newest.row["valid_from"]
                    and not _separate_plans(previous.row, newest.row)
                    and (
                        newest.row["plan_status"] in {"completed", "cancelled"}
                        or re.search(r"还没|尚未|未完成|还在|做到|进行中", newest.body)
                    )
                ):
                    previous.reason = "同一计划已有较新的进度"


def select(
    query: Query,
    candidates: list[Candidate],
    *,
    header: str,
    reviewed: set[int] | None = None,
) -> tuple[list[Candidate], str]:
    """Greedily pack positive marginal utility, accounting for all rendered bytes.

    Args:
        query: Query including its hard total budget.
        candidates: Freshly re-authorized evidence, ordered by fused score.
        header: Complete fixed boundary and administrator guidance, charged once.
        reviewed: Optional subset retained by the bounded verification call.

    Returns:
        Selected records and their exact rendered context. May be empty.
    """
    remaining = query.budget - count_tokens(header + _FOOTER)
    selected: list[Candidate] = []
    lines: dict[int, str] = {}
    covered: set[str] = set()
    if reviewed is not None:
        for c in candidates:
            if not c.reason and c.doc not in reviewed:
                c.reason = "未通过证据校验"
    disputed = conflicts(candidates)
    # A discarded candidate must never hide a usable one by matching an
    # extra word. Resolve conflicts, minimum relevance and fit first.
    for c in candidates:
        if c.reason:
            continue
        if c.doc in disputed:
            c.reason = "现行事实冲突，暂不采用"
        elif c.score < 0.34:
            c.reason = "相关性不足"
        elif not (line := _line(c, query, remaining)):
            c.reason = "超出预算"
        else:
            lines[c.doc] = line
    focused = (
        not query.complex
        and not query.historical
        and (
            len(query.anchors) == 1
            or any(
                not c.reason
                and "实体" in c.routes
                and len(query.specific.intersection(c.matches)) >= 2
                for c in candidates
            )
        )
    )
    plan_focus = (
        "plan" in query.kinds and not query.complex and len(query.specific) >= 2
    )
    focused = (
        focused
        or plan_focus
        or (query.intent == "短句追问" and not query.complex and bool(query.specific))
    )
    matches = (
        [
            query.specific.intersection(c.matches) if plan_focus else set(c.matches)
            for c in candidates
            if not c.reason
        ]
        if focused
        else []
    )
    for c in candidates:
        if c.reason:
            continue
        if focused and any(
            (query.specific.intersection(c.matches) if plan_focus else set(c.matches))
            < other
            for other in matches
        ):
            c.reason = "已有覆盖更多线索的证据"
    limit = 10 if query.complex else 6 if query.explicit else 4
    parallel = (
        query.multiple_questions or (query.complex and "分别" in query.original)
    ) and not (query.compare or query.historical)
    while len(selected) < limit:
        best: Candidate | None = None
        best_value = 0.0
        for c in candidates:
            if c.reason:
                continue
            cost = count_tokens(lines[c.doc])
            if cost > remaining:
                c.reason = "超出预算"
                continue
            fresh = set(c.matches) - covered
            novelty = len(fresh) / max(1, len(query.words))
            # Only *selected* evidence covers a clause. The same name in
            # another story does not answer the remaining part of a question.
            redundant = (
                parallel
                and c.clues <= 1
                and not (
                    c.semantic or c.row["pinned"] or query.specific.intersection(fresh)
                )
                and any(
                    prev.semantic
                    and prev.score - c.score >= 0.22
                    and (prev.similarity or 0) - (c.similarity or 0) > 0.06
                    for prev in selected
                )
            )
            overlap, paired = 0.0, False
            for other in selected:
                same_family = c.row["family"] == other.row["family"]
                changed = (c.row["state"] in _PAST) != (other.row["state"] in _PAST)
                if same_family and changed and query.compare:
                    paired = True
                    continue
                if not same_family and _separate_plans(c.row, other.row):
                    continue
                similarity = len(c.words & other.words) / max(
                    1, len(c.words | other.words)
                )
                if (same_family and not query.complex) or similarity >= 0.83:
                    c.reason = "重复或同一版本链"
                    break
                overlap = max(overlap, similarity)
            if c.reason:
                continue
            gain = (
                c.score
                + 0.2 * novelty
                - (0.2 if redundant else 0)
                + (0.18 if paired else 0)
                - 0.55 * overlap
                - 0.1 * cost / max(1, query.budget)
                - (
                    0.06
                    if query.complex or (query.mention and not query.words)
                    else 0.13
                )
                * len(selected)
                - 0.32
            )
            if gain > best_value:
                best_value, best = gain, c
        if best is None:
            break
        best.reason = "、".join(best.routes) + "命中"
        best.rendered = lines[best.doc].removeprefix("- ").removesuffix("\n")
        selected.append(best)
        remaining -= count_tokens(lines[best.doc])
        covered.update(best.matches)
    for c in candidates:
        if not c.reason:
            c.reason = "新增信息不足"
    if not selected:
        return [], ""
    order = (
        sorted(
            selected, key=lambda c: c.row["valid_from" if query.mention else "event_at"]
        )
        if query.historical
        else selected
    )
    context = header + "".join(lines[c.doc] for c in order) + _FOOTER
    if count_tokens(context) > query.budget:
        return [], ""
    return selected, context
