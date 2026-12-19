"""Compare independent statements inside one authorized factual scope."""

import hashlib
import math
import re
import unicodedata
from collections.abc import Mapping
from typing import Any

from .dates import canonical_date, local_time, time_phrases
from .types import Draft

_END = re.compile(r"[，,。！!.、\s]+$")
_SPACE = re.compile(r"\s+")
_FAVORITE = re.compile(r"最(?:喜欢|爱|偏爱)|首选")
_MOVE = re.compile(
    r"(?:改(?:回|喝|吃|用|穿|叫|成|为|喜欢|玩|看)|换(?:成|用|喝|吃|为)|"
    r"现在只|以后(?:只|都)|只(?:喝|吃|用|喜欢)|取代|"
    r"\binstead\b|\bswitch(?:ed)?\s+to\b)",
    re.I,
)
_PERIODIC = {"working", "status", "emotion", "episode", "important", "plan", "summary"}
_UNIQUE = {
    "profile.name",
    "profile.address",
    "profile.birthday",
    "profile.city",
    "profile.job",
}
_RESCHEDULE = re.compile(
    r"(?:改期|改约|改到|改成|改为|改在|延到|延至|推迟|提前到|调整到|调整为|挪到|换到|"
    r"\breschedul(?:e|ed|ing)\b|\bmov(?:e|ed) to\b)",
    re.I,
)
_PLAN_PREFIX = re.compile(
    r"^(?:已经|已|决定|原定|原本|打算|计划|准备|安排|约好|预计|取消了?|完成了?|"
    r"将于|将要|将|要|在|于|把|了|的|[，,：:\s]){1,10}"
)
_PLAN_SUFFIX = re.compile(
    r"(?:的(?:计划|安排|约定)|已取消|已完成|尚未确认完成|[，,\s])+$"
)
_CANCEL = re.compile(
    r"取消|撤销|作废|放弃|不去|没去|不打算|不再|不做|不交|cancel(?:led|ed)?\b", re.I
)
_FINISH = re.compile(
    r"已|完成|搞定|办妥|交了|交完|做完|写完|结束|done\b|finished\b|completed\b", re.I
)


def _normalize(text: str) -> str:
    normalized = unicodedata.normalize("NFKC", text).casefold().strip()
    return _SPACE.sub(" ", _END.sub("", normalized))


def _action(text: str, name: str, value: str) -> str:
    """Compare the action, never the generated speaker name or a calendar label."""
    if value and value != text[:128]:
        text = value
    else:
        if name:
            text = text.removeprefix(name)
        text = re.sub(r"^(?:对方|用户（[^）]+）|我(?!们))", "", text)
    for phrase in time_phrases(text):
        text = text.replace(phrase, "")
    text = _PLAN_PREFIX.sub("", _RESCHEDULE.sub("", text))
    return _normalize(_PLAN_SUFFIX.sub("", text))


def _plan_decision(
    draft: Draft, old: Mapping[str, Any], delayed: bool, zone: str, support: str | None
) -> str:
    """Compare two authenticated single-speaker plans inside one origin."""
    previous = old.get("plan_status")
    if not previous or {draft.subject, old.get("subject")} - {"self", "interaction"}:
        return "independent"
    action = _action(draft.text, draft.subject_name, draft.value)
    if not action or action != _action(
        str(old.get("text", "")), old.get("subject_name", ""), old.get("value", "")
    ):
        return (
            "related"
            if draft.attribute and draft.attribute == old.get("attribute")
            else "independent"
        )
    latest, prior = (
        (previous, draft.plan_status) if delayed else (draft.plan_status, previous)
    )
    newest = old["text"] if delayed else support if support is not None else draft.text
    same_day = same_time = True
    if draft.event_at is not None and old.get("event_at") is not None:
        current = local_time(draft.event_at, zone)
        earlier = local_time(old["event_at"], zone)
        same_day = current.date() == earlier.date()
        same_time = int(draft.event_at // 60) == int(old["event_at"] // 60)
    if latest == prior:
        if same_time or (
            same_day
            and not draft.target_time
            and not old.get("target_time")
            and draft.event_at == draft.valid_from
            and old.get("event_at") == old.get("valid_from")
        ):
            return "duplicate"
        if latest != "pending" or not _RESCHEDULE.search(newest):
            return "related"
    elif prior != "pending" or latest not in {"completed", "cancelled"}:
        return "related"
    else:
        # A cancellation may specify a particular occurrence. A statement
        # without a target can close only a unique matching plan.
        at, said = (
            (old.get("event_at"), old.get("valid_from"))
            if delayed
            else (draft.event_at, draft.valid_from)
        )
        if at is not None and at != said:
            stamp = local_time(at, zone)
            if not same_day or ((stamp.hour or stamp.minute) and not same_time):
                return "related"
        marker = _CANCEL if latest == "cancelled" else _FINISH
        if not marker.search(newest) or re.search(
            r"(?:没(?:有)?|尚未|还没|未|不会|不打算)(?:取消|完成|撤销)", newest
        ):
            return "related"
    return "historic" if delayed else "supersede"


def dedup_key(draft: Draft, *, zone: str = "") -> str:
    """Return a content key for checking duplicates within the same owner scope.

    Args:
        draft: Candidate verified by the writer.
        zone: Calendar recorded with the original evidence.

    Returns:
        A stable digest that separates occurrences on different local days.
    """
    day = ""
    text = _normalize(draft.text)
    if draft.kind in _PERIODIC and draft.event_at is not None:
        local_day = local_time(draft.event_at, zone).date()
        day = local_day.isoformat()
        if draft.kind in {"episode", "important", "summary"}:
            text = canonical_date(text, local_day)
    payload = "\0".join(
        (
            _normalize(draft.subject),
            text,
            str(draft.polarity),
            draft.plan_status,
            day,
        )
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _changes_value(text: str, previous: str) -> bool:
    """Restrict targeted replacements to the explicitly withdrawn value."""
    action = _MOVE.search(text)
    if action is None:
        return False
    before = _normalize(text[: action.start()])
    # In "I no longer drink X, switched to Y", Z remains an independent
    # preference. A bare "switched to" expresses a slot-level correction.
    if re.search(
        r"不再|不[喝吃用穿]|不喜欢|以前|之前|曾经|原来|过去|不爱|不想", before
    ):
        return bool(
            previous
            and re.search(
                r"(?:喝|吃|用|穿|喜欢|爱|偏好|讨厌)\s*"
                + re.escape(previous)
                + r"\s*(?:了|啦)?$",
                before,
            )
        )
    return True


def decide(
    draft: Draft,
    old: Mapping[str, Any],
    similarity: float | None = None,
    *,
    zone: str = "",
    candidate_key: str = "",
    plan_support: str | None = None,
) -> str:
    """Classify a pair without granting authority to vector proximity.

    Args:
        draft: A grounded proposal from the same owner and access partition.
        old: An existing memory in that partition.
        similarity: Optional compatible-model cosine used to suggest a link.
        zone: Calendar used to compare pending plans.
        candidate_key: Digest already computed by the writer or read from storage.
        plan_support: Current speaker's source for checking a proposed plan change.

    Returns:
        duplicate for consolidation, supersede for a new effective version,
        historic for a delayed older version, related for a non-destructive
        link, or independent when no relationship is supported.
    """
    if old.get("state") in {"deleted", "expired", "superseded"}:
        return "independent"
    if draft.subject != old.get("subject", "self") and not draft.plan_status:
        return "independent"
    start = draft.valid_from if draft.valid_from is not None else draft.event_at
    old_start = old.get("valid_from")
    if old_start is None:
        old_start = old.get("created_at")
    delayed = start is not None and old_start is not None and start < old_start
    if draft.valid_to is not None or (
        old.get("valid_to") is not None
        and start is not None
        and old["valid_to"] <= start
    ):
        return "independent"
    if draft.plan_status:
        return _plan_decision(draft, old, delayed, zone, plan_support)
    if old.get("dedup_key") and old["dedup_key"] == (
        candidate_key or dedup_key(draft, zone=zone)
    ):
        return "duplicate"

    previous = _normalize(str(old.get("value") or ""))
    current = _normalize(draft.value)
    same_value = bool(previous and previous == current)
    opposed = draft.polarity != old.get("polarity", 1)
    # For late batches the *stored* statement may be the actual correction.
    newest = str(old.get("text", "")) if delayed else draft.text
    earlier = current if delayed else previous
    if draft.attribute and draft.attribute == old.get("attribute"):
        if draft.attribute in _UNIQUE or draft.attribute.startswith(
            ("preference.", "relation.", "fact.current.")
        ):
            if same_value and not opposed:
                return "duplicate"
            if not same_value and not (
                draft.polarity > 0
                and old.get("polarity", 1) > 0
                and (
                    draft.attribute in _UNIQUE
                    or draft.attribute.startswith("fact.current.")
                    or (
                        draft.attribute.startswith("relation.")
                        and re.search(r"现在|成为|变成", newest)
                    )
                    or _changes_value(newest, earlier)
                    or (
                        _FAVORITE.search(draft.text)
                        and _FAVORITE.search(str(old.get("text", "")))
                    )
                )
            ):
                return "related"
        else:
            return "related"
        if not previous or not current or draft.confidence < 0.7:
            return "related"
        if delayed:
            return "historic"
        return "supersede"

    if (
        not opposed
        and not draft.plan_status
        and not old.get("plan_status")
        and draft.kind not in _PERIODIC
        and old.get("kind") not in _PERIODIC
        and _normalize(draft.text) == _normalize(str(old.get("text", "")))
    ):
        return "duplicate"
    if (
        similarity is not None
        and math.isfinite(similarity)
        and 0.85 <= similarity <= 1.00001
    ):
        return "related"
    return "independent"
