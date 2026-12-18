"""Offline segmentation and cached estimates from the host token counter."""

import re
import sys
import unicodedata
from collections import OrderedDict
from hashlib import blake2b
from threading import Lock
from typing import Any

# Importing AstrBot starts host configuration. Standalone evaluation must never
# boot the host or touch any installation's native settings.
_counter: Any = None
if "astrbot.core" in sys.modules:
    from astrbot.core.agent.context.token_counter import EstimateTokenCounter
    from astrbot.core.agent.message import Message

    _counter = EstimateTokenCounter()

_estimates: OrderedDict[bytes, int] = OrderedDict()
_guard = Lock()
_checks = _hits = 0

_RUN = re.compile(
    r"[\u3400-\u9fff\uf900-\ufaff\U00020000-\U000323af]+"
    r"|[a-z0-9]+|[^\W_\u3400-\u9fff\uf900-\ufaff\U00020000-\U000323af]+"
)
_CJK = re.compile(r"[\u3400-\u9fff\uf900-\ufaff\U00020000-\U000323af]")


def normalize(text: str) -> str:
    """Fold case and compatibility characters consistently for indexing and queries."""
    return unicodedata.normalize("NFKC", text).casefold()


def terms(text: str, *, singles: bool = False) -> tuple[str, ...]:
    """Build ordered, unique word features without a mutable dictionary.

    Args:
        text: Input in one or more languages.
        singles: Also keep individual Han characters for single-character names
            and topics in the inverted index.

    Returns:
        Han bigrams and other word runs in their order of occurrence.
    """
    words: dict[str, None] = {}
    for run in _RUN.findall(normalize(text)):
        if _CJK.match(run):
            words.update(dict.fromkeys(run[i : i + 2] for i in range(len(run) - 1)))
            if singles or len(run) == 1:
                words.update(dict.fromkeys(run))
        else:
            words[run[:96]] = None
    return tuple(words)


def estimate_info() -> dict[str, Any]:
    """Describe the process-local estimate cache separately from provider billing."""
    with _guard:
        return {
            "source": "AstrBot" if _counter is not None else "UTF-8",
            "hits": _hits,
            "checks": _checks,
        }


def count_tokens(text: str) -> int:
    """Estimate text via the host, keeping only digests and counts in a bounded LRU.

    Args:
        text: Final plain text without external chat framing.

    Returns:
        Host estimate for one text part, or a byte ceiling in offline tools.
    """
    global _checks, _hits
    if not text:
        return 0
    encoded = text.encode("utf-8", errors="replace")
    if _counter is None:
        return len(encoded)
    key = blake2b(encoded, digest_size=20).digest()
    with _guard:
        _checks += 1
        cached = _estimates.get(key)
        if cached is not None:
            _estimates.move_to_end(key)
            _hits += 1
            return cached
    total = max(1, _counter.count_tokens([Message(role="user", content=text)]))
    with _guard:
        _estimates[key] = total
        if len(_estimates) > 2048:
            _estimates.popitem(last=False)
    return total


def truncate_tokens(text: str, budget: int) -> str:
    """Keep a complete Unicode prefix within the same accounting convention."""
    if budget <= 0:
        return ""
    if _counter is None:
        return text.encode("utf-8", errors="replace")[:budget].decode(
            "utf-8", errors="ignore"
        )
    if count_tokens(text) <= budget:
        return text
    low, high = 0, len(text)
    while low + 1 < high:
        mid = (low + high) // 2
        if count_tokens(text[:mid]) <= budget:
            low = mid
        else:
            high = mid
    return text[:low]
