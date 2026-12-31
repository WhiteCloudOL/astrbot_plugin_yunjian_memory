"""Exercise the administrator graph against committed, source-bound events."""

import json
import time
from dataclasses import replace
from types import SimpleNamespace

import pytest

from yun import queue
from yun.access import Access, Identity
from yun.admin import forms, library, people, stats, views
from yun.backup import Backups
from yun.config import DEFAULTS
from yun.db import initialize
from yun.ledger import revoke
from yun.maintenance import _reconcile, maintain, retention_page
from yun.records import erase, remember, source
from yun.schema import install_windows
from yun.write import Draft, extract

NOW = int(time.time()) - 600
FIRST = Identity(
    "demo", "one", "bot", "rain", "alice", "g1", "c1", "one:GroupMessage:g1"
)
SECOND = replace(FIRST, user_id="bob")
THIRD = replace(FIRST, user_id="carol")
ADMIN = Access(FIRST, DEFAULTS, admin=True)


async def _event(db, *, linked=True):
    def start(c):
        for i, (who, text) in enumerate(
            (
                (FIRST, "我帮你修好了打印机"),
                (SECOND, "谢谢你帮我修打印机"),
                (THIRD, "我买了一辆自行车"),
            )
        ):
            assert queue.capture(c, who, str(i), text, NOW + i, DEFAULTS, label="同名")
        assert queue.schedule(c, FIRST.window, NOW + 4, DEFAULTS, force=True)
        return queue.claim(c, extraction=True, now=NOW + 5, config=DEFAULTS)

    async def model(_):
        scene = (
            {"scene": "@{alice}帮@{bob}维修打印机", "evidence": [1, 2]}
            if linked
            else {"scene": "讨论了维修打印机的进展"}
        )
        return json.dumps({"events": [scene]})

    job = await db.write(start)
    drafts = await extract(job["messages"], DEFAULTS, model)
    assert (
        await db.write(
            lambda c: queue.commit_batch(c, job, drafts, DEFAULTS, now=NOW + 6)
        )
        == 1
    )
    return await db.read(lambda c: c.execute("SELECT id FROM memories").fetchone()[0])


def _note(c, who, index):
    msg = source(c, who, f"n-{index}", f"记录事项{index}", NOW + index, processed=True)
    return remember(
        c, who, Draft(msg.text, "episode", (msg.id,)), DEFAULTS, now=NOW + index
    )


async def test_batch_rejects_a_stale_selection_before_changing_any_rows(db):
    def exercise(c):
        mids = [_note(c, FIRST, i) for i in (1, 2)]
        page = library.listing(
            c, ADMIN, forms.Filters(sort="created_at", order="asc"), DEFAULTS, fts=True
        )
        items = views.compact("memories", page, "")["items"]
        assert [row["id"] for row in items] == mids
        revisions = [row["revision"] for row in items]
        edit = forms.Batch(ids=[mids[1]], revisions=revisions[1:], action="pin")
        library.batch(c, ADMIN, edit, DEFAULTS)
        for stale in (revisions, revisions[:1]):
            with pytest.raises(ValueError, match="已变化"):
                library.batch(
                    c,
                    ADMIN,
                    forms.Batch(
                        ids=mids, revisions=stale, action="delete", confirm=True
                    ),
                    DEFAULTS,
                )
        assert list(
            map(tuple, c.execute("SELECT id,pinned FROM memories ORDER BY id"))
        ) == [(mids[0], 0), (mids[1], 1)]

    await db.write(exercise)


async def test_concurrent_profile_edits_cannot_restore_a_previous_binding(db):
    def exercise(c):
        _note(c, FIRST, 1)
        origin = forms.Origin(
            **{k: getattr(FIRST, k) for k in forms.Origin.model_fields}
        )
        viewed = people.person(c, ADMIN, FIRST, DEFAULTS)["person"]
        draft = forms.Profile(
            identity=origin,
            profile_version=viewed["profile_version"],
            name="小雨",
            binding="rain",
            confirm=True,
        )
        current = people.profile(c, ADMIN, draft, DEFAULTS)["person"]
        stale = draft.model_copy(update={"profile_version": current["profile_version"]})
        people.profile(c, ADMIN, stale.model_copy(update={"binding": ""}), DEFAULTS)
        with pytest.raises(ValueError, match="已变化"):
            people.profile(
                c, ADMIN, stale.model_copy(update={"name": "大雨"}), DEFAULTS
            )
        saved = people.person(c, ADMIN, FIRST, DEFAULTS)["person"]
        assert saved["name"] == "小雨" and not saved["binding"]

    await db.write(exercise)


async def test_maintenance_ignores_stale_similarity_and_expired_sources(db):
    """Neighbor scores must still describe two current records at commit time."""
    left, right = await db.write(lambda c: (_note(c, FIRST, 1), _note(c, FIRST, 2)))

    async def neighbors(mid):
        if mid != left:
            return []
        await db.write(
            lambda c: (
                c.execute(
                    "UPDATE memories SET text='另一项活动',revision=revision+1 WHERE id=?",
                    (right,),
                ).rowcount
            )
        )
        return [(right, 0.9)]

    engine = SimpleNamespace(neighbors=neighbors, prune=lambda: None)
    await maintain(db, engine, Backups(db, DEFAULTS), DEFAULTS)

    def verify(c):
        assert not c.execute("SELECT 1 FROM connections").fetchone()
        c.execute("UPDATE memories SET valid_to=? WHERE id=?", (time.time() - 1, left))
        _reconcile(c, [(left, right, 0.9)], DEFAULTS)
        assert not c.execute("SELECT 1 FROM connections").fetchone()
        old = time.time() - 7 * 86400
        c.execute(
            "UPDATE memories SET valid_to=NULL,created_at=?,reinforced_at=? WHERE id=?",
            (old, old, left),
        )
        _reconcile(c, [(left, right, 0.9)], {**DEFAULTS, "experience_days": 5})
        assert not c.execute("SELECT 1 FROM connections").fetchone()
        _reconcile(c, [(left, right, 0.9)], DEFAULTS)
        assert c.execute("SELECT 1 FROM connections").fetchone()

    await db.write(verify)


def _graph(c, **kwargs):
    fts = c.execute(
        "SELECT 1 FROM sqlite_master WHERE name='recall_memory_fts'"
    ).fetchone()
    return people.graph(c, ADMIN, forms.Graph(**kwargs), bool(fts))


async def test_network_projects_joint_events_and_group_bridges_without_copying_facts(
    db,
):
    event = await _event(db)
    second_group = replace(
        SECOND,
        group_id="g2",
        conversation_id="c2",
        source_session_id="one:GroupMessage:g2",
    )

    def verify(c):
        page = people.people(c, ADMIN, forms.People(q=SECOND.user_id))
        assert page["total"] == 1 and page["items"][0]["user_id"] == SECOND.user_id
        assert stats.overview(c, ADMIN, DEFAULTS)["people"] == 2
        profile = people.person(c, ADMIN, SECOND, DEFAULTS)
        assert profile["person"]["user_id"] == SECOND.user_id
        assert profile["graph_focus"] == f"p:{SECOND.owner}:{SECOND.persona_id}"
        assert [r["identity"]["user_id"] for r in profile["relations"]] == [
            FIRST.user_id
        ]
        assert [m["id"] for m in profile["memories"]] == [event]
        assert profile["memories"][0]["user_id"] == FIRST.user_id
        assert c.execute("SELECT count(*) FROM memories").fetchone()[0] == 1

        other = _note(c, second_group, 10)
        _note(c, THIRD, 11)
        other_2 = _note(c, second_group, 12)
        graph = _graph(c)
        nodes = {n["id"]: n for n in graph["nodes"]}
        people_by_id = {
            n["identity"]["user_id"]: n["id"]
            for n in nodes.values()
            if n["kind"] == "person"
        }
        groups = {
            n["identity"]["group_id"]: n["id"]
            for n in nodes.values()
            if n["kind"] == "group"
        }
        assert len(people_by_id) == 3 and len(groups) == 2
        a, b, d = (people_by_id[u] for u in ("alice", "bob", "carol"))
        x, y = groups["g1"], groups["g2"]
        mid = f"m:memory:{event}"
        pairs = {frozenset((e["source"], e["target"])): e for e in graph["edges"]}
        assert nodes[mid]["kind"] == "event"
        assert all(
            frozenset(pair) in pairs
            for pair in ((a, mid), (b, mid), (a, x), (b, x), (b, y), (d, x), (x, mid))
        )
        assert pairs[frozenset((a, b))]["memory_ids"] == [event]
        assert not any(frozenset((u, d)) in pairs for u in (a, b))
        bridge = pairs[frozenset((x, y))]
        assert bridge["count"] == 1 and bridge["via"] == [b]
        assert set(bridge["memory_ids"]) == {event, other_2}
        assert pairs[frozenset((b, y))]["count"] == 2
        for opts in (
            {"user_id": "bob"},
            {"q": "bob"},
            {"focus": b},
            {"kind": "event"},
            {"focus": mid},
            {"focus": x},
            {"q": "g1"},
        ):
            result = _graph(c, **opts)
            assert {a, b, mid, x} <= {n["id"] for n in result["nodes"]}
        assert y in {n["id"] for n in _graph(c, focus=x)["nodes"]}
        assert y not in {n["id"] for n in _graph(c, group_id="g1")["nodes"]}
        assert d not in {n["id"] for n in _graph(c, focus=b)["nodes"]}
        assert people.person(c, ADMIN, SECOND, DEFAULTS)["person"]["count"] == 3
        erase(c, [event])
        current = _graph(c)
        assert not any(e.get("kind") in {"shared", "coevent"} for e in current["edges"])
        assert {
            n["memory_id"] for n in _graph(c, focus=b)["nodes"] if n["memory_id"]
        } == {other, other_2}
        assert stats.overview(c, ADMIN, DEFAULTS)["people"] == 2

    await db.write(verify)


async def test_graph_never_joins_by_nickname_window_or_foreign_identity(db):
    await _event(db, linked=False)

    def verify(c):
        with pytest.raises(PermissionError):
            people.graph(c, Access(FIRST, DEFAULTS), forms.Graph(), False)
        for i, change in enumerate(
            (
                {},
                {"bot_id": "else"},
                {"adapter_id": "other"},
                {"persona_id": "other"},
                {"platform_id": "other"},
            ),
            10,
        ):
            _note(c, replace(SECOND, **change), i)
        g = _graph(c, kind="group")
        assert len([n for n in g["nodes"] if n["kind"] == "group"]) == 5
        assert not any(e.get("kind") in {"shared", "coevent"} for e in g["edges"])
        assert not any(
            n.get("identity", {}).get("user_id") == "carol" for n in g["nodes"]
        )
        for n in g["nodes"]:
            if n["kind"] == "group":
                assert (
                    len(
                        [
                            v
                            for v in _graph(c, focus=n["id"])["nodes"]
                            if v["kind"] == "group"
                        ]
                    )
                    == 1
                )
        for i in range(20, 70):
            _note(c, replace(FIRST, user_id=f"u-{i}"), i)
        small = _graph(c, limit=10)
        assert small["truncated"] and len(small["nodes"]) <= 10
        ids = {n["id"] for n in small["nodes"]}
        assert ids == {e[k] for e in small["edges"] for k in ("source", "target")}
        assert {n["kind"] for n in _graph(c, kind="group", limit=10)["nodes"]} >= {
            "group",
            "person",
        }

    await db.write(verify)


async def test_busy_group_does_not_hide_an_older_shared_account(db):
    def verify(c):
        distant = replace(FIRST, group_id="g2", source_session_id="one:GroupMessage:g2")
        oldest = _note(c, distant, 1)
        for n in range(2, 45):
            _note(c, FIRST, n)
        for constraint in (
            {},
            {"focus": f"p:{FIRST.owner}:rain"},
            {"user_id": "alice"},
        ):
            graph = _graph(c, limit=10, **constraint)
            assert graph["truncated"] and len(graph["nodes"]) <= 10
            bridge = next(e for e in graph["edges"] if e.get("kind") == "shared")
            assert bridge["count"] == 1 and oldest in bridge["memory_ids"]
        assert not any(
            e.get("kind") == "shared"
            for e in _graph(c, limit=10, group_id="g1")["edges"]
        )

    await db.write(verify)


async def test_preview_does_not_truncate_edits_or_reuse_an_outdated_view(db):
    mid = await _event(db)

    def verify(c):
        long_text = "查看打印机的设置和测试结果" * 27
        c.execute("UPDATE memories SET text=? WHERE id=?", (long_text, mid))
        profile = people.person(c, ADMIN, SECOND, DEFAULTS)
        short = views.compact("person", profile, "")
        assert short["memories"][0]["text"] == long_text[:159] + "…"
        assert profile["memories"][0]["text"] == long_text
        page = library.listing(c, ADMIN, forms.Filters(), DEFAULTS, fts=False)
        listing = views.compact("memories", page, "")
        assert listing["items"][0]["text"] == long_text
        tag = listing["snapshot"]
        assert views.compact("memories", page, tag) == {
            "snapshot": tag,
            "unchanged": True,
        }
        c.execute("UPDATE memories SET text=text||'已完成' WHERE id=?", (mid,))
        updated = library.listing(c, ADMIN, forms.Filters(), DEFAULTS, fts=False)
        current = views.compact("memories", updated, tag)
        assert current["snapshot"] != tag
        assert current["items"][0]["text"].endswith("已完成")
        detail = library.detail(c, ADMIN, mid, DEFAULTS)
        cached = views.compact("detail", detail, "")
        assert (
            views.compact("detail", detail, cached["snapshot"])["memory"]
            == detail["memory"]
        )

    await db.write(verify)


@pytest.mark.parametrize("linked", [True, False])
async def test_edit_preserves_source_membership_but_not_withdrawn_versions(db, linked):
    mid = await _event(db, linked=linked)

    def edit(c):
        original = c.execute("SELECT * FROM memories WHERE id=?", (mid,)).fetchone()
        revised = library.save(
            c,
            ADMIN,
            forms.Save(
                identity=forms.Origin(
                    **{k: original[k] for k in forms.Origin.model_fields}
                ),
                id=mid,
                revision=original["revision"],
                kind="summary",
                text="打印机维修进展已确认",
            ),
            DEFAULTS,
        )["memory"]["id"]
        graph = _graph(c)
        assert {n["memory_id"] for n in graph["nodes"] if n["memory_id"]} == {revised}
        assert {
            n["identity"]["user_id"] for n in graph["nodes"] if n["kind"] == "person"
        } == ({"alice", "bob"} if linked else set())
        assert bool(_graph(c, user_id="bob")["nodes"]) == linked
        assert not _graph(c, focus=f"m:memory:{mid}")["nodes"]
        c.execute("UPDATE memories SET valid_to=? WHERE id=?", (NOW, revised))
        assert not _graph(c)["edges"]
        if linked:
            assert not people.person(c, ADMIN, SECOND, DEFAULTS)["relations"]

    await db.write(edit)


@pytest.mark.parametrize("linked", [True, False])
@pytest.mark.parametrize("kind", ["summary", "episode"])
async def test_edited_event_retains_real_origins_when_the_old_summary_is_pruned(
    db,
    linked,
    kind,
):
    mid = await _event(db, linked=linked)

    def check(c):
        old = c.execute("SELECT * FROM memories WHERE id=?", (mid,)).fetchone()
        key = c.execute(
            "SELECT uid FROM memory_sources WHERE memory_id=? LIMIT 1", (mid,)
        ).fetchone()[0]
        edit = forms.Save(
            identity=forms.Origin(**{k: old[k] for k in forms.Origin.model_fields}),
            id=mid,
            revision=old["revision"],
            kind=kind,
            text="完成了打印机维修",
        )
        new = library.save(c, ADMIN, edit, DEFAULTS)["memory"]["id"]
        c.execute(
            "UPDATE memories SET created_at=? WHERE id=?",
            (NOW - (DEFAULTS["summary_days"] + 1) * 86400, mid),
        )
        retention_page(c, 0, time.time(), DEFAULTS)
        assert not c.execute("SELECT 1 FROM memories WHERE id=?", (mid,)).fetchone()
        graph = _graph(c)
        assert {n["memory_id"] for n in graph["nodes"] if n["memory_id"]} == {new}
        assert {
            n["identity"]["user_id"] for n in graph["nodes"] if n["kind"] == "person"
        } == ({"alice", "bob"} if linked else set())
        assert revoke(c, [key]) == 1
        assert not _graph(c)["nodes"]

    await db.write(check)


async def test_upgrade_recovers_only_intact_event_revision_chains(db):
    original = await _event(db)

    def check(c):
        first = c.execute("SELECT * FROM memories WHERE id=?", (original,)).fetchone()
        key = c.execute(
            "SELECT uid FROM memory_sources WHERE memory_id=? LIMIT 1", (original,)
        ).fetchone()[0]
        mid = original
        revisions = []
        for text in ("打印机已恢复", "打印机已修好并恢复使用"):
            mid = library.save(
                c,
                ADMIN,
                forms.Save(
                    identity=forms.Origin(
                        **{k: first[k] for k in forms.Origin.model_fields}
                    ),
                    id=mid,
                    revision=1,
                    kind="summary",
                    text=text,
                ),
                DEFAULTS,
            )["memory"]["id"]
            revisions.append(mid)
        # Earlier releases retained the predecessor but dropped its dependencies.
        c.executemany(
            "UPDATE memories SET source='admin' WHERE id=?", [(i,) for i in revisions]
        )
        c.executemany(
            "DELETE FROM memory_sources WHERE memory_id=? AND uid IN "
            "(SELECT uid FROM memory_sources WHERE memory_id=?)",
            [(i, original) for i in revisions],
        )
        _note(c, THIRD, 52)
        install_windows(c)
        install_windows(c)
        assert (
            c.execute(
                "SELECT count(*) FROM memory_sources WHERE uid=?", (key,)
            ).fetchone()[0]
            == 3
        )
        assert revoke(c, [key]) == 3
        assert [r[0] for r in c.execute("SELECT user_id FROM memories")] == [
            THIRD.user_id
        ]

    await db.write(check)


async def test_stale_activity_cannot_supply_graph_links_names_or_familiarity(db):
    mid = await _event(db)

    def verify(c):
        c.execute(
            "UPDATE memories SET created_at=reinforced_at-365*86400,reinforced_at=?,confidence=0.9 WHERE id=?",
            (NOW - DEFAULTS["half_summary"] * 6 * 86400, mid),
        )
        ident = source(c, FIRST, "nick", "我叫阿澈", NOW, processed=True)
        nick = remember(
            c,
            FIRST,
            Draft(
                "名字是阿澈",
                "profile",
                (ident.id,),
                attribute="profile.name",
                value="阿澈",
            ),
            DEFAULTS,
            now=NOW,
        )
        c.execute(
            "UPDATE memories SET reinforced_at=? WHERE id=?",
            (NOW - DEFAULTS["half_profile"] * 6 * 86400, nick),
        )
        assert not _graph(c, focus=f"m:memory:{mid}")["nodes"]
        assert people.people(c, ADMIN, forms.People(q="阿澈"))["total"] == 0
        stale = people.person(c, ADMIN, FIRST, DEFAULTS)
        assert not stale["relations"] and stale["person"]["name"] == FIRST.user_id
        assert {r["state"] for r in stale["memories"]} == {"dormant"}
        assert not any(r["id"] == mid for r in stale["memories"])
        c.execute("UPDATE memories SET pinned=1")
        assert _graph(c, focus=f"m:memory:{mid}")["nodes"]
        fresh = people.person(c, ADMIN, FIRST, DEFAULTS)
        assert fresh["relations"] and fresh["person"]["name"] == "阿澈"
        assert fresh["person"]["familiarity"] > stale["person"]["familiarity"]
        assert people.people(c, ADMIN, forms.People(q="阿澈"))["total"] == 1

    await db.write(verify)


async def test_manual_event_at_unix_epoch_remains_searchable_by_date(db):
    def verify(c):
        item = forms.Save(
            identity=forms.Origin(
                **{k: getattr(FIRST, k) for k in forms.Origin.model_fields}
            ),
            text="第一次整理旧照片",
            event_at=0,
        )
        row = library.save(c, ADMIN, item, DEFAULTS)["memory"]
        assert row["event_at"] == 0
        result = library.listing(
            c, ADMIN, forms.Filters(start=0, end=1), DEFAULTS, fts=False
        )
        assert [entry["id"] for entry in result["items"]] == [row["id"]]

    await db.write(verify)


async def test_dashboard_filters_use_current_decay_before_maintenance_and_pagination(
    db,
):
    cfg = {**DEFAULTS, "half_episode": 2.5, "max_stability": 2}

    def verify(c):
        identity = forms.Origin(
            **{k: getattr(FIRST, k) for k in forms.Origin.model_fields}
        )
        expected = {}
        for i, (age, pinned, state) in enumerate(
            (
                (4, False, "active"),
                (5, False, "fading"),
                (16, False, "dormant"),
                (26, False, "dormant"),
                (26, True, "active"),
                (1, True, "expired"),
            )
        ):
            item = forms.Save(
                identity=identity, kind="episode", text=f"展览第{i}场", pinned=pinned
            )
            mid = library.save(c, ADMIN, item, cfg)["memory"]["id"]
            c.execute(
                "UPDATE memories SET reinforced_at=?,stability=8,valid_to=? WHERE id=?",
                (NOW - age * 86400, NOW if state == "expired" else None, mid),
            )
            expected.setdefault(state, []).insert(0, mid)

        summary = stats.overview(c, ADMIN, cfg)
        forecast = stats.lifecycle(c, ADMIN, cfg, 0)
        assert forecast["historical"] == len(expected["expired"])
        assert (
            sum(forecast["forecast"].values()) + forecast["historical"]
            == summary["total"]
        )
        for state, ids in expected.items():
            for page, mid in enumerate(ids, 1):
                result = library.listing(
                    c,
                    ADMIN,
                    forms.Filters(state=state, page=page, size=1),
                    cfg,
                    fts=False,
                )
                assert result["total"] == len(ids)
                assert [(r["id"], r["state"]) for r in result["items"]] == [
                    (mid, state)
                ]
            if state != "expired":
                assert summary[state] == forecast["forecast"][state] == len(ids)
        assert [m["id"] for m in forecast["protected"]] == expected["active"][:1]

    await db.write(verify)


async def test_upgrade_removes_only_archived_versions_even_on_restore(db):
    def seed(c):
        ids = [_note(c, FIRST, i) for i in (1, 2, 3)]
        c.execute(
            "ALTER TABLE memories ADD COLUMN manual_archive INTEGER NOT NULL DEFAULT 0"
        )
        c.execute("UPDATE memories SET family='shared'")
        c.execute(
            "INSERT INTO memory_evidence SELECT ?, evidence_id FROM memory_evidence WHERE memory_id=?",
            (ids[2], ids[0]),
        )
        return ids

    archived, manual, kept = await db.write(seed)
    backups = Backups(db, DEFAULTS)
    before = await backups.create()

    def retire(c):
        c.execute(
            "UPDATE memories SET state='archived',manual_archive=(id=?) WHERE id<>?",
            (manual, kept),
        )

    def check(c):
        assert [r[0] for r in c.execute("SELECT id FROM memories")] == [kept]
        assert (
            c.execute(
                "SELECT count(*) FROM memory_evidence WHERE memory_id=?", (kept,)
            ).fetchone()[0]
            == 2
        )
        assert (
            c.execute(
                "SELECT count(*) FROM erasures WHERE kind='retention'"
            ).fetchone()[0]
            == 2
        )
        assert not c.execute("PRAGMA foreign_key_check").fetchone()
        if db.fts:
            assert not c.execute(
                "SELECT rowid FROM recall_memory_fts WHERE rowid IN (?,?)",
                (archived, manual),
            ).fetchone()
        assert c.execute("SELECT total FROM recall_state").fetchone()[0] == 1

    await db.write(retire)
    await db.exclusive(initialize)
    await db.read(check)
    await backups.restore(before)
    await db.read(check)


async def test_projection_includes_expiring_active_rows_and_protects_open_plans(db):
    def verify(c):
        due, held, pinned = [_note(c, FIRST, i) for i in (1, 2, 3)]
        cfg = {**DEFAULTS, "summary_days": 20}
        c.execute(
            "UPDATE memories SET kind='summary',pinned=(id=?),plan_status=CASE WHEN id=? THEN 'pending' ELSE '' END",
            (pinned, held),
        )
        overview = stats.overview(c, ADMIN, cfg)
        assert overview["total"] == overview["active"] == 3
        assert overview["deleting"] == 1
        preview = stats.lifecycle(c, ADMIN, cfg, 30)
        assert preview["forecast"] == {
            "active": 2,
            "fading": 0,
            "dormant": 0,
            "deleting": 1,
        }
        assert [r["id"] for r in preview["upcoming"]] == [due]
        page = library.listing(
            c, ADMIN, forms.Filters(state="deleting"), cfg, fts=False
        )
        assert [r["id"] for r in page["items"]] == [due]
        deadline = page["items"][0]["deadline"]
        retention_page(c, 0, deadline - 1, cfg)
        assert c.execute("SELECT count(*) FROM memories").fetchone()[0] == 3
        retention_page(c, 0, deadline, cfg)
        assert {r[0] for r in c.execute("SELECT id FROM memories")} == {held, pinned}

    await db.write(verify)


async def test_elapsed_validity_prevents_edits_before_the_next_cleanup(db):
    identity = forms.Origin(**{k: getattr(FIRST, k) for k in forms.Origin.model_fields})
    item = forms.Save(identity=identity, text="临时展览安排")

    def expire(c):
        row = library.save(c, ADMIN, item, DEFAULTS)["memory"]
        c.execute("UPDATE memories SET valid_to=? WHERE id=?", (NOW, row["id"]))
        return item.model_copy(update={"id": row["id"], "revision": row["revision"]})

    old = await db.write(expire)
    with pytest.raises(ValueError, match="历史版本"):
        await db.write(lambda c: library.save(c, ADMIN, old, DEFAULTS))
    with pytest.raises(ValueError, match="历史版本"):
        await db.write(
            lambda c: library.batch(
                c, ADMIN, forms.Batch(action="pin", ids=[old.id]), DEFAULTS
            )
        )


async def test_edit_after_merge_keeps_all_entities_unless_explicitly_replaced(db):
    def verify(c):
        identity = forms.Origin(
            **{k: getattr(FIRST, k) for k in forms.Origin.model_fields}
        )
        ids = []
        for project in ("相机", "画册"):
            item = forms.Save(
                identity=identity,
                kind="episode",
                text=f"讨论{project}项目的安排",
                entities=[
                    forms.Entity(
                        kind="topic", name=f"{project}步骤{i}", relation="包含"
                    )
                    for i in range(13)
                ],
            )
            ids.append(library.save(c, ADMIN, item, DEFAULTS)["memory"]["id"])
        batch = forms.Batch(
            action="merge", ids=ids, text="整理了两个项目的安排", confirm=True
        )
        library.batch(c, ADMIN, batch, DEFAULTS)
        mid = c.execute("SELECT id FROM memories WHERE state='active'").fetchone()[0]
        merged = library.detail(c, ADMIN, mid, DEFAULTS)
        assert len(merged["entities"]) >= 26
        update = forms.Save(
            id=mid,
            revision=merged["memory"]["revision"],
            identity=identity,
            kind="episode",
            text="两个项目都已安排妥当",
        )
        edited = library.save(c, ADMIN, update, DEFAULTS)["memory"]
        assert (
            library.detail(c, ADMIN, edited["id"], DEFAULTS)["entities"]
            == merged["entities"]
        )
        clear = update.model_copy(
            update={"id": edited["id"], "revision": edited["revision"], "entities": []}
        )
        cleared = library.save(c, ADMIN, clear, DEFAULTS)["memory"]
        assert library.detail(c, ADMIN, cleared["id"], DEFAULTS)["entities"] == []

    await db.write(verify)


async def test_reply_recipient_is_not_a_speaker_in_the_selected_event(db):
    def verify(c):
        cfg = {**DEFAULTS, "capture_replies": True}
        assert queue.capture(c, SECOND, "q", "这次户外活动带什么", NOW, cfg)
        assert queue.capture(c, FIRST, "m", "我打算带相机", NOW + 1, cfg)
        assert queue.capture(
            c,
            SECOND,
            "a",
            "我会带上三脚架",
            NOW + 2,
            cfg,
            role="assistant",
            reply_to="q",
        )
        assert queue.schedule(c, FIRST.window, NOW + 4, cfg, force=True)
        job = queue.claim(c, extraction=True, now=NOW + 5, config=cfg)
        selected = tuple(m.id for m in job["messages"][1:])
        draft = Draft(
            "晴准备带相机，我会带三脚架",
            "summary",
            selected,
            subject="dialogue",
            model_reviewed=True,
        )
        assert queue.commit_batch(c, job, [draft], cfg, now=NOW + 6) == 1
        assert c.execute("SELECT count(*) FROM event_participants").fetchone()[0] == 2
        assert not _graph(c, user_id="bob")["nodes"]
        assert not any(e.get("kind") == "coevent" for e in _graph(c)["edges"])

    await db.write(verify)
