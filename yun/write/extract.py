"""One model decision per durable window, with evidence-bound summaries."""

import json
import math
import re
from collections.abc import Awaitable, Callable
from typing import Any, TypeGuard

from ..config import DEFAULTS
from ..prompts import extraction_prompt
from .dates import event_time, local_time, time_phrases
from .local import manual
from .quality import clean, collectible, explicit_body
from .synopsis import UnboundCandidate, synopsis
from .types import KINDS, Draft, ExtractionStats, Message, Settings


class ReviewUnavailable(RuntimeError):
    """A required decision failed. Only a fixed diagnostic code may leave this stage."""

    def __init__(self, category: str = "ReviewUnavailable") -> None:
        super().__init__(category)
        self.category = category


_FACT_FIELDS = {
    "evidence",
    "quote",
    "note",
    "whole",
    "part",
    "about",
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


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    row: dict[str, Any] = {}
    for name, value in pairs:
        if name in row:
            raise ValueError("Duplicate model field")
        row[name] = value
    return row


def _score(value: Any) -> float:
    if (
        type(value) not in {float, int}
        or not math.isfinite(value)
        or not 0 <= value <= 1
    ):
        raise ValueError("Invalid candidate score")
    return float(value)


def _proposal(message: Message, item: dict, spans: list[tuple[int, int]]) -> Draft:
    """Map model labels to bounded data fields and authenticate an exact source span."""
    kind = item.get("kind")
    if (
        set(item) - _FACT_FIELDS
        or not isinstance(kind, str)
        or kind in {"core", "summary"}
    ):
        raise ValueError("Invalid fact schema")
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
            raise UnboundCandidate("Unknown clause")
    elif whole:
        quote = message.text
    if "quote" in item and item["quote"] != quote:
        raise UnboundCandidate("Conflicting excerpt")
    if kind not in KINDS or not isinstance(quote, str) or not 1 <= len(quote) <= 32768:
        raise UnboundCandidate("Unsupported type or excerpt length")
    text = quote.strip().rstrip("。；;！!.").strip()
    source = message.text
    start = source.find(text, offset)
    end = start + len(text)
    if (
        not text
        or not any(ch.isalnum() for ch in text)
        or start < 0
        or start
        and source[start - 1] not in _BOUNDARY
        or end < len(source)
        and source[end] not in _BOUNDARY
        or any(start < b and end > a for a, b in spans)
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
    if any(start < b and end > a for a, b in spans):
        raise UnboundCandidate("Overlapping temporal support")
    spans.append((start, end))

    attribute = item.get("attribute", "")
    value = item.get("value", "")
    polarity = item.get("polarity", 1)
    status = item.get("plan_status", "")
    historical = item.get("historical", False)
    when = item.get("time", "")
    if (
        type(polarity) is not int
        or polarity not in (-1, 1)
        or type(historical) is not bool
        or not isinstance(attribute, str)
        or not isinstance(status, str)
        or not isinstance(value, str)
        or len(value) > 128
        or value not in text
        or not isinstance(when, str)
        or len(when) > 40
        or when not in text
    ):
        raise UnboundCandidate("Unverified fact fields")
    about = item.get("about", "self")
    if about not in ("self", "third_party", "interaction"):
        raise UnboundCandidate("Unknown attribution")
    subject = {"self": "self", "third_party": "reported", "interaction": "interaction"}[
        about
    ]
    if message.role == "assistant":
        subject = "assistant"
    if subject != "self" and kind not in _EXPERIENCES:
        raise UnboundCandidate("Personal fields require a first-person source")
    if subject in {"reported", "assistant"} and (attribute or value or status):
        raise UnboundCandidate("Invalid source attribution")
    if kind in _SLOTS:
        if attribute not in _SLOTS[kind] or not value.strip():
            raise UnboundCandidate("Invalid fact attribute")
    elif kind == "plan":
        if (
            attribute not in {"", "plan"}
            or ("value" in item and not value.strip())
            or status not in {"pending", "completed", "cancelled", "unknown"}
        ):
            raise UnboundCandidate("Invalid plan status")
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
        raise UnboundCandidate("Unexpected plan status")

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
    event_at = event_time(text, message.at, status == "pending", zone=message.zone)
    text = synopsis(
        item.get("note"),
        [text],
        polarity=polarity,
        required=[value, *(name for name, _, _ in tags)],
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
        attribute=attribute,
        value=value,
        polarity=polarity,
        plan_status=status,
        importance=_score(item.get("importance")),
        confidence=confidence,
        event_at=event_at,
        valid_from=message.at,
        valid_to=message.at if historical else None,
        entities=tuple(dict.fromkeys(tags)),
        model_reviewed=True,
    )


def _parse(
    raw: str, evidence: dict[int, Message], config: Settings, stats: ExtractionStats
) -> list[Draft]:
    """Accept only data grounded in the submitted window, in source order."""
    if not isinstance(raw, str) or len(raw) > 65536:
        raise ValueError("Invalid model envelope")
    raw = raw.strip()
    if raw.startswith("```"):
        first, _, body = raw.partition("\n")
        if first.strip().lower() not in {"```json", "```"} or not body.endswith("```"):
            raise ValueError("Invalid JSON fence")
        raw = body[:-3].strip()
    data = json.loads(raw, object_pairs_hook=_unique)
    if not isinstance(data, dict) or set(data) - {
        "facts",
        "summary",
        "skip",
    }:
        raise ValueError("Invalid result schema")
    facts = data.get("facts")
    skip = data.get("skip", [])
    if not isinstance(facts, list) or len(facts) > 128:
        raise ValueError("Invalid fact count")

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
    invalid: set[int] = set()
    occupied = set(skip)
    selected: list[tuple[int, int, int, Draft]] = []
    groups = []
    for rank, item in enumerate(facts):
        if not isinstance(item, dict):
            raise ValueError("Invalid fact")
        n = item.get("evidence")
        kind = item.get("kind")
        single = n[0] if isinstance(n, list) and len(n) == 1 else n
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
            # Some providers include empty single-fact fields on every item.
            # No extra field can assign a role or authorize a structured edit.
            if item.get("entities") == []:
                item.pop("entities")
            if item.get("polarity") == 1 and type(item.get("polarity")) is int:
                item.pop("polarity")
            if item.get("historical") is False:
                item.pop("historical")
            if not config.get("auto_summary", True) or set(item) - fields:
                stats.summary_rejected = True
                continue
            groups.append((rank, item))
            continue
        if references(n, 16) and len(n) > 1 and set(item) <= _FACT_FIELDS:
            # Several IDs cannot confer a profile field, relationship or
            # commitment. Reject the item and keep unrelated valid topics.
            stats.summary_rejected = True
            continue
        if type(n) is not int or n not in evidence or n in skip:
            raise ValueError("Unknown or rejected source")
        used = spans.setdefault(n, [])
        try:
            draft = _proposal(evidence[n], item, used)
        except UnboundCandidate:
            invalid.add(n)
            continue
        if item["confidence"] < minimum:
            occupied.add(n)
            stats.model_filtered += 1
            continue
        selected.append((rank, n, used[-1][0], draft))
        # A grouping may replace whole, non-structured observations only.
        a, b = used[-1]
        if (
            draft.kind not in _EXPERIENCES
            or draft.attribute
            or draft.valid_to is not None
            or draft.polarity != 1
            or draft.subject == "reported"
            or a != 0
            or evidence[n].text[b:].strip("。；;！!. ")
        ):
            occupied.add(n)

    # A bad quote invalidates its siblings, never an unrelated topic.
    selected = [s for s in selected if s[1] not in invalid]
    occupied.update(invalid)
    for rank, item in groups:
        refs = item.get("evidence")
        if not references(refs, 16) or len(refs) < 2 or occupied.intersection(refs):
            stats.summary_rejected = True
            continue
        parts = [evidence[n] for n in sorted(refs)]
        roles = {m.role for m in parts}
        if (
            roles == {"user"}
            and item.get("reply")
            and item["kind"] == "summary"
            and len(refs) < 16
        ):
            # Some providers list only user IDs when returning a separate
            # reply. A unique delivery receipt can supply the missing ID.
            # Never pair by text, temporal proximity or a guessed speaker.
            keys = {m.key for m in parts if m.key}
            replies = [
                n
                for n, m in evidence.items()
                if m.role == "assistant" and m.reply_to in keys
            ]
            if (
                len(replies) == 1
                and replies[0] not in occupied
                and replies[0] not in spans
            ):
                refs = sorted([*refs, replies[0]])
                parts = [evidence[n] for n in refs]
                roles.add("assistant")
        confidence = _score(item.get("confidence"))
        importance = _score(item.get("importance"))
        if confidence < minimum:
            stats.model_filtered += 1
            continue
        when = item.get("time", "")
        if (
            "image" in roles
            or len({m.text for m in parts}) < 2
            or item.get("about") not in (None, "third_party", "interaction", "self")
            or not isinstance(when, str)
            or len(when) > 48
            or not any(when in m.text for m in parts)
        ):
            stats.summary_rejected = True
            continue
        attribute = item.get("attribute", "")
        value = item.get("value", "")
        status = item.get("plan_status", "")
        if (
            not isinstance(attribute, str)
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
            stats.summary_rejected = True
            continue
        # Authenticate the two speakers separately. A bad rendering of one
        # side must not turn the other into a fact attributed to that side.
        mixed = len(roles) > 1
        if not mixed and "reply" in item:
            stats.summary_rejected = True
            if roles != {"user"}:
                continue
        sides = {}
        for role in sorted(roles):
            try:
                sides[role] = synopsis(
                    item.get("reply" if mixed and role == "assistant" else "note"),
                    [m.text for m in parts if m.role == role],
                    required=[value],
                )
            except UnboundCandidate:
                stats.summary_rejected = True
        if len(sides) != len(roles):
            stats.omitted_parts += sum(m.role not in sides for m in parts)
        if not sides:
            continue
        refs = [n for n in refs if evidence[n].role in sides]
        parts = [evidence[n] for n in sorted(refs)]
        if when and not any(when in m.text for m in parts):
            continue
        if len(sides) == 2:
            subject = "dialogue"
            text = f"对方提到：{sides['user']}；我回复：{sides['assistant']}"
        else:
            subject = (
                "assistant"
                if "assistant" in sides
                else "reported"
                if item.get("about") == "third_party"
                else "interaction"
            )
            text = next(iter(sides.values()))
        occupied.update(refs)
        selected = [s for s in selected if s[1] not in refs]
        timed = next(
            (m for m in parts if (when in m.text if when else time_phrases(m.text))),
            None,
        )
        moment = parts[-1].at
        if timed:
            # Resolve the referenced day against the actual speaker's time.
            # Include an adjacent clock in the model note for split scheduling.
            basis = timed.text
            if (
                len(sides) == 1
                and len(time_phrases(timed.text)) == 1
                and all(p in text for p in time_phrases(timed.text))
            ):
                basis = text
            moment = event_time(basis, timed.at, status == "pending", zone=timed.zone)
        selected.append(
            (
                rank,
                min(refs),
                0,
                Draft(
                    text,
                    "summary" if len(parts) > 1 else "episode",
                    tuple(m.id for m in parts),
                    subject=subject,
                    attribute=attribute if not status else "",
                    value=value if not status else "",
                    plan_status=status,
                    importance=importance,
                    confidence=confidence,
                    event_at=moment,
                    valid_from=parts[-1].at,
                    model_reviewed=True,
                ),
            )
        )
    stats.invalid_sources = len(invalid)
    if not selected and (invalid or stats.summary_rejected):
        raise UnboundCandidate("No valid source remains")
    # Model priority decides overflow. Apply the survivors in chronological
    # order so a later revision is never overwritten by its predecessor.
    stats.limited = max(0, len(selected) - limit)
    ranked = sorted(selected, key=lambda s: s[0])[:limit]
    drafts = [s[3] for s in sorted(ranked, key=lambda s: s[1:3])]
    stats.selected = len({ref for draft in drafts for ref in draft.evidence_ids})
    return drafts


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
    evidence: dict[int, Message] = {}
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
        msg = Message(
            original.id,
            clean(original.text),
            original.at,
            original.role,
            original.reply_to,
            original.provider,
            original.key,
            original.zone,
            original.capture_scope,
        )
        if msg.role == "user" and explicit_body(msg.text) is not None:
            explicit.append(manual(msg))
        else:
            evidence[len(evidence) + 1] = msg
    stats.submitted = len(evidence)
    if not evidence:
        stats.model_status = "no_evidence"
        return explicit
    if llm is None or not config.get("use_llm", True):
        stats.model_status = "unavailable"
        raise ReviewUnavailable("ReviewProvider")
    user_refs = {m.key: n for n, m in evidence.items() if m.role == "user" and m.key}
    rows = []
    for n, msg in evidence.items():
        sent = local_time(msg.at, msg.zone)
        rows.append(
            {
                "n": n,
                **(
                    {"reply_to": user_refs[msg.reply_to]}
                    if msg.role == "assistant" and msg.reply_to in user_refs
                    else {}
                ),
                "role": msg.role,
                "date": sent.isoformat(timespec="seconds"),
                "weekday": "星期" + "一二三四五六日"[sent.weekday()],
                "text": msg.text,
            }
        )
    prompt = extraction_prompt(config, rows)
    stats.attempts += 1
    try:
        response = await llm(prompt)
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
        raise ReviewUnavailable(reason) from exc
    stats.model_status = "ok"
    return explicit + drafts
