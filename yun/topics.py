"""Exact, source-bound search keys for names omitted by a concise scene."""

import re
import unicodedata
from collections.abc import Sequence
from hashlib import blake2b
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .write.types import Message

_NAME = re.compile(r"[a-z][a-z0-9]{2,31}|[\u3400-\u9fff]{2,8}")
_RUN = re.compile(r"[\u3400-\u9fff]{3,}")


def _normalize(value: str) -> str:
    return unicodedata.normalize("NFKC", value).casefold()


def fingerprint(term: str) -> bytes:
    """Index a normalized name without keeping a second text field."""
    return blake2b(term.encode(), digest_size=16, person=b"yunjian-topic").digest()


def contains(text: str, term: str) -> bool:
    """Require a literal name, including identifier boundaries for Latin names."""
    if not _NAME.fullmatch(term):
        return False
    value = _normalize(text)
    if term.isascii():
        return bool(re.search(rf"(?<![a-z0-9]){term}(?![a-z0-9])", value))
    return term in value


def topic_links(
    proposals: object, summary: str, parts: Sequence["Message"]
) -> tuple[tuple[int, str], ...]:
    """Bind at most three optional topic names to selected source fragments.

    Args:
        proposals: Advisory terms from the extraction response.
        summary: The accepted scene, already indexed separately.
        parts: Only the exact excerpts selected for this scene.

    Returns:
        Transient source IDs and terms to recheck inside the write transaction.
    """
    if isinstance(proposals, str):
        proposals = re.split(r"[,，、]", proposals[:128])
    if not isinstance(proposals, list):
        return ()
    people = {
        _normalize(s) for part in parts for s in (part.sender_id, part.label) if s
    }
    chosen: dict[str, int] = {}
    for item in proposals[:12]:
        if not isinstance(item, str) or len(item) > 48:
            continue
        term = _normalize(item.strip())
        if (
            not _NAME.fullmatch(term)
            or term in people
            or term in chosen
            or contains(summary, term)
        ):
            continue
        for part in parts:
            if contains(part.text, term):
                chosen[term] = part.id
                break
        if len(chosen) == 3:
            break
    return tuple((eid, term) for term, eid in chosen.items())


def probes(
    text: str, words: frozenset[str], anchors: tuple[str, ...]
) -> tuple[tuple[bytes, str], ...]:
    """Build bounded probes from the normalized question, never from stored prose.

    Args:
        text: Normalized topic after removing question and date markers.
        words: Specific lexical cues, excluding generic and stop words.
        anchors: Literal titles and project names.

    Returns:
        Digest and query-side label pairs for exact lookups.
    """
    names = dict.fromkeys(t for t in (*anchors, *sorted(words)) if _NAME.fullmatch(t))
    for run in _RUN.findall(text[:160]):
        for start in range(len(run) - 2):
            if run[start : start + 2] not in words:
                continue
            for size in range(3, min(8, len(run) - start) + 1):
                names[run[start : start + size]] = None
            if len(names) >= 96:
                break
        if len(names) >= 96:
            break
    return tuple((fingerprint(term), term) for term in list(names)[:96])
