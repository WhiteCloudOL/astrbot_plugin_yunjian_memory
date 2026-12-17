"""Pure, wall-clock decay, state projection and reinforcement."""

import math
from collections.abc import Mapping
from datetime import date
from typing import Any

from .types import HALF_LIVES, Settings

_DAY = 86_400
_CREDIT = {"mention": 0.8, "confirm": 1.2, "recall": 0.45, "remember": 1.5, "use": 0.65}
_FINAL = {"superseded", "expired", "deleted"}


def _number(value: Any, default: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    return number if math.isfinite(number) else default


def _base_days(row: Mapping[str, Any], config: Settings) -> float:
    kind = str(row.get("kind", "fact"))
    default = HALF_LIVES.get(kind, HALF_LIVES["fact"])
    days = _number(config.get(f"half_{kind}"), default)
    return days if days > 0 else default


def _anchor(row: Mapping[str, Any]) -> float:
    # Respect the epoch (0) in deterministic simulations.
    return _number(row.get("reinforced_at"), _number(row.get("created_at"), 0.0))


def _ceiling(config: Settings) -> float:
    return min(64.0, max(1.0, _number(config.get("max_stability"), 8.0)))


def half_life(row: Mapping[str, Any], config: Settings) -> float:
    """Return the current half-life in days, or infinity for a pinned record."""
    if row.get("pinned"):
        return math.inf
    stability = min(_ceiling(config), max(1.0, _number(row.get("stability"), 1.0)))
    return _base_days(row, config) * stability


def activity(row: Mapping[str, Any], now: float, config: Settings) -> float:
    """Estimate retention from elapsed seconds, independently of factual validity.

    Args:
        row: Memory containing the last effective reinforcement time.
        now: Unix time of the observation or simulation.
        config: Type-specific half-lives and maximum stability.

    Returns:
        A retention value from zero to one. Authorization and validity remain
        separate checks, including for pinned facts.
    """
    age_days = max(0.0, now - _anchor(row)) / _DAY
    return 2.0 ** (-age_days / half_life(row, config))


def lifecycle(row: Mapping[str, Any], now: float, config: Settings) -> str:
    """Project a lifecycle state without writing it or reviving archived data."""
    state = str(row.get("state", "active"))
    if state in _FINAL:
        return state
    if _number(row.get("valid_to"), math.inf) <= now:
        return "expired"
    if state == "archived":
        return state
    retained = activity(row, now, config)
    if retained <= 0.03125:
        return "archived"
    if retained <= 0.125:
        return "dormant"
    if retained <= 0.5:
        return "fading"
    return "active"


def reinforce(
    row: Mapping[str, Any], now: float, reason: str, config: Settings
) -> dict[str, Any]:
    """Compute the mutation for an independently verified reinforcement.

    Args:
        row: Current authoritative record from a serialized write.
        now: Unix time of the evidence rather than the background job.
        reason: Explicit user activity. Mere retrieval is never an activity.
        config: Policy for the spacing curve and stability ceiling.

    Returns:
        A bounded update, or an empty dict if the event provides no new signal.
        The caller also deduplicates turns in the transaction.
    """
    weight = _CREDIT.get(reason)
    if weight is None or not math.isfinite(now):
        return {}
    if lifecycle(row, now, config) in _FINAL:
        return {}
    last = _anchor(row)
    elapsed = now - last
    if elapsed <= 0 or _number(row.get("valid_from"), -math.inf) > now:
        return {}

    # A burst of mentions should not reset the clock each time. A deliberate
    # confirmation can still matter soon after the initial claim.
    spacing_days = min(7.0, _base_days(row, config))
    if reason in {"mention", "recall", "use"} and elapsed < min(
        3600.0, spacing_days * _DAY / 8
    ):
        return {}
    try:
        crossed_day = date.fromtimestamp(last) != date.fromtimestamp(now)
    except (OSError, ValueError, OverflowError):
        return {}
    spacing = 1 - 2 ** (-elapsed / (_DAY * spacing_days))
    count = max(0, int(_number(row.get("reinforcements"), 0.0)))
    maximum = _ceiling(config)
    current = min(maximum, max(1.0, _number(row.get("stability"), 1.0)))
    room = (maximum - current) / max(1.0, maximum - 1.0)
    gain = weight * (0.2 + 0.8 * spacing) * (1.0 if crossed_day else 0.5)
    stability = min(maximum, current + gain * room / math.sqrt(1.0 + count))
    result: dict[str, Any] = {
        "reinforced_at": now,
        "stability": stability,
        "reinforcements": count + 1,
    }
    # An explicit archive is a visibility choice. Recovery is a separate action.
    if row.get("state") != "archived" or row.get("manual_archive") == 0:
        result["state"] = "active"
    return result
