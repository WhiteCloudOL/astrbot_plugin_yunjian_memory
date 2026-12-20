"""Normalize model summaries and bind speaker IDs from the actual window."""

import re
from collections.abc import Sequence
from itertools import pairwise
from typing import Any

from .dates import source_time, time_phrases, time_spans
from .quality import clean, collectible
from .types import Message


class UnboundCandidate(ValueError):
    """A candidate cannot be safely rendered or bound to its sources."""

    def __init__(self, message: str, reason: str = "format") -> None:
        super().__init__(message)
        self.reason = reason


ACTOR = re.compile(r"⟦\d{1,3}⟧")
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


def synopsis(
    note: Any,
    sources: Sequence[str],
    *,
    speakers: Sequence[Message] = (),
    event_date: str | None = None,
    progress: str = "",
) -> str:
    """Accept the model's prose and bind explicit sender IDs to actual sources."""
    if isinstance(note, list):
        if not 1 <= len(note) <= 8 or not all(isinstance(part, str) for part in note):
            raise UnboundCandidate("Invalid phrase list")
        note = "，".join(note)
    if not isinstance(note, str) or not 1 <= len(note) <= 4096:
        raise UnboundCandidate("Expected a concise note")
    note = " ".join(line.strip() for line in note.splitlines() if line.strip())
    note = note.strip().rstrip("。！!；;.").strip()
    if "⟦" in note or "⟧" in note:
        raise UnboundCandidate("Reserved speaker marker", "identity")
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
    prose = ACTOR.sub(" ", note)
    if _UNBOUND.search(prose):
        raise UnboundCandidate("Missing or ambiguous speaker", "identity")
    if not any(c.isalnum() for c in prose) or not collectible(note, "assistant"):
        raise UnboundCandidate("Empty or unsafe note")
    # Normalize equivalent calendar expressions when possible. A model can
    # summarize or infer dates without repeating the original wording.
    support = sources or [m.text for m in speakers]
    when = tuple(dict.fromkeys(t for s in support for t in time_phrases(s)))
    for start, end in reversed(time_spans(note)):
        phrase = note[start:end].strip()
        if phrase in when or any(a + b == phrase for a, b in pairwise(when)):
            continue
        equivalent = source_time(phrase, speakers, pending=progress == "pending")
        if equivalent and equivalent in when:
            note = (
                note[:start] + note[start:end].replace(phrase, equivalent) + note[end:]
            )
    if (
        event_date
        and event_date not in note
        and not time_phrases(note)
        and len(event_date) <= 48
        and len(note) + len(event_date) < 320
    ):
        note = event_date + "，" + note
    # The prose is bounded by the provider output and storage limits.
    if len(note) > 1600 or clean(note) != note:
        raise UnboundCandidate("Oversized or unsafe note")
    return note
