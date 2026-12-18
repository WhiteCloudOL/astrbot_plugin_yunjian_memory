"""Bind concise model notes to selected sources without admitting generated claims."""

import re
import unicodedata
from collections.abc import Sequence
from typing import Any

from .dates import time_phrases
from .quality import clean, collectible


class UnboundCandidate(ValueError):
    """An individual source, attribution, or rendering failed authentication."""


# Function words can join source fragments. Names, quantities and content words
# must come from the corresponding speaker's own selected evidence.
_JOINERS = frozenset(
    "的了和与并也及又再而但仍还在时后中被把为于对因由到从着过得地是与这次其有且比"
    "先接随后来最终目前当时提及表示说回应回复谈起问作做进行一次期间正在一起更很"
)
_WORD = re.compile(r"[a-z0-9]+(?:[._:@/+%-][a-z0-9]+)*", re.I)
_MARKERS = re.compile(
    r"并未|尚未|没有|没能|不再|不想|不喜欢|未能|没|不|未|别|勿|从未|禁止|取消|拒绝|可能|也许|如果|假如|打算|计划|准备|希望|想要|预计|或许|据说|听说"
)
_NEGATIVE = re.compile(
    r"不|没|未|别|勿|禁止|无|拒绝|取消|否认|never|not|don't|doesn't|no\b", re.I
)
_QUALIFIER_IDIOMS = re.compile(
    r"([好可行是否愿要能想对去来])不\1|有没(?:有)?(?=\s*[？?]?$)|^没问题(?=[，,。！!])",
    re.M,
)
_SPEAKER_LABEL = re.compile(
    r"(?:^|[，,。;；【\[ ])(?:我回复|对方提到|自身回复|用户|助手|user|assistant|system)\s*[：:】\]]",
    re.I,
)
_SEPARATORS = re.compile(r"[\W_]+", re.UNICODE)


def _key(text: str) -> str:
    return _SEPARATORS.sub("", unicodedata.normalize("NFKC", text).casefold())


def synopsis(
    note: Any,
    sources: Sequence[str],
    *,
    polarity: int = 1,
    required: Sequence[str] = (),
) -> str:
    """Validate a model-selected compression against one side of an event.

    Args:
        note: Proposed short record, never interpreted as a command.
        sources: Exact authenticated excerpts of one speaker, in time order.
        polarity: Signed model label, checked independently of the note.
        required: Literal values and names on which structured fields depend.

    Returns:
        Clean prose with any unambiguous missing time qualifier restored.

    Raises:
        UnboundCandidate: The note is unsafe, a transcript, or ungrounded.
    """
    if not isinstance(note, str) or not 1 <= len(note) <= 200 or "\n" in note:
        raise UnboundCandidate("Expected a concise note")
    note = note.strip().rstrip("。！!；;.").strip()
    if (
        not collectible(note, "assistant")
        or clean(note) != note
        or _SPEAKER_LABEL.search(note)
        or any(s and s not in note for s in required)
    ):
        raise UnboundCandidate("Missing named support or unsafe note")
    original = "\n".join(sources)
    key = _key(note)
    words = {w.casefold() for w in _WORD.findall(original)}
    if any(w.casefold() not in words for w in _WORD.findall(note)):
        raise UnboundCandidate("Unknown name or number")
    parts = [_key(s) for s in sources]
    joined = "".join(parts)
    if (
        len(key) < 2
        or (len(key) >= 32 and key in joined)
        or (
            len(joined) >= 32
            and len(key) * 10 >= len(joined) * 9
            and any(key[i : i + 24] in joined for i in range(len(key) - 23))
        )
        or any(p and p in key and len(p) >= 18 for p in parts)
        or joined in key
        or key in parts
    ):
        raise UnboundCandidate("A transcript is not a synopsis")
    letters = set(joined)
    grammatical = re.sub(
        "对方|是否|帮忙|一起|答复|名字|姓名|称呼|昵称|偏好|爱好", "", key
    )
    # Allow conversational connectors only when the source actually contains
    # the corresponding wording. Never supply a speaker, outcome or consent.
    for connector, anchors in (
        ("感谢", ("多谢", "幸亏", "多亏", "谢谢", "感激")),
        ("提议", ("一起", "要不要", "不如", "能不能")),
        ("询问", ("吗", "呢", "？", "?")),
    ):
        if any(anchor in original for anchor in anchors):
            grammatical = grammatical.replace(connector, "")
    if set(grammatical) - letters - _JOINERS:
        raise UnboundCandidate("Unverified content")
    if not any(key[i : i + 2] in p for p in parts for i in range(len(key) - 1)):
        raise UnboundCandidate("No matching source phrase")
    # A compressed note cannot turn a conditional, negative or tentative
    # statement into a new affirmative. The model can narrow its selection
    # to an independent clause instead of omitting a qualifier.
    # A standalone acknowledgement is not a negation of the following
    # clause. Keep every qualifier inside the actual statement.
    statement = _QUALIFIER_IDIOMS.sub("", original)
    claim = _QUALIFIER_IDIOMS.sub("", note)
    if (polarity < 0 or _NEGATIVE.search(statement)) and not _NEGATIVE.search(claim):
        raise UnboundCandidate("Lost negative qualifier")
    if _NEGATIVE.search(claim) and not _NEGATIVE.search(statement):
        raise UnboundCandidate("Invented negative qualifier")
    guarded = set(_MARKERS.findall(statement))
    if any(t not in note for t in guarded if t not in {"不", "没", "未", "别", "勿"}):
        raise UnboundCandidate("Lost condition or change of state")
    when = tuple(dict.fromkeys(t for s in sources for t in time_phrases(s)))
    # Adjacent answers may supply the calendar day and clock separately.
    if any(t not in original and t not in "".join(when) for t in time_phrases(note)):
        raise UnboundCandidate("Unverified calendar phrase")
    missing = [t for t in when if t not in note]
    if missing:
        # Only a single unambiguous qualifier can safely be reattached.
        # Never guess which of several events owns a missing date.
        if len(when) != 1 or len(missing[0]) > 48 or time_phrases(note):
            raise UnboundCandidate("Incomplete event timing")
        note = missing[0] + "，" + note
        if _key(note) in parts or _key(note) == joined:
            raise UnboundCandidate("Uncompressed event")
    if len(note) > 200:
        raise UnboundCandidate("Restored note exceeds the size limit")
    return note
