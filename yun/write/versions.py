"""Compare independent statements inside one authorized factual scope."""

import hashlib
import math
import re
import unicodedata
from collections.abc import Mapping
from typing import Any

from .dates import canonical_date, local_time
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


def _normalize(text: str) -> str:
    normalized = unicodedata.normalize("NFKC", text).casefold().strip()
    return _SPACE.sub(" ", _END.sub("", normalized))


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
) -> str:
    """Classify a pair without granting authority to vector proximity.

    Args:
        draft: A grounded proposal from the same owner and access partition.
        old: An existing memory in that partition.
        similarity: Optional compatible-model cosine used to suggest a link.
        zone: Calendar used to compare pending plans.
        candidate_key: Digest already computed by the writer or read from storage.

    Returns:
        duplicate for consolidation, supersede for a new effective version,
        historic for a delayed older version, related for a non-destructive
        link, or independent when no relationship is supported.
    """
    if old.get("state") in {"deleted", "expired", "superseded"}:
        return "independent"
    if draft.subject != old.get("subject", "self"):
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
        if draft.plan_status:
            if not same_value:
                return "related"
            if draft.plan_status == old.get("plan_status"):
                if draft.event_at is not None and old.get("event_at") is not None:
                    if (
                        local_time(draft.event_at, zone).date()
                        != local_time(old["event_at"], zone).date()
                    ):
                        return "related"
                return "duplicate"
            latest_plan = old.get("plan_status") if delayed else draft.plan_status
            prior_plan = draft.plan_status if delayed else old.get("plan_status")
            if latest_plan == "unknown" or (
                latest_plan == "pending" and prior_plan in {"completed", "cancelled"}
            ):
                return "related"
        elif draft.attribute in _UNIQUE or draft.attribute.startswith(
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
