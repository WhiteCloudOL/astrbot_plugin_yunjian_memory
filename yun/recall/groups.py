"""Separate an explicit group source from the topic before ranking summaries."""

import re
from collections.abc import Mapping, Sequence
from typing import Literal, NamedTuple

from ..access import Identity
from .text import normalize

_NUMBER = re.compile(r"(?<![a-z0-9])[1-9][0-9]{3,11}(?![a-z0-9])")
_GROUP_NUMBER = re.compile(
    r"(?:(?:qq群号?|群号|群聊id|群id)\s*[:#]?\s*([1-9][0-9]{3,11})(?![0-9])"
    r"|(?<![a-z0-9])([1-9][0-9]{3,11})\s*(?:的)?群(?!号))"
    r"\s*(?:里面|里|内|中)?"
)
_NAMED = re.compile(
    r"(?:在|从|去|到|关于|(?:你)?(?:看看|查一下|看下|查查)|还有|那|^)\s*"
    r"(?P<name>[^,，。?？!！、\n群在]{1,64}?)\s*群"
    r"(?!号|友|主|成员|管理|文件|头像|名片|居|体|众|消息通知)"
    r"(?:聊(?!过|了|的|些|什么|啥))?(?:里面|里|内|中)?"
)
_SWITCH = re.compile(r"(?:那|那么|还有)?(?:呢|呐|怎么样|如何|那边)?[?？!！]*")
_GENERIC = frozenset(
    "这 那 这个 那个 其他 其它 别的 另一个 哪个 哪些 有个 一个 任何 所有 同一个 各个 每个 很多 不同 某个 谁的 我 的".split()
)
_HERE = {"本", "我们", "咱们", "当前", "这个", "这", "此"}
_OTHER = {"其他", "其它", "别的", "另一个", "另外的", "另外一个"}
_ANY = {"哪些", "哪个", "所有", "各个", "每个"}
_RELATIVE = re.compile(
    r"(?P<lead>(?:请问|(?:你)?(?:知道|还记得|记得)|刚才|刚刚|昨天|今天|前天|最近|上次|之前|我){0,5}?)"
    rf"(?P<scope>{'|'.join(sorted(_HERE | _OTHER | _ANY))})?"
)
_LOCATION = re.compile(r"(?:^|在|从)群(?:聊)?(?:里面|里|内|中)")


class GroupSource(NamedTuple):
    """Separate a literal source from a request for groups without a named ID."""

    group_id: str
    topic: str
    question: str
    scope: Literal["", "groups", "other"] = ""


def _name(value: str) -> str:
    return re.sub(r"[\W_]+", "", normalize(value)).removesuffix("群")


def _split(text: str) -> tuple[set[str], str, str]:
    """Return explicit IDs, a name and the question without the group phrase."""
    if "群" not in text:
        return set(), "", text
    numbers = {a or b for a, b in _GROUP_NUMBER.findall(text)}
    body = _GROUP_NUMBER.sub("", text).strip()
    match = _NAMED.search(body)
    if not match:
        if location := _LOCATION.search(body):
            return numbers, "群里", body[: location.start()] + body[location.end() :]
        return numbers, "", body
    relative = _RELATIVE.fullmatch(match["name"].strip())
    if relative and (
        relative["scope"] or match[0].endswith(("里", "中", "内", "里面"))
    ):
        return (
            numbers,
            relative["scope"] or "群里",
            (body[: match.start()] + relative["lead"] + body[match.end() :]).strip(),
        )
    label = _name(match["name"])
    if not label or label in _GENERIC or label.endswith(("的", "个", "些")):
        return numbers, "", body
    return numbers, label, (body[: match.start()] + body[match.end() :]).strip()


def group_query(
    text: str,
    who: Identity,
    names: Mapping[str, str],
    *,
    recent: Sequence[str],
    question: str,
    group_id: str,
    other_sessions: bool,
) -> GroupSource | None:
    """Resolve one group and keep the user's topic when only the group changes.

    Args:
        text: Literal question or the search tool's keyword string.
        who: Authenticated requester, never inferred from model arguments.
        names: Transient labels local to the same adapter and bot.
        recent: Previous questions from this speaker in this conversation.
        question: Original user question when a tool condensed it to keywords.
        group_id: Optional exact source filter from the ordinary search tool.
        other_sessions: Whether the tool explicitly requested other sessions.

    Returns:
        Group filter, topic and the user's question without the source name.
        Unresolved or conflicting source references return None.
    """
    original = normalize(question or text)
    ids, label, body = _split(original)
    requested = bool(ids or label)
    if group_id:
        ids.add(group_id)
    topic = normalize(text)
    if question:
        supplied, hint, residual = _split(topic)
        ids.update(supplied)
        label = label or hint
        topic = residual
    # Tool calls can mix the source, its QQ number and a nickname. Only
    # interpret a bare number when accompanied by a matching group label.
    metadata = False
    if other_sessions and who.platform_id == "aiocqhttp":
        for n in _NUMBER.findall(topic):
            prefix = _name(topic.partition(n)[0])
            if prefix and (
                (label and prefix == label)
                or (
                    n in names
                    and len(prefix) >= 2
                    and _name(names[n]).startswith(prefix)
                )
            ):
                ids.add(n)
                metadata = True
    scope: Literal["", "groups", "other"] = ""
    if label in _HERE or (label == "群里" and who.group_id and not other_sessions):
        if who.group_id:
            ids.add(who.group_id)
        else:
            return None
    elif label in _OTHER:
        if who.group_id in ids:
            return None
        scope = "other"
    elif label in _ANY or label == "群里":
        scope = "groups"
    elif label and who.platform_id == "aiocqhttp":
        exact, prefixes = set(), set()
        for gid, name in names.items():
            key = _name(name)
            if key == label:
                exact.add(gid)
            elif len(label) >= 2 and key.startswith(label):
                prefixes.add(gid)
        matched = exact or prefixes
        if ids:
            if (matched or ids.intersection(names)) and not ids.issubset(matched):
                return None
        elif len(matched) == 1:
            ids.update(matched)
        else:
            return None
    if not ids and not scope:
        return GroupSource("", text, "")
    if len(ids) > 1:
        return None
    gid = ids.pop() if ids else ""
    if requested and _SWITCH.fullmatch(body):
        for previous in reversed(recent[-4:]):
            old_id, old_name, prior = _split(normalize(previous))
            if (old_id or old_name) and prior and not _SWITCH.fullmatch(prior):
                body = prior
                break
        else:
            body = ""
    if metadata and question and requested:
        return GroupSource(gid, body, "", scope)
    if not question and not metadata:
        return GroupSource(gid, body, "", scope)
    if gid.isascii() and gid.isdigit():
        if metadata:
            topic = topic.partition(gid)[2].strip()
        elif not group_id:
            topic = re.sub(rf"(?<![a-z0-9]){gid}(?![a-z0-9])", " ", topic).strip()
    if not topic and requested:
        return GroupSource(gid, body, "", scope)
    return GroupSource(gid, topic, body if question else "", scope)
