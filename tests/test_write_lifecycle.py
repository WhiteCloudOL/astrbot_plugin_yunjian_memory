"""Clock arithmetic, retention and independent reinforcement signals."""

import math
from datetime import datetime

import pytest

from yun.write import activity, half_life, lifecycle, reinforce

DAY = 86_400
AT = datetime(2026, 5, 4, 9).timestamp()
BASE = {"kind": "episode", "created_at": AT, "reinforced_at": AT, "state": "active"}


def test_lifecycle_boundaries_are_measured_from_last_evidence_without_mutation():
    row = {**BASE, "reinforced_at": AT + 6 * DAY, "stability": 2.5}
    anchor = row["reinforced_at"]
    policy = {"half_episode": 4}
    assert half_life(row, policy) == 10
    assert activity(row, AT, policy) == 1
    for days, strength, state in (
        (0, 1, "active"),
        (10, 0.5, "fading"),
        (30, 0.125, "dormant"),
        (50, 0.03125, "dormant"),
    ):
        instant = anchor + days * DAY
        assert activity(row, instant, policy) == pytest.approx(strength)
        assert lifecycle(row, instant, policy) == state
    assert row["state"] == "active" and row["reinforced_at"] == anchor


def test_a_pin_prevents_decay_but_cannot_resurrect_an_invalid_or_archived_fact():
    pinned = {**BASE, "pinned": 1}
    future = AT + 10000 * DAY
    assert math.isinf(half_life(pinned, {}))
    assert activity(pinned, future, {}) == 1
    assert lifecycle(pinned, future, {}) == "active"
    assert lifecycle({**pinned, "state": "archived"}, future, {}) == "deleted"
    assert lifecycle({**pinned, "valid_to": future}, future, {}) == "expired"
    old = {**pinned, "state": "superseded", "valid_to": AT + DAY}
    assert lifecycle(old, future, {}) == "superseded"
    assert not reinforce(old, future, "confirm", {})
    for manual in (0, 1):
        archived = {**BASE, "state": "archived", "manual_archive": manual}
        assert not reinforce(archived, future, "mention", {})


def test_retention_is_independent_of_decay_and_uses_the_correct_clock():
    policy = {"experience_days": 90, "summary_days": 90, "half_episode": 365}
    row = {**BASE, "reinforced_at": AT + 10 * DAY}
    assert lifecycle(row, AT + 99 * DAY, policy) == "active"
    assert lifecycle(row, AT + 100 * DAY, policy) == "deleted"
    assert not reinforce(row, AT + 100 * DAY, "confirm", policy)
    assert lifecycle({**row, "kind": "summary"}, AT + 90 * DAY, policy) == "deleted"
    for fields in (
        {"kind": "core"},
        {"kind": "profile"},
        {"kind": "plan"},
        {"plan_status": "pending"},
        {"pinned": True},
    ):
        assert lifecycle({**row, **fields}, AT + 10000 * DAY, policy) != "deleted"
    closed = {**row, "kind": "plan", "plan_status": "completed"}
    assert lifecycle(closed, AT + 100 * DAY, policy) == "deleted"


def test_passive_views_are_never_evidence_and_active_reinforcement_is_bounded():
    for reason in ("hit", "dashboard", "preview", "maintenance", "injection"):
        assert not reinforce(BASE, AT + DAY, reason, {})
    assert not reinforce(BASE, AT, "confirm", {})
    assert not reinforce(BASE, AT + 20, "mention", {})
    assert not reinforce(BASE, AT - DAY, "remember", {})
    policy = {"max_stability": 3.0}
    short = reinforce(BASE, AT + 7200, "mention", policy)
    spaced = reinforce(BASE, AT + 7 * DAY, "mention", policy)
    assert 1 < short["stability"] < spaced["stability"]
    row = dict(BASE)
    previous_gain = float("inf")
    for i in range(1, 50):
        old = float(row.get("stability", 1))
        row.update(reinforce(row, AT + i * 7 * DAY, "confirm", policy))
        gain = row["stability"] - old
        assert 0 <= gain < previous_gain
        previous_gain = gain
    assert row["reinforcements"] == 49 and 1 < row["stability"] <= 3
    assert half_life(row, policy) <= 90
