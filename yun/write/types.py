"""Input and output records for a single, access-checked evidence batch."""

from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import unquote

from ..access import Identity

type Settings = Mapping[str, Any]

# Durations are measured in days. Permanent protection depends on the pin,
# so clearing a pin also restores a finite lifetime for a core memory.
HALF_LIVES = {
    "working": 1.0,
    "status": 0.5,
    "emotion": 14.0,
    "episode": 30.0,
    "preference": 180.0,
    "relation": 120.0,
    "important": 365.0,
    "core": 365.0,
    "fact": 180.0,
    "profile": 365.0,
    "plan": 30.0,
    "summary": 60.0,
}
KINDS = tuple(HALF_LIVES)


class ContextLimit(RuntimeError):
    """The complete input and requested output exceed the model context."""


class OutputTruncated(RuntimeError):
    """The provider explicitly reported an incomplete completion."""


@dataclass(slots=True)
class ExtractionStats:
    """Window request and candidate counts before database admission."""

    attempts: int = 0
    model_status: str = "not_permitted"
    model_facts: int = 0
    model_filtered: int = 0
    summary_rejected: bool = False
    invalid_sources: int = 0
    omitted_parts: int = 0
    submitted: int = 0
    selected: int = 0
    limited: int = 0
    covered: int = 0
    rejected: dict[int, str] = field(default_factory=dict)

    def reject(self, rank: int, reason: str) -> None:
        """Track the reason for an unsupported summary without its text."""
        self.summary_rejected = True
        self.rejected[rank] = reason

    @property
    def reasons(self) -> Counter[str]:
        """Count each rejected proposal once, regardless of its source count."""
        return Counter(self.rejected.values())


@dataclass(slots=True, frozen=True, repr=False)
class Message:
    """A source fragment, identified by the local evidence row."""

    id: int
    text: str
    at: float
    role: str = "user"
    reply_to: str = ""
    provider: str = ""
    key: str = ""
    zone: str = ""
    identity: Identity | None = None
    label: str = ""
    mention: str = ""
    actor: str = ""
    clock_known: bool = True

    @property
    def sender_id(self) -> str:
        """Return the actual sender, independent of the conversation owner."""
        if not self.identity:
            return ""
        if self.role == "assistant":
            return unquote(self.identity.bot_id.partition("@")[0])
        return self.identity.user_id


@dataclass(slots=True, frozen=True)
class Draft:
    """An evidence-backed proposal before the store resolves identity and versions.

    Each entity is (display name, node type, relation to this record). The
    subject is local to the writer and cannot confer any access rights.
    """

    text: str
    kind: str
    evidence_ids: tuple[int, ...]
    subject: str = "self"
    attribute: str = ""
    value: str = ""
    polarity: int = 1
    plan_status: str = ""
    importance: float = 0.5
    confidence: float = 0.85
    event_at: float | None = None
    valid_to: float | None = None
    entities: tuple[tuple[str, str, str], ...] = ()
    valid_from: float | None = None
    pinned: bool = False
    model_reviewed: bool = False
    # These IDs are a revocation dependency, never a claim about which
    # message contained a fact. Only the worker can supply this window.
    window_ids: tuple[int, ...] = ()
    # A display label, never an account selector or an access grant.
    subject_name: str = ""
    # Source row and half-open span of the speaker in the final summary.
    speaker_spans: tuple[tuple[int, int, int], ...] = ()
    # Short, verified terms in source fragments, not part of the summary.
    topic_links: tuple[tuple[int, str], ...] = ()
    # Precision and IANA zone for an unambiguous, source-anchored plan.
    target_time: tuple[str, str] | None = None

    @property
    def origin_ids(self) -> tuple[int, ...]:
        """Return the local IDs that must still be valid at commit time."""
        return self.window_ids or self.evidence_ids
