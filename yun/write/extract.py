"""One model decision per durable window, with evidence-bound summaries."""

import json
import math
import re
from collections import Counter
from collections.abc import Awaitable, Callable
from dataclasses import replace
from typing import Any, TypeGuard

from ..access import digest
from ..config import DEFAULTS
from ..prompts import extraction_prompt
from ..topics import topic_links
from .dates import contains_time, local_time, resolve_timing, source_time, time_phrases
from .local import manual
from .quality import clean, collectible, direct_statement, explicit_body, speaker_label
from .synopsis import ACTOR, DoubtfulScene, UnboundCandidate, synopsis
from .types import KINDS, Draft, ExtractionStats, Message, OutputTruncated, Settings


class ReviewUnavailable(RuntimeError):
    """A required decision failed. Only a fixed diagnostic code may leave this stage."""

    def __init__(
        self,
        category: str = "ReviewUnavailable",
        detail: str = "",
        reasons: dict[str, int] | None = None,
    ) -> None:
        super().__init__(category)
        self.category = category
        self.detail = detail
        self.reasons = reasons or {}


class _MissingExcerpt(UnboundCandidate):
    """An optional excerpt could not be located in the submitted text."""


_FACT_FIELDS = {
    "evidence",
    "quote",
    "note",
    "whole",
    "part",
    "about",
    "target",
    "kind",
    "importance",
    "confidence",
    "time",
    "entities",
    "attribute",
    "value",
    "polarity",
    "plan_status",
    "historical",
}
_SLOTS = {
    "preference": {
        "preference.like",
        "preference.drink",
        "preference.food",
        "preference.tool",
        "preference.color",
    },
    "profile": {
        "profile.name",
        "profile.address",
        "profile.city",
        "profile.job",
        "profile.birthday",
    },
}
_NODE_TYPES = {"person", "event", "place", "project", "topic"}
_EXPERIENCES = {"working", "status", "emotion", "episode", "important"}
_BOUNDARY = "，,。！!；;？?、.：: \n\t　"
_ALIASES: dict[str, str] = {
    "evidence_ids": "evidence",
    "source_ids": "evidence",
    "message_ids": "evidence",
    "message_id": "evidence",
    "source_id": "evidence",
    "ids": "evidence",
    "refs": "evidence",
    "证据": "evidence",
    "来源编号": "evidence",
    "sources": "evidence",
    "message_numbers": "evidence",
    "evidence_indices": "evidence",
    "source_indices": "evidence",
    "msg_ids": "evidence",
    "消息编号": "evidence",
    "type": "kind",
    "类型": "kind",
    "category": "kind",
    "记忆类型": "kind",
    "事实": "note",
    "fact": "note",
    "statement": "note",
    "description": "note",
    "记忆内容": "note",
    "text": "note",
    "content": "note",
    "summary": "note",
    "event": "note",
    "scene": "note",
    "事件摘要": "note",
    "memory": "note",
    "摘要": "note",
    "内容": "note",
    "记忆": "note",
    "重要性": "importance",
    "置信度": "confidence",
    "事实主体": "target",
    "subject_name": "target",
    "主体": "target",
    "计划状态": "plan_status",
    "时间": "time",
    "关键词": "keywords",
    "topics": "keywords",
    "tags": "keywords",
    "senderid": "sender_id",
    "speaker_id": "sender_id",
    "speakerid": "sender_id",
    "发言者id": "sender_id",
    "groupid": "group_id",
    "群聊id": "group_id",
}


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    row: dict[str, Any] = {}
    for name, value in pairs:
        if name in row:
            raise ValueError("Duplicate model field")
        row[name] = value
    return row


def _score(value: Any) -> float:
    if isinstance(value, str):
        value = value.strip()
        if re.fullmatch(r"[0-9]{1,3}(?:\.[0-9]{1,12})?%?", value):
            value = float(value.rstrip("%")) / (100 if value.endswith("%") else 1)
    if type(value) not in {float, int} or not 0 <= value <= 1:
        raise ValueError("Invalid candidate score")
    return float(value)


def _candidate(item: dict[str, Any] | str) -> dict:
    """Normalize one proposal without allowing it to invalidate other topics."""
    if isinstance(item, str):
        item = {"note": item}
    if not isinstance(item, dict):
        raise ValueError("Invalid fact")
    # Some providers return both a title/description and the required note.
    if "description" in item and any(
        k != "description" and _ALIASES.get(k, k) == "note" for k in item
    ):
        item.pop("description")
    row = _unique(
        [
            (_ALIASES.get(k.strip().lower(), k.strip().lower()), value)
            for k, value in item.items()
        ]
    )
    for key in (
        "part",
        "quote",
        "time",
        "attribute",
        "value",
        "about",
        "target",
        "plan_status",
        "reply",
        "entities",
        "sender_id",
        "group_id",
    ):
        if row.get(key) in (None, ""):
            row.pop(key, None)
    if row.get("about") in ("reported", "other", "转述", "他人"):
        row["about"] = "third_party"
    if "target" in row:
        if not isinstance(row["target"], str):
            raise UnboundCandidate("Invalid subject label")
        target = row["target"].strip()
        if target in {"self", "本人", "对方", "我"}:
            row.pop("target")
        else:
            row["about"] = "third_party"
            row["target"] = target
    if row.get("about") == "third_party" and row.get("kind") not in (
        "core",
        "summary",
    ):
        # A statement about someone else can never update the speaker's slots.
        row["kind"] = "episode"
        for key in ("attribute", "value", "plan_status", "historical", "entities"):
            row.pop(key, None)
    for key, default in (("confidence", 0.65), ("importance", 0.5)):
        if row.get(key) in (None, ""):
            row[key] = default
        else:
            row[key] = _score(row[key])
    if row.get("kind") is not None and not isinstance(row["kind"], str):
        raise ValueError("Invalid memory kind")
    if isinstance(row.get("kind"), str):
        name = row["kind"].strip().lower()
        row["kind"] = {
            "摘要": "summary",
            "总结": "summary",
            "会话摘要": "summary",
            "事件": "episode",
            "经历": "episode",
            "event": "episode",
            "scene": "episode",
            "experience": "episode",
            "进展": "working",
            "状态": "status",
            "偏好": "preference",
            "计划": "plan",
            "事实": "fact",
            "情绪": "emotion",
        }.get(name, name)
    if "note" in row or "reply" in row:
        # A plan's text and status are the record. A generated subtype or
        # compressed label must not become a persistent revision key.
        attr = row.get("attribute", "")
        if (
            row.get("kind") == "plan"
            and isinstance(row.get("note"), str)
            and not {"quote", "part", "whole"}.intersection(row)
            and isinstance(attr, str)
            and (attr in ("", "plan") or attr.startswith("plan."))
        ):
            row.pop("attribute", None)
            if isinstance(row.get("value"), str) and row["value"] not in row["note"]:
                row.pop("value")
        for key in (
            "explanation",
            "reason",
            "rationale",
            "title",
            "participants",
            "speakers",
            "sender_ids",
            "actors",
            "topic",
            "timestamp",
            "event_time",
            "event_type",
            "summary_type",
        ):
            row.pop(key, None)
        # Some providers include empty single-fact fields on every row.
        # No extra field can assign a role or authorize a structured edit.
        if row.get("entities") == []:
            row.pop("entities")
        if row.get("polarity") == 1 and type(row.get("polarity")) is int:
            row.pop("polarity")
        if row.get("historical") is False:
            row.pop("historical")
    if "part" in row:
        row["part"] = _ordinal(row["part"])
    if set(row) - (
        _FACT_FIELDS
        | {"reply", "keywords", "sender_id", "group_id", "date", "role", "weekday"}
    ):
        raise ValueError("Invalid fact schema")
    if row.get("evidence") in (None, "", "[]"):
        row["evidence"] = []
    else:
        refs = row["evidence"]
        if isinstance(refs, dict) and set(refs) == {"n"}:
            refs = refs["n"]
        if isinstance(refs, str) and re.fullmatch(
            r"\s*\[?\s*#?\d{1,24}(?:[\s,，、]+#?\d{1,24})*\s*\]?\s*", refs
        ):
            refs = [int(v) for v in re.findall(r"\d+", refs)]
        row["evidence"] = (
            [
                _ordinal(n["n"] if isinstance(n, dict) and set(n) == {"n"} else n)
                for n in refs
            ]
            if isinstance(refs, list)
            else _ordinal(refs)
        )
    if not row.get("kind") and "note" in row:
        row["kind"] = (
            "summary"
            if isinstance(row["evidence"], list) and len(row["evidence"]) > 1
            else "episode"
        )
    return row


def _decode(raw: str) -> dict[str, Any]:
    """Normalize a single provider decision, keeping identity outside this protocol."""
    event_count = 0
    if not isinstance(raw, str) or len(raw) > 65536:
        raise ValueError("Invalid model envelope")
    raw = raw.strip().removeprefix("\ufeff").strip()
    raw = re.sub(r"^<think>.*?</think>\s*", "", raw, count=1, flags=re.I | re.S)
    if "```" in raw:
        fence = re.fullmatch(
            r"[^{}`\[\]]{0,160}```(?:json)?\s*(.*?)\s*```[^{}`\[\]]{0,160}",
            raw,
            flags=re.I | re.S,
        )
        if not fence:
            raise ValueError("Invalid JSON fence")
        raw = fence[1]
    elif wrapper := re.fullmatch(
        r'[^{}\[\]"]{0,160}([{\[].*[}\]])[^{}\[\]"]{0,160}', raw, flags=re.S
    ):
        raw = wrapper[1]
    try:
        data = json.loads(raw, object_pairs_hook=_unique)
    except json.JSONDecodeError:
        # Tolerate a trailing comma without changing text inside a quoted string.
        raw = re.sub(
            r'"(?:[^"\\]|\\.)*"|,(?=\s*[}\]])',
            lambda m: "" if m[0] == "," else m[0],
            raw,
        )
        data = json.loads(raw, object_pairs_hook=_unique)
    if isinstance(data, str) and data.strip().startswith(("{", "[")):
        data = json.loads(data, object_pairs_hook=_unique)
    for _ in range(2):
        if (
            not isinstance(data, dict)
            or len(data) != 1
            or next(iter(data)) not in {"result", "data", "output"}
        ):
            break
        data = next(iter(data.values()))
    if isinstance(data, list):
        data = {"facts": data}
    elif isinstance(data, dict):
        # Accept translated section names only for arrays. A single
        # translated fact can also use the same word as its text field.
        sections = {"事件": "events", "事实": "facts", "跳过": "skip"}
        if not {"kind", "type", "evidence", "类型", "证据"}.intersection(data):
            for alias, field in sections.items():
                if isinstance(data.get(alias), list):
                    if field in data:
                        raise ValueError("Duplicate model field")
                    data[field] = data.pop(alias)
        if "events" in data:
            events = data.pop("events")
            facts = data.get("facts", [])
            if facts is None and isinstance(events, (list, dict, str)):
                facts = []
            if events is None and isinstance(facts, (list, dict, str)):
                events = []
            if isinstance(events, (dict, str)) and events:
                events = [events]
            if isinstance(facts, (dict, str)) and facts:
                facts = [facts]
            if not isinstance(events, list) or not isinstance(facts, list):
                raise ValueError("Invalid event list")
            event_count = len(events)
            data["facts"] = [*events, *facts]
        if len(data) == 1 and isinstance(data.get("summary"), (list, dict)):
            data = {"facts": data["summary"]}
        if len(data) == 1 and (wrapper := next(iter(data))) in (
            "items",
            "memories",
            "notes",
            "records",
            "记忆列表",
            "记忆条目",
            "记忆",
            "总结",
            "summaries",
        ):
            data = {"facts": data[wrapper]}
        elif "facts" not in data and (
            "kind" in data
            or "type" in data
            or "note" in data
            or any(
                _ALIASES.get(k) == "note" and isinstance(v, str)
                for k, v in data.items()
            )
        ):
            data = {"facts": [data]}
    if isinstance(data, dict) and "facts" in data:
        for field in ("explanation", "reason", "rationale", "count", "analysis"):
            data.pop(field, None)
        if data.get("skip") in ("", None):
            data.pop("skip", None)
    if not isinstance(data, dict) or set(data) - {"facts", "summary", "skip"}:
        raise ValueError("Invalid result schema")
    facts = data.get("facts")
    if isinstance(facts, str) or (isinstance(facts, dict) and facts):
        facts = [facts]
    if not isinstance(facts, list) or len(facts) > 128:
        raise ValueError("Invalid fact count")
    normalized = []
    for item in facts:
        # A malformed descriptive field is local to its item. An attempted
        # authority or relationship override invalidates the entire response.
        if isinstance(item, dict):
            fields = {
                _ALIASES.get(k.strip().lower(), k.strip().lower()): v
                for k, v in item.items()
            }
            if (
                {
                    "owner",
                    "owner_id",
                    "pinned",
                    "supersedes",
                    "scope",
                    "principal",
                    "visibility",
                    "audience",
                    "access",
                }.intersection(fields)
                or str(fields.get("kind", "")).strip().lower() == "core"
                or (
                    isinstance(fields.get("entities"), list)
                    and any(
                        isinstance(t, dict) and "relation" in t
                        for t in fields["entities"]
                    )
                )
            ):
                raise ValueError("Forbidden authority fields")
        try:
            normalized.append(_candidate(item))
        except ValueError:
            if len(facts) == 1:
                raise
            # Preserve the original event/fact offsets. The remaining items
            # still go through the same overlap, skip and authority checks.
            normalized.append(None)
    if isinstance(data.get("skip"), list):
        data["skip"] = [_ordinal(n) for n in data["skip"]]
    return {**data, "facts": normalized, "event_count": event_count}


def _ordinal(value: Any) -> Any:
    if isinstance(value, str) and (
        index := re.fullmatch(r"#?([1-9][0-9]{0,2})", value.strip())
    ):
        return int(index[1])
    return value


def _source_span(message: Message, item: dict) -> tuple[int, int]:
    """Resolve the source range independently of descriptive field validation."""
    kind = item.get("kind")
    quote = item.get("quote")
    offset = 0
    whole = item.get(
        "whole", "note" in item and "quote" not in item and "part" not in item
    )
    if type(whole) is not bool or (whole and "part" in item):
        raise UnboundCandidate("Ambiguous source selector")
    if "part" in item:
        # Resolve the selected ordinal without inferring which statement to
        # keep or attempting to complete an unauthenticated quotation.
        position = item["part"]
        if type(position) is not int or not 1 <= position <= 600:
            raise UnboundCandidate("Invalid clause index")
        clauses = (
            m
            for m in re.finditer(r"[^，,。！？!?；;\n]+", message.text)
            if m[0].strip()
        )
        for index, match in enumerate(clauses, 1):
            if index == position:
                quote, offset = match[0], match.start()
                break
        else:
            raise _MissingExcerpt("Unknown clause")
    elif whole:
        quote = message.text
        # Independent fields in the same message may share an evidence ID.
        # A unique literal value can narrow the support to one clause. Explicit
        # selections and repeated values still require the full span checks.
        value = item.get("value")
        if (
            kind in _SLOTS
            and not ({"quote", "whole", "part"} & item.keys())
            and isinstance(value, str)
            and value.strip()
            and message.text.count(value) == 1
        ):
            for match in re.finditer(r"[^。！？!?；;\n]+", message.text):
                if value in match[0]:
                    quote, offset = match[0], match.start()
                    # Keep both halves of a correction together, without
                    # extending it to other sentences in the same message.
                    if not re.search(
                        r"(?:改|换|变)(?:成|为|喝|吃|用|回)|不再|instead|switched",
                        quote,
                        re.I,
                    ):
                        for part in re.finditer(r"[^，,]+", quote):
                            if value in part[0]:
                                quote, offset = part[0], offset + part.start()
                                break
                    break
    if "quote" in item and item["quote"] != quote:
        raise UnboundCandidate("Conflicting excerpt")
    if kind not in KINDS or not isinstance(quote, str) or not 1 <= len(quote) <= 32768:
        raise UnboundCandidate("Unsupported type or excerpt length")
    text = quote.strip().rstrip("。；;！!.").strip()
    source = message.text
    start = source.find(text, offset)
    end = start + len(text)
    if text and start < 0:
        raise _MissingExcerpt("Quotation not found")
    if (
        not text
        or not any(ch.isalnum() for ch in text)
        or start < 0
        or start
        and source[start - 1] not in _BOUNDARY
        or end < len(source)
        and source[end] not in _BOUNDARY
        or clean(text) != text
    ):
        raise UnboundCandidate("Unbound or overlapping source span")
    # Restore an adjacent time-only clause (e.g. "明天下午三点，去拿报告").
    # Do not expand into another statement, or borrow a date from a different event.
    if start:
        prefix = source[:start].rstrip("，,：: ")
        prior = re.split(r"[，,。！？!?；;\n]", prefix)[-1].strip()
        if prior and time_phrases(prior) == (prior,):
            start = len(prefix) - len(prior)
            text = source[start:end]
    if end < len(source):
        suffix = source[end:].lstrip("，,：: ")
        after = re.split(r"[，,。！？!?；;\n]", suffix)[0].strip()
        if after and time_phrases(after) == (after,):
            end = len(source) - len(suffix) + len(after)
            text = source[start:end]
    return start, end


def _proposal(message: Message, item: dict, text: str) -> Draft:
    """Authenticate a single fact against its selected source range."""
    kind = item["kind"]
    attribute = item.get("attribute", "")
    value = item.get("value", "")
    polarity = item.get("polarity", 1)
    status = item.get("plan_status", "")
    historical = item.get("historical", False)
    when = item.get("time", "")
    verified_time = (
        isinstance(when, str) and len(when) <= 40 and contains_time(text, when)
    )
    if (
        type(polarity) is not int
        or polarity not in (-1, 1)
        or type(historical) is not bool
        or not isinstance(attribute, str)
        or not isinstance(status, str)
        or not isinstance(value, str)
        or len(value) > 128
        or value not in text
        or not verified_time
    ):
        raise UnboundCandidate(
            "Unverified fact fields",
            "time" if not verified_time else "content",
        )
    about = item.get("about", "self")
    if about not in ("self", "third_party", "interaction"):
        raise UnboundCandidate("Unknown attribution")
    subject = {"self": "self", "third_party": "reported", "interaction": "interaction"}[
        about
    ]
    if message.role == "assistant":
        subject = "assistant"
    target = item.get("target", "")
    if target and (
        subject != "reported"
        or message.role != "user"
        or speaker_label(target, "") != target
        or target not in text
    ):
        raise UnboundCandidate("Unverified subject label")
    if subject != "self" and kind not in _EXPERIENCES:
        raise UnboundCandidate("Personal fields require a first-person source")
    if subject in {"reported", "assistant"} and (attribute or value or status):
        raise UnboundCandidate("Invalid source attribution")
    if kind in _SLOTS:
        untyped = (
            kind == "preference"
            and attribute.startswith("preference.")
            and attribute not in _SLOTS[kind]
            and not {"quote", "part", "whole"}.intersection(item)
            and isinstance(item.get("note"), str)
            and value.strip()
            and value in item["note"]
        )
        if (
            kind == "preference"
            and attribute not in _SLOTS[kind]
            and (not attribute or attribute.startswith("preference."))
        ):
            # Custom category names have no authority to create new slots.
            attribute = "preference.like"
        if attribute not in _SLOTS[kind] or not value.strip():
            raise UnboundCandidate("Invalid fact attribute")
        if not direct_statement(text) or (
            not re.search(r"我|咱|本人|自己|\b(?:I|my)\b", text, re.I)
            and re.match(
                r"^(?!(?:平时|一向|最近|现在|以前|一直|通常|常常|喜欢|不|最|只|很|爱|偏好|常|想|更|也|已经|从来|以后))"
                r"[\u4e00-\u9fff]{1,12}?(?:不吃|不喝|喜欢|讨厌|爱吃|爱喝|住在|叫做|名叫|生日|说过|表示)",
                text,
            )
        ):
            raise UnboundCandidate("Unverified personal attribution", "identity")
        if untyped:
            # A nonstandard slot can still describe a genuine fact. It must
            # never overwrite a preference or infer a like from a restriction.
            kind, attribute, value = "fact", "", ""
            polarity = 1
    elif kind == "plan":
        if (
            attribute not in {"", "plan"}
            or ("value" in item and not value.strip())
            or status not in {"pending", "completed", "cancelled", "unknown"}
        ):
            raise UnboundCandidate("Invalid plan status", "state")
        attribute = "plan"
    elif kind == "relation":
        if attribute:
            raise ValueError("The model cannot assign relation keys")
    elif (
        kind == "episode"
        and attribute in {"episode.address", "episode.user_address"}
        and value.strip()
        and message.role == "user"
    ):
        subject = "interaction"
    elif attribute or value:
        raise UnboundCandidate("Unrecognized fact attribute")
    if kind != "plan" and status:
        raise UnboundCandidate("Unexpected plan status", "state")

    entities = item.get("entities", [])
    if not isinstance(entities, list) or len(entities) > 8:
        raise ValueError("Invalid entity list")
    tags: list[tuple[str, str, str]] = []
    for entity in entities:
        if not isinstance(entity, dict) or set(entity) != {"name", "kind"}:
            raise ValueError("Invalid entity")
        name, node = entity["name"], entity["kind"]
        if (
            not isinstance(name, str)
            or not 1 <= len(name) <= 40
            or name not in text
            or not isinstance(node, str)
            or node not in _NODE_TYPES
        ):
            raise UnboundCandidate("Unverified entity")
        tags.append((name, node, "提及"))
    if kind == "relation" and value:
        people = [name for name, node, _ in tags if node == "person"]
        if len(people) != 1 or len(value) > 40 or not value.strip():
            raise UnboundCandidate("Relationship requires one named person")
        person = people[0]
        attribute = f"relation.{person}"
        tags = [
            (name, node, value if node == "person" and polarity > 0 else label)
            for name, node, label in tags
        ]
    confidence = _score(item.get("confidence"))
    support = replace(message, text=text)
    note = item.get("note")
    if (
        kind == "preference"
        and isinstance(note, str)
        and text != message.text.rstrip("。；;！!.")
        and not ({"quote", "part", "whole"} & item.keys())
    ):
        # Some providers put the habit in value and an exception in note.
        # Keep only the model-selected, source-bound preference statement.
        clauses = [
            part.strip() for part in re.split(r"[，,。；;\n]", note) if value in part
        ]
        if (
            len(clauses) == 1
            and clauses[0] != note
            and not any(
                word in note and word not in clauses[0] for word in time_phrases(text)
            )
        ):
            note = clauses[0]
        elif (
            value not in note
            and polarity == -1
            and re.search(r"不|从未|拒绝|never\b|don't\b", value, re.I)
            and value in text
            and len(value) >= 3
        ):
            note = value
    text = synopsis(
        note,
        [text],
        speakers=(message,),
        polarity=polarity,
        required=[value, target, *(name for name, _, _ in tags)],
        narrative=(
            (kind in _EXPERIENCES | {"fact"} and not attribute) or kind == "plan"
        )
        and not tags
        and not ({"quote", "part", "whole"} & item.keys()),
        progress=status,
    )
    text, event_at, target_time = resolve_timing(
        text, [support], when=when, pending=status == "pending"
    )
    if kind == "plan" and not value:
        value = text[:128]
    if message.role == "image":
        # A caption cannot grant a speaker attribute or a relationship.
        if attribute or status:
            raise ValueError("Captions cannot supply personal fields")
        text, kind, subject, attribute = (
            f"图片描述：{text}",
            "episode",
            "image",
            "image.description",
        )
        confidence = min(0.6, confidence)
    return Draft(
        text,
        kind,
        (message.id,),
        subject=subject,
        subject_name=target,
        attribute=attribute,
        value=value,
        polarity=polarity,
        plan_status=status,
        importance=_score(item.get("importance")),
        confidence=confidence,
        event_at=event_at,
        target_time=target_time,
        valid_from=message.at,
        valid_to=message.at if historical else None,
        entities=tuple(dict.fromkeys(tags)),
        model_reviewed=True,
    )


def _window_note(item: dict, evidence: dict[int, Message], config: Settings) -> Draft:
    """Retain a model synopsis without inventing a quotation or personal attribute."""
    kind = item.get("kind")
    if (
        set(item) - (_FACT_FIELDS | {"reply"})
        or kind not in KINDS
        or kind == "core"
        or kind == "summary"
        and not config.get("auto_summary", True)
    ):
        raise ValueError("Invalid window note")
    # The real input window fixes authorship, time and authorization. Never
    # resolve a missing ID against the database or retrieve a similar message.
    messages = {m.id: m for m in evidence.values() if m.role in {"user", "assistant"}}
    roles = {m.role for m in messages.values()}
    if not messages or (item.get("reply") and "assistant" not in roles):
        raise UnboundCandidate("No eligible text window")
    note, reply = item.get("note"), item.get("reply")
    speakers = tuple(messages.values())
    if roles == {"assistant"}:
        if note and reply and note != reply:
            raise UnboundCandidate("Conflicting reply fields")
        text = synopsis(reply or note, (), speakers=speakers)
        subject = "assistant"
    elif roles == {"user"}:
        text = synopsis(note, (), speakers=speakers)
        subject = "reported" if item.get("about") == "third_party" else "context"
    else:
        subject = "dialogue"
        text = synopsis(note, (), speakers=speakers)
        if reply:
            raise UnboundCandidate("Expected a single synthesized account")
    latest = max(messages.values(), key=lambda msg: msg.at)
    when = item.get("time")
    if when:
        # An optional event hint can be absent, or can use an equivalent date
        # spelling. The narrative itself was already checked against the window.
        when = (
            source_time(when.strip(), speakers)
            if isinstance(when, str) and len(when) <= 48
            else None
        )
    if when and when not in text and not time_phrases(text):
        text = f"{when}，{text}"
    if clean(text) != text:
        raise UnboundCandidate("Unsafe window note")
    target = item.get("target", "")
    if target and (
        subject != "reported"
        or speaker_label(target, "") != target
        or target not in text
        or not any(target in m.text for m in messages.values())
    ):
        raise UnboundCandidate("Unverified reported subject")
    text, moment, _ = resolve_timing(text, list(messages.values()), when=when or "")
    return Draft(
        text,
        "summary"
        if len(messages) > 1 and config.get("auto_summary", True)
        else "episode",
        evidence_ids=(),
        window_ids=tuple(messages),
        subject=subject,
        subject_name=target,
        importance=_score(item.get("importance")),
        confidence=_score(item.get("confidence")),
        event_at=moment,
        valid_from=latest.at,
        model_reviewed=True,
    )


def _interaction(item: dict, parts: list[Message]) -> dict:
    """Keep the account of a discussion without assigning a shared profile or task."""
    note = item.get("note")
    if (
        not isinstance(note, str)
        or {"part", "quote", "whole", "historical", "entities"}.intersection(item)
        or any(not m.identity or m.role not in ("user", "assistant") for m in parts)
    ):
        return item
    named = [m for m in parts if m.role == "user" and f"@{{{m.sender_id}}}" in note]
    if not named:
        return item
    if target := item.get("target"):
        if target not in {f"@{{{m.sender_id}}}" for m in named}:
            return item
        # A bound participant marker is not the display name of a third party.
        item.pop("target")
        item["about"] = "interaction"
    kind = item.get("kind")
    if kind in _SLOTS:
        value = item.get("value")
        if (
            not isinstance(value, str)
            or not value.strip()
            or value not in note
            or not any(value in m.text and direct_statement(m.text) for m in named)
            or not str(item.get("attribute", "")).startswith(kind + ".")
        ):
            return item
    elif kind == "plan":
        if (
            len({m.sender_id for m in parts}) < 2
            or item.get("plan_status")
            not in ("pending", "completed", "cancelled", "unknown")
            or item.get("attribute") not in (None, "plan")
        ):
            return item
    elif kind != "fact":
        return item
    for key in ("value", "attribute", "plan_status", "polarity"):
        item.pop(key, None)
    item["kind"] = "summary"
    return item


def _parse(
    raw: str, evidence: dict[int, Message], config: Settings, stats: ExtractionStats
) -> list[Draft]:
    """Accept only data grounded in the submitted window, in source order."""
    data = _decode(raw)
    facts = data["facts"]
    skip = data.get("skip", [])

    def references(refs: Any, limit: int) -> TypeGuard[list[int]]:
        return (
            isinstance(refs, list)
            and len(refs) <= limit
            and all(type(n) is int and n in evidence for n in refs)
            and len(set(refs)) == len(refs)
        )

    if not references(skip, len(evidence)):
        raise ValueError("Invalid message reference")
    if data.get("summary", []) != []:
        # The earlier index-only syntax cannot carry a synopsis. It must
        # never duplicate its component messages or be pasted into prose.
        if not facts:
            raise ValueError("Missing summary text")
        stats.summary_rejected = True
    minimum = config.get("model_min_confidence", DEFAULTS["model_min_confidence"])
    limit = config.get("extract_limit", DEFAULTS["extract_limit"])
    stats.model_facts = len(facts)
    spans: dict[int, list[tuple[int, int]]] = {}
    conflicts: set[tuple[int, int]] = set()
    doubtful = 0
    invalid: set[int] = set()
    omitted_ids: set[int] = set()
    unsupported: set[int] = set()
    occupied = set(skip)
    reserved: set[tuple[int, int]] = set()
    selected: list[tuple[int, int, int, Draft]] = []
    unlinked: list[tuple[int, dict]] = []
    missing: dict[int, list[tuple[int, dict]]] = {}
    groups = []
    topics: dict[int, object] = {}
    for rank, item in enumerate(facts):
        if item is None:
            stats.reject(rank, "format")
            continue
        if "keywords" in item:
            topics[rank] = item.pop("keywords")
        n = item.get("evidence")
        kind = item.get("kind")
        refs = n if isinstance(n, list) else [n]
        scene = rank < data["event_count"]
        if scene and isinstance(n, list) and all(type(ref) is int for ref in n):
            # Repeated source numbers carry no additional authority.
            refs = list(dict.fromkeys(n))
            item = {**item, "evidence": refs}
            n = refs
        if (
            len(refs) > 1
            and references(refs, len(evidence))
            and config.get("auto_summary", True)
        ):
            item = _interaction(item, [evidence[r] for r in refs])
            kind = item.get("kind")
        if (
            kind == "plan"
            and isinstance(item.get("note"), str)
            and isinstance(value := item.get("value"), str)
            and not {"quote", "part", "whole"}.intersection(item)
            and references(refs, len(evidence))
            and refs
            and not any(value in evidence[r].text for r in refs)
        ):
            item.pop("value")
        if (
            scene
            and kind in (_EXPERIENCES | {"plan", "fact"})
            and not ({"attribute", "value"} & item.keys())
        ):
            kind = item["kind"] = "episode"
        # Some models echo input metadata. It may corroborate the selected
        # turns but must never provide a new identity or redirect the write.
        if {"sender_id", "group_id", "time", "date", "role", "weekday"}.intersection(
            item
        ):
            bound = [evidence[r] for r in refs if type(r) is int and r in evidence]
            if not bound:
                bound = list(evidence.values())
            sender = item.pop("sender_id", None)
            group = item.pop("group_id", None)
            role = item.pop("role", None)
            if (
                (sender is not None and str(sender) not in {m.sender_id for m in bound})
                or (
                    group is not None
                    and str(group)
                    not in {m.identity.group_id for m in bound if m.identity}
                )
                or (role is not None and role not in [m.role for m in bound])
            ):
                stats.reject(rank, "identity")
                continue
            item.pop("date", None)
            item.pop("weekday", None)
            # The delivery timestamp is already authoritative. It is not a
            # literal event-time phrase which has to occur in the message.
            when = item.get("time")
            hint_only = (
                scene
                or kind == "summary"
                or (
                    kind in _EXPERIENCES | {"fact"}
                    and not {"quote", "whole", "part", "entities"}.intersection(item)
                    and (not isinstance(when, str) or not time_phrases(when))
                )
            ) and not any(
                item.get(key) for key in ("attribute", "value", "plan_status")
            )
            if isinstance(when, str):
                equivalent = source_time(
                    when.strip(), bound, pending=item.get("plan_status") == "pending"
                )
                if equivalent:
                    item["time"] = equivalent
                elif re.fullmatch(
                    r"\d{4}[-/年]\d{1,2}[-/月]\d{1,2}日?(?:[T ]\d{1,2}:\d\d(?::\d\d(?:\.\d+)?)?(?:Z|[+-]\d\d:\d\d)?)?|\d{1,2}:\d\d(?::\d\d)?",
                    when.strip(),
                ) or (
                    hint_only and not any(contains_time(m.text, when) for m in bound)
                ):
                    # An event's optional hint cannot date it by itself.
                    # Validate every time actually asserted in the note below.
                    item.pop("time")
            elif hint_only:
                item.pop("time", None)
        if scene and (
            kind not in {"episode", "summary"}
            or set(item)
            - {
                "kind",
                "evidence",
                "note",
                "time",
                "importance",
                "confidence",
                "about",
                "target",
                "plan_status",
            }
        ):
            stats.reject(rank, "format")
            continue
        if not refs or (
            len(refs) <= 128
            and all(type(ref) is int and ref >= 0 for ref in refs)
            and len(set(refs)) == len(refs)
            and any(ref not in evidence for ref in refs)
        ):
            if len(skip) == len(evidence):
                raise ValueError("Window explicitly skipped")
            if any(ref in skip for ref in refs):
                if len(facts) > 1:
                    stats.reject(rank, "source")
                    continue
                raise ValueError("Rejected source")
            unlinked.append((rank, item))
            continue
        if scene and config.get("auto_summary", True):
            # Keep scenes independent from atomic fact spans. A duplicate
            # plan or an invalid extra field must not erase a valid scene.
            groups.append((rank, {**item, "evidence": refs}))
            continue
        single = n[0] if isinstance(n, list) and len(n) == 1 else n
        if (
            type(single) is int
            and single in evidence
            and evidence[single].role == "user"
            and kind == "summary"
            and config.get("auto_summary", True)
            and set(item)
            <= {
                "evidence",
                "kind",
                "note",
                "importance",
                "confidence",
                "time",
                "about",
                "target",
            }
        ):
            # A single authorized speaker can support an ordinary observation,
            # never a dialogue, profile field or synthetic second source.
            kind = "episode"
            item = {**item, "kind": kind}
        if (
            type(single) is int
            and single in evidence
            and evidence[single].role == "assistant"
            and kind in ("episode", "summary")
        ):
            # A provider may put a single authenticated reply in the
            # two-sided summary format. Never take a user-side statement.
            item = item.copy()
            if "reply" in item:
                if item.get("note") and item["note"] != item["reply"]:
                    if len(facts) > 1:
                        stats.reject(rank, "identity")
                        continue
                    raise ValueError("Conflicting reply fields")
                item["note"] = item.pop("reply")
            if item.get("about") == "assistant":
                item.pop("about")
            kind = item["kind"] = "episode"
        if kind != "summary":
            n = single
        if kind == "summary" or (
            isinstance(n, list)
            and isinstance(kind, str)
            and kind in _EXPERIENCES | {"plan"}
        ):
            fields = {
                "evidence",
                "kind",
                "about",
                "target",
                "note",
                "reply",
                "importance",
                "confidence",
                "time",
            }
            if kind == "plan":
                fields.update(("plan_status", "attribute", "value"))
            elif kind == "episode":
                fields.update(("attribute", "value"))
            if set(item) - (_FACT_FIELDS | {"reply"}):
                raise ValueError("Invalid moment schema")
            if not config.get("auto_summary", True) or set(item) - fields:
                stats.reject(rank, "format")
                continue
            groups.append((rank, item))
            continue
        if references(n, len(evidence)) and len(n) > 1 and set(item) <= _FACT_FIELDS:
            # Several IDs cannot confer a profile field, relationship or
            # commitment. Reject the item and keep unrelated valid topics.
            stats.reject(rank, "source")
            continue
        if type(n) is not int or n not in evidence or n in skip:
            if len(facts) > 1:
                stats.reject(rank, "source")
                continue
            raise ValueError("Unknown or rejected source")
        if (
            set(item) - _FACT_FIELDS
            or not isinstance(kind, str)
            or kind not in KINDS
            or kind in {"core", "summary"}
        ):
            if len(facts) > 1:
                stats.reject(rank, "format")
                continue
            raise ValueError("Invalid fact schema")
        if _score(item.get("confidence")) < minimum:
            # A discarded candidate does not need another paid rendering.
            _score(item.get("importance"))
            stats.model_filtered += 1
            continue
        try:
            a, b = _source_span(evidence[n], item)
        except _MissingExcerpt:
            missing.setdefault(n, []).append((rank, item))
            continue
        except UnboundCandidate:
            invalid.add(n)
            stats.rejected[rank] = "source"
            continue
        try:
            draft = _proposal(evidence[n], item, evidence[n].text[a:b])
        except DoubtfulScene as exc:
            stats.rejected[rank] = exc.reason
            doubtful += 1
            continue
        except ValueError as exc:
            if len(facts) == 1 and not isinstance(exc, UnboundCandidate):
                raise
            stats.rejected[rank] = (
                exc.reason if isinstance(exc, UnboundCandidate) else "format"
            )
            # Keep independent candidates when a model supplies an invalid optional field.
            # Explicit, conflicting excerpts still invalidate the span together.
            if not {"quote", "part", "whole"}.intersection(item):
                unsupported.add(n)
                continue
            conflicts.add((n, a))
            draft = None
        used = spans.setdefault(n, [])
        for start, end in used:
            if a < end and b > start:
                conflicts.update(((n, a), (n, start)))
        used.append((a, b))
        if draft is None:
            continue
        if (n, a) in conflicts:
            stats.rejected[rank] = "overlap"
            continue
        selected.append((rank, n, a, draft))
        # A grouping may replace whole, non-structured observations only.
        if (
            draft.kind not in _EXPERIENCES
            or draft.attribute
            or draft.valid_to is not None
            or draft.polarity != 1
            or draft.subject == "reported"
            or a != 0
            or evidence[n].text[b:].strip("。；;！!. ")
        ):
            reserved.add((n, a))

    # A single missing quotation can be omitted. Conflicting selectors for
    # the same clause must not leave only the first half of a correction.
    for n, unresolved in missing.items():
        if spans.get(n) or n in invalid or n in unsupported:
            invalid.add(n)
            for rank, _ in unresolved:
                stats.rejected[rank] = "source"
        else:
            unlinked.extend(unresolved)
    for rank, n, a, _draft in selected:
        if n in invalid or (n, a) in conflicts:
            stats.rejected[rank] = "source" if n in invalid else "overlap"
    selected = [
        s for s in selected if s[1] not in invalid and (s[1], s[2]) not in conflicts
    ]
    personal = {n for _, n, a, _ in selected if (n, a) in reserved}
    occupied.update(personal)
    survivors = {s[1] for s in selected}
    for n in unsupported | {ref for ref, _ in conflicts}:
        if n in survivors:
            omitted_ids.add(evidence[n].id)
        else:
            invalid.add(n)
    # Whole-window accounts take precedence over their individual lines.
    for rank, item in sorted(
        groups,
        key=lambda pair: (
            isinstance(pair[1]["evidence"], list) and len(pair[1]["evidence"]) == 1
        ),
    ):
        refs = item.get("evidence")
        scene = rank < data["event_count"]
        if not references(refs, len(evidence)) or len(refs) < (1 if scene else 2):
            stats.reject(rank, "source")
            continue
        if set(skip).intersection(refs) or (not scene and invalid.intersection(refs)):
            stats.reject(rank, "source")
            continue
        parts = [evidence[n] for n in sorted(refs)]
        if overlap := occupied.intersection(refs):
            # A single fact need not cover the other turns in a conversation.
            if not (scene and overlap <= personal and len(overlap) < len(refs)):
                stats.covered += 1
                continue
        roles = {m.role for m in parts}
        confidence = _score(item.get("confidence"))
        importance = _score(item.get("importance"))
        if confidence < minimum:
            stats.model_filtered += 1
            continue
        when = item.get("time", "")
        if "image" in roles or item.get("about") not in (
            None,
            "third_party",
            "interaction",
            "self",
        ):
            stats.reject(rank, "identity")
            continue
        if (
            not isinstance(when, str)
            or len(when) > 48
            or not any(contains_time(m.text, when) for m in parts)
        ):
            stats.reject(rank, "time")
            continue
        attribute = item.get("attribute", "")
        value = item.get("value", "")
        status = item.get("plan_status", "")
        target = item.get("target", "")
        if scene and (roles != {"user"} or len({m.identity for m in parts}) != 1):
            # Group follow-ups belong in the narrative, never the first
            # participant's personal plan index.
            status = ""
        if (
            (len({m.identity for m in parts}) > 1 and (attribute or value or status))
            or (
                target
                and (
                    roles != {"user"}
                    or speaker_label(target, "") != target
                    or not any(target in m.text for m in parts)
                )
            )
            or (
                status
                and (
                    not isinstance(status, str)
                    or status not in {"pending", "completed", "cancelled", "unknown"}
                    or roles != {"user"}
                    or item.get("about") == "third_party"
                )
            )
            or not isinstance(attribute, str)
            or not isinstance(status, str)
            or not isinstance(value, str)
            or len(value) > 128
            or not any(value in m.text for m in parts)
            or (
                item["kind"] == "plan"
                and (
                    attribute not in ("", "plan")
                    or status not in ("pending", "completed", "cancelled", "unknown")
                    or roles != {"user"}
                    or item.get("about") not in (None, "self")
                )
            )
            or (
                item["kind"] != "plan"
                and (attribute or value)
                and (
                    roles != {"user"}
                    or attribute not in ("episode.address", "episode.user_address")
                    or not value.strip()
                    or item.get("about") == "third_party"
                )
            )
        ):
            stats.reject(rank, "identity" if target else "content")
            continue
        # Only the model can synthesize an event. Never construct a memory
        # by stitching a participant's statement to a separate answer.
        if "reply" in item:
            stats.summary_rejected = True
            if roles != {"user"}:
                stats.rejected[rank] = "identity"
                continue
        note = item.get("note")
        if scene and isinstance(note, str) and re.match(r"^\d{4}-\d\d-\d\d", note):
            # Some providers copy the delivery date into a scene. It is
            # already stored separately and is not an asserted event date.
            for m in parts:
                stamp = local_time(m.at, m.zone).date().isoformat()
                if note.startswith(stamp) and not any(stamp in p.text for p in parts):
                    note = note[len(stamp) :].lstrip(" ，,：:")
                    break
        try:
            text = synopsis(
                note,
                [m.text for m in parts],
                speakers=parts,
                required=[value, target],
                narrative=not attribute and not value,
                event_date=when if not (attribute or value or status) else None,
                progress=status,
            )
        except DoubtfulScene as exc:
            stats.rejected[rank] = exc.reason
            doubtful += 1
            continue
        except UnboundCandidate as exc:
            stats.reject(rank, exc.reason)
            continue
        subject = (
            "dialogue"
            if len(roles) > 1
            else "assistant"
            if "assistant" in roles
            else "reported"
            if item.get("about") == "third_party"
            else "interaction"
        )
        occupied.update(refs)
        previous = len(selected)
        selected = [s for s in selected if s[1] not in refs or (s[1], s[2]) in reserved]
        stats.covered += previous - len(selected)
        text, moment, target_time = resolve_timing(
            text, parts, when=when, pending=status == "pending"
        )
        source_ids = tuple(dict.fromkeys(m.id for m in parts))
        selected.append(
            (
                rank,
                min(refs),
                0,
                Draft(
                    text,
                    "summary" if len(source_ids) > 1 else "episode",
                    source_ids,
                    subject=subject,
                    subject_name=target,
                    attribute=attribute if not status else "",
                    value=value if not status else "",
                    plan_status=status,
                    importance=importance,
                    confidence=confidence,
                    event_at=moment,
                    target_time=target_time,
                    valid_from=parts[-1].at,
                    model_reviewed=True,
                ),
            )
        )
    # The model may provide both a precise observation and an unlinked
    # rendering. Prefer the precise one without consuming another write slot.
    seen = {draft.text for _, _, _, draft in selected}
    for rank, item in unlinked:
        try:
            note = _window_note(item, evidence, config)
        except DoubtfulScene as exc:
            stats.rejected[rank] = exc.reason
            doubtful += 1
            continue
        except UnboundCandidate as exc:
            stats.reject(rank, exc.reason)
            continue
        except ValueError:
            if len(facts) == 1:
                raise
            stats.reject(rank, "format")
            continue
        if note.confidence < minimum:
            stats.model_filtered += 1
        elif note.text not in seen:
            selected.append((rank, len(evidence) + 1, rank, note))
            seen.add(note.text)
        else:
            stats.covered += 1
    invalid_ids = {evidence[n].id for n in invalid}
    stats.invalid_sources = len(invalid_ids)
    if not selected and not doubtful and (invalid or stats.summary_rejected):
        raise UnboundCandidate("No valid source remains")
    stats.omitted_parts = doubtful + len(omitted_ids - invalid_ids)
    # Model priority decides overflow. Apply the survivors in chronological
    # order so a later revision is never overwritten by its predecessor.
    stats.limited = max(0, len(selected) - limit)
    ranked = sorted(selected, key=lambda s: s[0])[:limit]
    drafts = []
    for rank, _, _, draft in sorted(ranked, key=lambda s: s[1:3]):
        if (
            rank in topics
            and draft.evidence_ids
            and draft.kind in {"summary", "episode", "working", "important"}
            and not draft.attribute
            and not {"part", "quote"}.intersection(facts[rank])
        ):
            refs = facts[rank]["evidence"]
            parts = [evidence[n] for n in (refs if isinstance(refs, list) else [refs])]
            draft = replace(
                draft, topic_links=topic_links(topics[rank], draft.text, parts)
            )
        drafts.append(draft)
    # Only the authenticated sender of an input can supply a display name.
    # Equal nicknames stay distinguishable. Never send the mapping to the LLM.
    drafts = _render_authors(drafts, evidence)
    stats.selected = len({ref for draft in drafts for ref in draft.evidence_ids})
    return drafts


def _render_authors(drafts: list[Draft], evidence: dict[int, Message]) -> list[Draft]:
    """Render trusted nicknames locally without using them as identity keys."""
    sources = {m.id: m for m in evidence.values()}
    labels: dict[str, set[str]] = {}
    for msg in sources.values():
        if msg.identity and msg.role == "user" and msg.label:
            label = speaker_label(msg.label, msg.identity.user_id)
            if label:
                labels.setdefault(msg.actor or "对方", set()).add(label.casefold())
    repeated = Counter(name for choices in labels.values() for name in choices)
    result = []
    for draft in drafts:
        user_turns = [
            sources[n] for n in draft.origin_ids if sources[n].role in {"user", "image"}
        ]
        actors = {m.actor or "对方": m for m in user_turns}
        names = {
            actor: label
            for actor, msg in actors.items()
            if msg.identity
            and (label := speaker_label(msg.label, msg.identity.user_id))
            and repeated[label.casefold()] == 1
        }
        author = names.get(next(iter(actors)), "") if len(actors) == 1 else ""
        # Offsets come from substitutions of verified IDs, never a nickname
        # lookup in the finished sentence. Identical labels remain distinct.
        spans: dict[str, tuple[int, int, int]] = {}
        rendered = ""
        cursor = 0
        for match in ACTOR.finditer(draft.text):
            source = actors[match[0]]
            display = names.get(match[0]) or (
                f"用户（{source.sender_id}）"
                if source.identity and source.identity.group_id
                else "对方"
            )
            rendered += draft.text[cursor : match.start()]
            start = len(rendered)
            rendered += display
            spans.setdefault(match[0], (source.id, start, len(rendered)))
            cursor = match.end()
        rendered += draft.text[cursor:]
        if author and not spans and rendered.startswith("对方"):
            rendered = author + rendered[len("对方") :]
        target = draft.subject_name
        if draft.subject == "self" and author:
            target = author
            if not rendered.startswith(author) and not spans:
                predicate = re.sub(r"^(?:我(?!们)|对方)", "", rendered)
                if draft.kind == "profile" and predicate.startswith(
                    ("名字", "生日", "职业", "昵称", "姓名")
                ):
                    predicate = "的" + predicate
                rendered = author + predicate
            elif rendered.startswith(author + "自述"):
                rendered = author + rendered[len(author) + 2 :].removeprefix("自己")
        elif draft.subject == "interaction" and author and rendered.startswith(author):
            target = author
        elif draft.subject == "reported" and author and not rendered.startswith(author):
            rendered = author + "提到" + rendered
        if (
            len(rendered) > 2000
            or clean(rendered) != rendered
            or ACTOR.search(rendered)
        ):
            raise UnboundCandidate("Unsafe rendered speaker")
        result.append(
            replace(
                draft,
                text=rendered,
                subject_name=target,
                speaker_spans=tuple(spans.values())
                if len(actors) > 1 and draft.evidence_ids
                else (),
                value=rendered[:128]
                if draft.kind == "plan" and draft.value == draft.text[:128]
                else draft.value,
            )
        )
    return result


def _window(messages: list[Message]) -> tuple[list[dict[str, Any]], dict[int, Message]]:
    """Assign prompt-local numbers while retaining a single durable source per message."""
    evidence: dict[int, Message] = {}
    refs: dict[str, int] = {}
    rows: list[dict[str, Any]] = []
    targets = {
        digest("mention", m.sender_id): m.sender_id
        for m in messages
        if m.identity and m.identity.group_id and m.role == "user"
    }
    actors: dict[str, str] = {}
    # Bound the extra input space independently of the length of pasted text.
    # Excerpts share the real timestamp, sender, authorization and storage ID.
    remaining = 128 - len(messages)
    for msg in messages:
        sent = local_time(msg.at, msg.zone)
        first = len(evidence) + 1
        row: dict[str, Any] = {
            "role": msg.role,
            "date": sent.isoformat(timespec="seconds"),
            "weekday": "星期" + "一二三四五六日"[sent.weekday()],
        }
        if not msg.clock_known:
            row["date_source"] = "接收时间，保留相对日期"
        if identity := msg.identity:
            row.update(sender_id=msg.sender_id, group_id=identity.group_id)
            # These internal markers never enter prompts or storage. They keep
            # opaque IDs out of the date, number and polarity checks.
            if msg.role in {"user", "image"}:
                marker = actors.setdefault(msg.sender_id, f"⟦{first}⟧")
                msg = replace(msg, actor=marker)
            if identity.group_id:
                if msg.mention == "我":
                    row["to"] = "我"
                elif msg.mention in targets:
                    row["to"] = targets[msg.mention]
        sections: list[str] = []
        if remaining > 0 and len(msg.text) > 200 and msg.role == "user":
            lines = msg.text.splitlines()
            if len(lines) == 1:
                lines = re.split(r"(?<=[。！？；])\s*", msg.text)
            # Keep continuations and standalone dates next to their context.
            for line in lines:
                line = line.strip()
                if not collectible(line, msg.role):
                    continue
                if sections and (
                    sections[-1].endswith(("：", ":"))
                    or len(sections[-1]) <= 48
                    and time_phrases(sections[-1]) == (sections[-1],)
                ):
                    sections[-1] += "\n" + line
                else:
                    sections.append(line)
            if not sections:
                continue
            if len(sections) == 1:
                msg = replace(msg, text=sections[0])
        if msg.reply_to and refs.get(msg.reply_to):
            row["reply_to"] = refs[msg.reply_to]
        if msg.role != "image" and msg.key:
            refs[msg.key] = 0 if msg.key in refs else first
        if len(sections) > 1:
            step = max(1, math.ceil(len(sections) / (remaining + 1)))
            row["passages"] = []
            for start in range(0, len(sections), step):
                n = len(evidence) + 1
                body = "\n".join(sections[start : start + step])
                evidence[n] = replace(msg, text=body)
                row["passages"].append({"n": n, "text": body})
            remaining -= len(row["passages"]) - 1
        else:
            evidence[first] = msg
            row.update(n=first, text=msg.text)
        rows.append(row)
    return rows, evidence


async def extract(
    messages: list[Message],
    config: Settings,
    llm: Callable[[str], Awaitable[str]] | None,
    *,
    stats: ExtractionStats | None = None,
) -> list[Draft]:
    """Ask the model once about an authorized window. Never infer automatic facts locally.

    Args:
        messages: A homogeneous chronological window loaded from durable storage.
        config: Current policy and prompt settings.
        llm: The host provider bound to this job.
        stats: Optional counters containing no message text.

    Returns:
        Approved concise facts and event summaries. An empty
        result from a valid decision is final.

    Raises:
        ReviewUnavailable: The queue must retry a failed or malformed decision.
    """
    stats = stats or ExtractionStats()
    submitted: list[Message] = []
    explicit = []
    for original in messages:
        if not collectible(original.text, original.role):
            continue
        if original.role == "image" and not config.get("image_captions", True):
            continue
        if original.role == "assistant" and (
            not original.reply_to or not config.get("capture_replies", True)
        ):
            continue
        msg = replace(original, text=clean(original.text))
        if msg.role == "user" and explicit_body(msg.text) is not None:
            explicit.append(manual(msg))
        else:
            submitted.append(msg)
    rows, evidence = _window(submitted)
    stats.submitted = len(rows)
    if not evidence:
        stats.model_status = "no_evidence"
        return explicit
    if llm is None or not config.get("use_llm", True):
        stats.model_status = "unavailable"
        raise ReviewUnavailable("ReviewProvider")
    prompt = extraction_prompt(config, rows)
    stats.attempts += 1
    try:
        response = await llm(prompt)
    except OutputTruncated as exc:
        stats.model_status = "truncated"
        raise ReviewUnavailable("ReviewTruncated") from exc
    except Exception as exc:
        stats.model_status = "provider_error"
        reason = "ReviewTimeout" if isinstance(exc, TimeoutError) else "ReviewProvider"
        raise ReviewUnavailable(reason) from exc
    try:
        drafts = _parse(response, evidence, config, stats)
    except (ValueError, OverflowError, RecursionError) as exc:
        stats.model_status = "invalid_response"
        if not isinstance(response, str) or not response.strip():
            reason = "ReviewEmpty"
        elif isinstance(exc, UnboundCandidate):
            reason = "ReviewEvidence"
        elif isinstance(exc, (json.JSONDecodeError, RecursionError)):
            reason = "ReviewJSON"
        else:
            reason = "ReviewSchema"
        # Never stringify a provider reply, a JSON fragment or a dynamic key
        # into a log. Only fixed, local parser outcomes may cross this boundary.
        detail = {
            "Duplicate model field": "duplicate_field",
            "Invalid candidate score": "score",
            "Invalid JSON fence": "envelope",
            "Invalid event list": "event_list",
            "Invalid result schema": "envelope",
            "Invalid fact count": "item_list",
            "Invalid memory kind": "kind",
            "Invalid message reference": "references",
            "Unknown or rejected source": "references",
            "Invalid fact schema": "fields",
            "Invalid window note": "window_fields",
            "Invalid moment schema": "event_fields",
            "Forbidden authority fields": "authority",
            "No valid source remains": "no_supported_candidate",
        }.get(
            str(exc),
            "invalid_item" if reason in {"ReviewSchema", "ReviewEvidence"} else "",
        )
        raise ReviewUnavailable(reason, detail, dict(stats.reasons)) from exc
    stats.model_status = "ok"
    return explicit + drafts
