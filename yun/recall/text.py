"""Offline word segmentation and conservative prompt accounting."""

import re
import unicodedata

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


def count_tokens(text: str) -> int:
    """Estimate an upper budget for byte-fallback tokenizers, excluding host frames.

    No model vocabulary or tokenizer is downloaded. The estimate deliberately
    assumes zero byte merges, including for ASCII and formatting markup.
    """
    return len(text.encode("utf-8", errors="replace"))


def truncate_tokens(text: str, budget: int) -> str:
    """Return a UTF-8-safe prefix within the same conservative byte budget."""
    return text.encode("utf-8", errors="replace")[: max(0, budget)].decode(
        "utf-8", errors="ignore"
    )
