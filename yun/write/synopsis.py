"""Validate optional citations separately from the wording of a memory."""

import re
import unicodedata
from collections.abc import Sequence
from itertools import pairwise
from typing import Any

from .dates import source_time, time_phrases, time_spans
from .quality import clean, collectible
from .types import Message


class UnboundCandidate(ValueError):
    """An individual source, attribution, or rendering failed authentication."""

    def __init__(self, message: str, reason: str = "content") -> None:
        super().__init__(message)
        self.reason = reason


class DoubtfulScene(UnboundCandidate):
    """A locally inconsistent description to omit without retrying the window."""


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
_PROGRESS_TAIL = re.compile(
    r"[，,；;。](?:目前|现在|到时|截至目前)?(?:尚未|还没(?:有)?|未)"
    r"(?:完成|落实|执行|实现|[一-龥]{1,3}完)(?:该计划|此事|任务)?$"
)
_INTENT = re.compile(
    r"打算|准备|计划|预计|争取|将会|想要|约好|答应|(?:明天|后天|明晚|周[一二三四五六日末]|下周|下月)要|\bplan(?:ning)? to\b",
    re.I,
)
_CONFIRMED = re.compile(
    r"成功|完成了|搞定|办妥|(?:完|好|交|发|到|成)了|"
    r"(?:已(?:经)?|终于|刚刚?|如期|实际)(?:完成|提交|交付|解决|落实|[写做交办]完|办好)|"
    r"\b(?:did|done|finished|completed)\b",
    re.I,
)
ACTOR = re.compile(r"⟦\d{1,3}⟧")
_HELPER = re.compile(
    r"(?:^|[，,。！! ])我(?:刚刚?|已经|来|可以|能|会)?(?:帮(?:助)?|协助|替)你"
)
_RECIPIENT = re.compile(
    r"(?:谢谢|多谢|感谢|麻烦|辛苦|能否|能不能|请)你(?:来)?(?:帮(?:助)?|协助|替)我"
)
_DIRECTION = re.compile(
    rf"({ACTOR.pattern})(?:主动|曾经|已经|热心|耐心|答应)?(?:帮(?:助)?|协助|替)了?({ACTOR.pattern})"
)
_FILLER = _JOINERS.union("你您我他她它们都给帮好谢谢了就一起个着呀呢啦吧嘛啊去来")
_SENDER = re.compile(
    r"[@＠]\s*[{｛]([^{}\n｛｝]{1,256})[}｝]"
    r"|[\[【](?:sender_id|uid|id)\s*[:：=]\s*([^\]】\n]{1,256})[\]】]"
    r"|(?:用户|群友|发言者)(?:ID)?\s*[(（]([^()（）\n]{1,256})[)）]"
    r"|<@!?([0-9]{4,24})>|[\[【]@?([0-9]{4,24})[\]】]"
    r"|(?:[@＠]|用户(?:ID)?[：: ]*|群友|发言者)\s*([0-9]{4,24})(?![0-9])",
    re.I,
)
_UNBOUND = re.compile(
    r"[@＠]\s*[{｛]|[⟦⟧]|(?:群友|成员|用户|说话人|发言者)\s*[A-Z]{1,2}(?![a-z0-9])",
    re.I,
)
_SPEAKER_LABEL = re.compile(
    r"(?:^|[，,。;；【\[ ])(?:群友[A-Z]{1,2}|我回复|对方提到|自身回复|用户|助手|user|assistant|system)\s*[：:】\]]",
    re.I,
)
_SEPARATORS = re.compile(r"[\W_]+", re.UNICODE)


def _key(text: str) -> str:
    return _SEPARATORS.sub("", unicodedata.normalize("NFKC", text).casefold())


def _check_scene(note: str, speakers: Sequence[Message]) -> None:
    """Use only strong contradictions, never a minimum text similarity."""
    actors = set(ACTOR.findall(note))
    turns = [m for m in speakers if m.actor in actors]
    if len(actors) == 2:
        helpers = {m.actor for m in turns if _HELPER.search(m.text)}
        recipients = {m.actor for m in turns if _RECIPIENT.search(m.text)}
        if len(helpers) == len(recipients) == 1 and helpers.isdisjoint(recipients):
            directions = _DIRECTION.findall(note)
            for helper, recipient in directions:
                if helper in recipients and recipient in helpers:
                    raise DoubtfulScene("Contradictory participant roles", "identity")
            # Two speakers independently support the same interaction. The
            # description of the object can be entirely paraphrased.
            if any(a in helpers and b in recipients for a, b in directions):
                return
    # Ignore names, dates and conversational filler. A single shared content
    # character is enough, and very short exchanges may be wholly rephrased.
    original = "\n".join(m.text for m in speakers)
    prose = ACTOR.sub("", note)
    for phrase in time_phrases(prose):
        prose = prose.replace(phrase, "")
    terms = set(_key(prose)) - _FILLER
    if len(terms) >= 3:
        times = time_phrases(original)
        content = original
        for phrase in times:
            content = content.replace(phrase, "")
        source_terms = set(_key(content)) - _FILLER
        if times and len(source_terms) >= 3 and terms.isdisjoint(source_terms):
            raise UnboundCandidate("Only the calendar expression matches", "topic")
        if (
            len(original) >= 12
            and len(source_terms) >= 4
            and terms.isdisjoint(source_terms)
        ):
            raise DoubtfulScene("Unrelated event", "topic")


def synopsis(
    note: Any,
    sources: Sequence[str],
    *,
    polarity: int = 1,
    required: Sequence[str] = (),
    narrative: bool = False,
    speakers: Sequence[Message] = (),
    event_date: str | None = None,
    progress: str = "",
) -> str:
    """Check factual fields and the grounding of an event retold in new words.

    Args:
        note: Proposed short record, never interpreted as a command.
        sources: Authenticated excerpts, or none for an unattributed window note.
        polarity: Signed model label, checked independently of the note.
        required: Literal values and names on which structured fields depend.
        narrative: Allow new wording in a non-structured account of an event.
        speakers: Only the authenticated inputs referenced by this proposal.
        event_date: Selected event time, or None to retain single-fact timing.
        progress: The proposed plan status, checked against the selected turns.

    Returns:
        Clean prose with any unambiguous missing time qualifier restored.

    Raises:
        UnboundCandidate: The note is unsafe or ungrounded.
    """
    original = "\n".join(sources)
    if isinstance(note, list):
        # A corrective response may select verbatim phrases. Never infer a
        # replacement note locally or let fragments cross speaker boundaries.
        if not 1 <= len(note) <= 8:
            raise UnboundCandidate("Invalid phrase count")
        cursor = 0
        for part in note:
            if (
                not isinstance(part, str)
                or not 1 <= len(part) <= 200
                or clean(part) != part
                or "\n" in part
                or not any(ch.isalnum() for ch in part)
            ):
                raise UnboundCandidate("Invalid phrase")
            if sources:
                start = original.find(part, cursor)
                if start < 0:
                    raise UnboundCandidate("Missing or out-of-order phrase")
                cursor = start + len(part)
        note = "，".join(note)
    if not isinstance(note, str) or not 1 <= len(note) <= 4096:
        raise UnboundCandidate("Expected a concise note", "format")
    if "\n" in note or "\r" in note:
        lines = [line.strip() for line in note.splitlines() if line.strip()]
        if not narrative or not all(collectible(line, "assistant") for line in lines):
            raise UnboundCandidate("Unsafe multiline note", "format")
        note = " ".join(lines)
    note = note.strip().rstrip("。！!；;.").strip()
    if "⟦" in note or "⟧" in note:
        raise UnboundCandidate("Reserved speaker marker")
    actors: dict[str, str] = {}
    for m in speakers:
        if m.sender_id and (m.actor or m.role == "assistant"):
            name = m.actor or "我"
            if actors.setdefault(m.sender_id, name) != name:
                actors[m.sender_id] = ""

    def bind(match: re.Match[str]) -> str:
        sender = next(value for value in match.groups() if value).strip()
        marker = actors.get(sender)
        if not marker and sender not in actors:
            marker = actors.get(
                re.sub(r"^(?:sender_id|uid|id)\s*[:：=]\s*", "", sender, flags=re.I)
            )
        if not marker:
            raise UnboundCandidate("Speaker outside selected sources", "identity")
        return marker

    note = _SENDER.sub(bind, note)
    # The host can establish a source without an inline label, in particular
    # for a first-person reply. Do not require a verbatim bigram in a retelling.
    scene = (
        narrative
        and not any(required)
        and bool(speakers)
        and all(m.identity and m.role in ("user", "assistant") for m in speakers)
    )
    prose = ACTOR.sub(" ", note)
    limit = 320 if scene else 200
    if len(note) > limit or not any(c.isalnum() for c in prose):
        raise UnboundCandidate("Empty or oversized note", "format")
    if _UNBOUND.search(prose):
        raise UnboundCandidate("Missing or ambiguous speaker", "identity")
    if (
        _INTENT.search(original)
        and not _CONFIRMED.search(original)
        and (
            progress == "completed"
            or re.search(
                r"(?:已经|已|终于)(?:完成|落实|办完|写完|做完|提交|交付|解决)", note
            )
        )
    ):
        raise UnboundCandidate("An intention is not a completed action", "state")
    if progress == "pending" and not _NEGATIVE.search(original):
        # Only the plan was confirmed. Missing feedback is not evidence
        # that the person failed to carry it out.
        note = _PROGRESS_TAIL.sub("，尚未确认完成", note)
    prose = ACTOR.sub(" ", note)
    if (
        not collectible(note, "assistant")
        or clean(note) != note
        or _SPEAKER_LABEL.search(note)
        or any(s and s not in prose for s in required)
    ):
        raise UnboundCandidate("Missing named support or unsafe note")
    if scene or (not sources and ACTOR.search(note)):
        _check_scene(note, speakers)
    # A window-level note can still be checked against the selected input
    # window without treating every participant as the subject of the event.
    support = sources or [m.text for m in speakers]
    when = tuple(dict.fromkeys(t for s in support for t in time_phrases(s)))
    # Replace ranges from the end so a shorter alias cannot rewrite another
    # date or time in the same note. A substring alone is not evidence.
    for start, end in reversed(time_spans(note)):
        phrase = note[start:end].strip()
        if phrase in when or any(a + b == phrase for a, b in pairwise(when)):
            continue
        equivalent = source_time(phrase, speakers, pending=progress == "pending")
        if not equivalent or equivalent not in when:
            raise UnboundCandidate("Unverified calendar phrase", "time")
        note = note[:start] + note[start:end].replace(phrase, equivalent) + note[end:]
    if not sources:
        if len(note) > limit:
            raise UnboundCandidate("Restored note exceeds the size limit", "format")
        return note
    prose = ACTOR.sub(" ", note)
    # Account identifiers cannot supply evidence for a quantity or version.
    key = _key(prose)

    def tokens(text: str) -> set[str]:
        value = unicodedata.normalize("NFKC", text).casefold()
        value = re.sub(r"(?<=\d),(?=\d{3}(?:\D|$))", "", value)
        return {
            w.removeprefix("v") if re.fullmatch(r"v\d+(?:\.\d+)+", w) else w
            for w in _WORD.findall(value)
        }

    words = tokens(original)
    if any(
        w not in words and (not narrative or any(c.isdigit() for c in w))
        for w in tokens(prose)
    ):
        raise UnboundCandidate("Unknown name or number", "number")
    parts = [_key(s) for s in sources]
    joined = "".join(parts)
    # Compression is a model preference. Matching the source is valid evidence.
    letters = set(joined)
    grammatical = re.sub(
        "对方|自述|是否|帮忙|一起|答复|名字|姓名|称呼|昵称|偏好|爱好", "", key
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
    if not scene and set(grammatical) - letters - _JOINERS:
        # New wording is expected in an episode. A shared date by itself
        # does not establish that two accounts concern the same event.
        content = prose
        for phrase in when:
            content = content.replace(phrase, " ")
        # Pronouns and auxiliaries alone do not identify the subject. A
        # near-verbatim sentence with only a name swapped is not a paraphrase.
        content = re.sub(r"[你您我他她它们的了和是也在还都把给帮对去来]", " ", content)
        if len(parts) == 1 and len(key) == len(joined):
            mismatched = [i for i, c in enumerate(key) if c != joined[i]]
            if mismatched and mismatched[-1] - mismatched[0] < 2:
                raise UnboundCandidate("Unsupported substitution")
        if not narrative or not any(
            content[i : i + 2] in original
            for i in range(len(content) - 1)
            if content[i : i + 2].isalnum()
        ):
            raise UnboundCandidate("Unverified content")
    if (
        not scene
        and key not in parts
        and not any(key[i : i + 2] in p for p in parts for i in range(len(key) - 1))
    ):
        raise UnboundCandidate("No matching source phrase")
    # Negation in one turn need not apply to the whole exchange. Enforce
    # polarity on personal statements and near-verbatim claims, without
    # forcing every incidental negative from a window into the narrative.
    statement = _QUALIFIER_IDIOMS.sub("", original)
    claim = _QUALIFIER_IDIOMS.sub("", prose)
    if progress == "pending":
        claim = re.sub(r"(?:尚未|未|还没)确认(?:已|是否)?(?:完成|落实|执行)", "", claim)
    if scene and len(sources) == 1:
        # Compare a first-person clause with its retelling after removing
        # only the speaker prefix. An actor marker is not a change of meaning.
        before, after = (
            re.sub(r"^(?:对方|本人|我(?!们)|自己|自述)", "", _key(s))
            for s in (statement, claim)
        )
        if len(before) == len(after) and len(before) >= 5:
            changes = [i for i, c in enumerate(after) if before[i] != c]
            if (
                changes
                and changes[-1] - changes[0] < 2
                and before[: changes[0]].endswith(
                    ("去", "到", "住在", "来自", "前往", "抵达", "名叫")
                )
            ):
                raise DoubtfulScene("Substituted destination or name", "content")
        if bool(_NEGATIVE.search(statement)) != bool(_NEGATIVE.search(claim)):
            plain = {
                re.sub(
                    r"(?:并|还|尚|从|暂)?(?:没有|未能|没能|不|未|没)|已经|已|了", "", s
                )
                for s in (before, after)
            }
            if len(plain) == 1:
                raise DoubtfulScene("Reversed statement", "state")
    if (scene or (narrative and len(sources) > 1)) and polarity > 0:
        if bool(_NEGATIVE.search(statement)) != bool(_NEGATIVE.search(claim)):
            stripped = _key(_NEGATIVE.sub("", claim))
            if stripped and any(
                stripped == _key(_NEGATIVE.sub("", _QUALIFIER_IDIOMS.sub("", source)))
                for source in sources
            ):
                raise UnboundCandidate("Reversed statement", "state")
    else:
        if (polarity < 0 or _NEGATIVE.search(statement)) and not _NEGATIVE.search(
            claim
        ):
            raise UnboundCandidate("Lost negative qualifier", "state")
        if _NEGATIVE.search(claim) and not _NEGATIVE.search(statement):
            raise UnboundCandidate("Invented negative qualifier", "state")
    # Both forms express the same negation. Presence and polarity are
    # checked above, independently from longer conditions and intentions.
    guarded = set(_MARKERS.findall(statement.replace("没有", "没")))
    if not narrative and any(
        t not in note for t in guarded if t not in {"不", "没", "未", "别", "勿"}
    ):
        raise UnboundCandidate("Lost condition or change of state", "state")
    # A conversation can mention a different day as background, e.g. the
    # date of a file being compared. It does not date the whole encounter.
    if event_date is not None:
        when = (event_date,) if event_date else ()
    missing = [t for t in when if t not in prose]
    if missing:
        # Only a single unambiguous qualifier can safely be reattached.
        # Never guess which of several events owns a missing date.
        if len(when) != 1 or len(missing[0]) > 48 or time_phrases(prose):
            raise UnboundCandidate("Incomplete event timing", "time")
        note = missing[0] + "，" + note
    if len(note) > limit:
        raise UnboundCandidate("Restored note exceeds the size limit", "format")
    return note
