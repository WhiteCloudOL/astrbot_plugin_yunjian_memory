"""Model-contract, durable rebuild, cache and concurrency failure scenarios."""

import asyncio
import sqlite3
import time
from contextlib import closing
from dataclasses import replace

import pytest

from yun.access import Access, Identity
from yun.admin import forms, library
from yun.config import DEFAULTS, PRESETS
from yun.db import Database
from yun.recall import RecallEngine, check_indexes
from yun.recall.cache import Cache
from yun.recall.dense import buckets, neighbors, normalize_batch
from yun.recall.schema import index_memory
from yun.records import erase, remember, source
from yun.write import Draft

ME = Identity("local", "adapter", "bot", "persona", "a", "", "chat", "source")
OWN = Access(ME, DEFAULTS)


class AxisModel:
    """Two orthogonal concepts, arbitrary embedding length, explicit pause points."""

    def __init__(self):
        self.size = 13
        self.revision = "one"
        self.calls = []
        self.started = asyncio.Event()
        self.resume = asyncio.Event()
        self.resume.set()
        self.fail = False

    def fingerprint(self):
        return self.revision

    def deep_fingerprint(self):
        return self.revision

    async def embed(self, texts, *, query, persona_id, lab=False):
        self.calls.append((query, tuple(texts), lab))
        self.started.set()
        await self.resume.wait()
        if self.fail:
            raise RuntimeError("Synthetic provider failure with confidential details")
        return [
            [float(position == int("青竹" in text)) for position in range(self.size)]
            for text in texts
        ]


def add(c, key, text, who=ME, *, scope="default"):
    """Insert real records with identity-specific evidence and index triggers."""
    original = source(c, who, key, text, time.time() - 1, processed=True)
    assert original
    return remember(c, who, Draft(text, "fact", (original.id,)), DEFAULTS, scope=scope)


@pytest.mark.parametrize(
    ("vectors", "count"),
    [
        ([], 1),
        ([[]], 1),
        ([[1]], 2),
        ([[0, 0]], 1),
        ([[1, True]], 1),
        ([["0"]], 1),
        ([[1, float("nan")]], 1),
        ([[float("inf")]], 1),
        ([[1], [1, 2]], 2),
        ([None], 1),
    ],
)
def test_invalid_batches_never_produce_partial_or_nonfinite_index_entries(
    vectors, count
):
    pytest.importorskip("numpy")
    with pytest.raises(ValueError):
        normalize_batch(vectors, count)


async def test_dense_group_search_and_cache_only_see_the_requested_authorized_group(db):
    pytest.importorskip("numpy")
    model = AxisModel()
    cfg = DEFAULTS.copy()
    access = Access(ME, cfg)
    engine = RecallEngine(db, model, cfg)
    ids = {}
    for group in ("123456", "234567"):
        author = replace(
            ME, group_id=group, source_session_id=f"adapter:GroupMessage:{group}"
        )
        ids[group] = await db.write(
            lambda c, who=author: add(c, who.group_id, "青竹书房", who)
        )
    await engine.index_batch()
    for group in ("123456", "234567", "123456"):
        found = await engine.search(
            access, "青竹", mode="dense", group_id=group, speaker=True
        )
        assert [row["id"] for row in found["paths"]["语义"]] == [ids[group]]
        assert [row["id"] for row in found["selected"]] == [ids[group]]
    calls = len(model.calls)
    denied = await engine.search(
        Access(ME, {**DEFAULTS, "default_scope": "session"}),
        "青竹",
        mode="dense",
        group_id="123456",
        speaker=True,
    )
    assert not denied["selected"] and len(model.calls) == calls


def test_large_filtered_scope_finds_a_neighbor_across_multiple_bit_boundaries():
    np = pytest.importorskip("numpy")
    a, b = np.random.default_rng(2).normal(size=(2, 32))
    query, target = normalize_batch([a, b + a * 0.75], 2)
    exact, nearby = buckets([query, target])
    assert all((x ^ y).bit_count() >= 2 for x, y in zip(exact, nearby, strict=True))
    # Simulate a partially indexed large scope. The closest match belongs to
    # someone else. The only indexed visible neighbor requires multiple flips.
    with closing(sqlite3.connect(":memory:")) as conn:
        conn.executescript("""
            CREATE TABLE memories(id INTEGER PRIMARY KEY);
            CREATE TABLE recall_buckets(generation,code,memory_id);
            CREATE TABLE recall_vectors(generation,memory_id,vector);
        """)
        conn.executemany("INSERT INTO memories VALUES (?)", ((i,) for i in range(4100)))
        for mid, vector, codes in [(0, query, exact), (1, target, nearby)]:
            conn.execute("INSERT INTO recall_vectors VALUES (1,?,?)", (mid, vector))
            conn.executemany(
                "INSERT INTO recall_buckets VALUES (1,?,?)",
                ((code, mid) for code in codes),
            )
        hits = neighbors(conn, ("m.id>?", [0]), 1, query)
        assert [mid for mid, _ in hits] == [1]
        assert hits[0][1] == pytest.approx(
            float(
                a @ (b + a * 0.75) / np.linalg.norm(a) / np.linalg.norm(b + a * 0.75)
            ),
            abs=1e-6,
        )


async def test_vectors_keep_batch_order_and_exclude_unauthorized_neighbors(db):
    pytest.importorskip("numpy")
    model = AxisModel()
    model.size = 2051
    engine = RecallEngine(db, model, DEFAULTS)
    first = await db.write(lambda c: add(c, "a", "黄昏漫步"))
    other = await db.write(lambda c: add(c, "b", "青竹书房"))
    close = await db.write(lambda c: add(c, "c", "院子里的青竹"))
    await db.write(
        lambda c: add(c, "d", "青竹保密安排", replace(ME, user_id="b"), scope="user")
    )
    state = await engine.index_batch()
    assert state["dimension"] == 2051 and state["indexed"] == 4
    assert state["bytes"] == 4 * 2051 * 4
    result = await engine.search(OWN, "青竹", mode="dense")
    scores = {item["id"]: item["score"] for item in result["paths"]["语义"]}
    assert scores == {first: 0.0, other: 1.0, close: 1.0}
    assert "保密" not in repr(result)
    calls = len(model.calls)
    assert (await engine.neighbors(other, 1)) == [(close, 1.0)]
    assert len(model.calls) == calls
    await db.write(lambda c: erase(c, [other]))
    assert not await engine.neighbors(other)
    assert (await engine.index_status())["indexed"] == 3
    assert not any((await check_indexes(db)).values())


async def test_nonunit_vectors_and_inactive_sources_cannot_seed_neighbors(db):
    np = pytest.importorskip("numpy")
    model = AxisModel()
    engine = RecallEngine(db, model, DEFAULTS)
    target = await db.write(lambda c: add(c, "good", "青竹书房"))
    bad = await db.write(lambda c: add(c, "bad", "晚饭后去散步"))
    await engine.index_batch()
    # Correct byte count and plausible dot product, but not a unit vector.
    invalid = np.asarray([1, 1, *([0] * (model.size - 2))], dtype="<f4").tobytes()
    await db.write(
        lambda c: (
            c.execute(
                "UPDATE recall_vectors SET vector=? WHERE memory_id=?", (invalid, bad)
            ).rowcount
        )
    )
    hit = await engine.search(OWN, "青竹", mode="dense")
    assert [row["id"] for row in hit["paths"]["语义"]] == [target]
    assert not await engine.neighbors(bad)
    assert (await check_indexes(db))["vector_invalid"] == 1
    await engine.rebuild()
    assert (await engine.index_batch())["state"] == "ready"
    assert not any((await check_indexes(db)).values())
    await db.write(
        lambda c: (
            c.execute(
                "UPDATE memories SET valid_to=? WHERE id=?", (time.time() - 1, target)
            ).rowcount
        )
    )
    assert not await engine.neighbors(target)


async def test_all_presets_combine_local_and_semantic_recall_without_reindexing(db):
    pytest.importorskip("numpy")
    model = AxisModel()
    for name in ("light", "balanced", "deep"):
        config = {**DEFAULTS, **PRESETS[name], "embedding_provider": "test"}
        engine = RecallEngine(db, model, config)
        await db.write(lambda c, k=name: add(c, k, "青竹手作" + k))
        assert (await engine.index_batch())["state"] == "ready"
        # Each record is encoded once. Switching a preset must not rebuild it.
        assert model.calls[-1] == (False, ("青竹手作" + name,), False)
        before = len(model.calls)
        access = Access(ME, config)
        question = "青竹手作的工艺如何？"
        result = await engine.search(
            access,
            question,
            deadline=time.perf_counter() + config["chat_recall_ms"] / 1000,
        )
        assert result["selected"]
        assert result["mode"] == ("deep" if name == "deep" else "hybrid")
        assert result["paths"]["语义"] and result["paths"]["全文"]
        assert not any("重排序" in warning for warning in result["degraded"])
        repeat = await engine.search(access, question)
        assert repeat["selected"] and repeat["paths"]["语义"]
        assert sum(query for query, _, _ in model.calls[before:]) == 1
        before = len(model.calls)
        local = await engine.search(access, "青竹手作有哪些？", mode="keyword")
        assert local["selected"] and "语义" not in local["paths"]
        assert len(model.calls) == before
        await engine.stop()
    assert len([call for call in model.calls if not call[0]]) == 3


@pytest.mark.parametrize(
    ("question", "nearby", "answer"),
    [
        (
            "摄影社一共有多少成员？",
            "摄影社的成员下午三点集合",
            "摄影社有二十五名成员",
        ),
        (
            "一共有几位嘉宾？",
            "嘉宾们在三点讨论了三个话题",
            "本次有七位嘉宾",
        ),
        (
            "小雨租了几顶帐篷？",
            "小雨计划去山里租帐篷",
            "小雨租了三顶帐篷",
        ),
        (
            "小雨给围巾缝过几针？",
            "小雨喜欢缝围巾",
            "小雨给围巾补了六针",
        ),
        (
            "河畔的照片用哪款相机拍的？",
            "河畔的照片拍到了秋天的晚霞",
            "河畔的照片用青竹 X200 拍摄",
        ),
        (
            "林晓的相机是什么牌子？",
            "林晓的相机刚刚换了电池",
            "林晓的相机用的是佳能",
        ),
        (
            "乔木的鼠标是什么牌子？",
            "乔木的鼠标没电了",
            "乔木一直用雷蛇鼠标",
        ),
        (
            "修相机的师傅叫什么名字？",
            "小云去修相机，师傅清洁了传感器",
            "修相机的师傅叫林川",
        ),
        (
            "婚礼送了多大的红包？",
            "小云在亲戚的婚礼上负责播放音乐",
            "婚礼上送了六百元红包",
        ),
        (
            "路由器到底是哪年买的？",
            "今年配好了家中路由器的访客网络",
            "2024 年入手了家里的路由器",
        ),
        (
            "青竹 X200 上 E102 怎么解决？",
            "青竹 X200 报错 E103 时需要重启",
            "青竹 X200 遇到 E102 时换线",
        ),
        (
            "青竹 X200 的版本 1.2.3 有什么问题？",
            "青竹 X200 版本 1.3.2 出现闪退",
            "青竹 X200 的 v1.2.3 启动时会卡住",
        ),
    ],
)
async def test_light_requires_the_requested_detail_even_with_a_perfect_vector_match(
    db, question, nearby, answer
):
    pytest.importorskip("numpy")
    config = {**DEFAULTS, **PRESETS["light"], "embedding_provider": "test"}
    engine = RecallEngine(db, AxisModel(), config)
    access = Access(ME, config)
    try:
        first = await db.write(lambda c: add(c, "related", nearby))
        await engine.index_batch()
        miss = await engine.search(access, question)
        assert miss["paths"]["语义"] and not miss["selected"]
        second = await db.write(lambda c: add(c, "answer", answer))
        await engine.index_batch()
        hit = await engine.search(access, question, excluded=(first,))
        assert [item["id"] for item in hit["selected"]] == [second]
    finally:
        await engine.stop()


async def test_matching_a_name_cannot_substitute_for_the_requested_event(db):
    pytest.importorskip("numpy")
    engine = RecallEngine(db, AxisModel(), {**DEFAULTS, "embedding_provider": "test"})
    try:

        def store(c, actor, text):
            message = source(c, ME, text, text, time.time() - 1, processed=True)
            return remember(
                c,
                ME,
                Draft(text, "episode", (message.id,), subject_name=actor),
                DEFAULTS,
            )

        await db.write(lambda c: store(c, "青竹", "青竹常在周末去书店看小说"))
        await db.write(lambda c: store(c, "林叶", "林叶在市里的游泳比赛中获得亚军"))
        await engine.index_batch()
        query = "青竹的游泳比赛成绩怎么样？"
        assert not (await engine.search(OWN, query, mode="hybrid"))["selected"]
        actual = await db.write(
            lambda c: store(c, "青竹", "青竹参加游泳比赛，最后进入了决赛")
        )
        hit = await engine.search(OWN, query, mode="hybrid")
        assert [m["id"] for m in hit["selected"]] == [actual]
    finally:
        await engine.stop()


async def test_parallel_names_exclude_other_titles_by_the_same_author(db):
    pytest.importorskip("numpy")
    works = (
        "青竹的短篇叫《北风》",
        "斜月的新书定名为《春雨》",
        "斜月写的小工具叫《蓝叶》",
    )

    class Titles(AxisModel):
        async def embed(self, texts, *, query, **kwargs):
            if query:
                return [[1, 0] for _ in texts]
            similarities = dict(zip(works, (0.83, 0.65, 0.48), strict=True))
            scores = (similarities[text] for text in texts)
            return [[x, (1 - x * x) ** 0.5] for x in scores]

    engine = RecallEngine(db, Titles(), {**DEFAULTS, "embedding_provider": "test"})
    try:
        ids = await db.write(lambda c: [add(c, str(i), s) for i, s in enumerate(works)])
        await engine.index_batch()
        result = await engine.search(
            OWN, "青竹的短篇和斜月的小说分别叫什么？", mode="hybrid"
        )
        assert {r["id"] for r in result["selected"]} == set(ids[:2])
    finally:
        await engine.stop()


async def test_dormant_matches_need_independent_clues_when_vectors_are_tied(db):
    pytest.importorskip("numpy")

    class Tied(AxisModel):
        async def embed(self, texts, *, query, **kwargs):
            return [[1, 0] if query else [0.6, 0.8] for _ in texts]

    engine = RecallEngine(db, Tied(), {**DEFAULTS, "embedding_provider": "test"})
    try:
        expected = await db.write(lambda c: add(c, "pass", "展馆在北门出售周末套票"))
        await db.write(lambda c: add(c, "name", "博物馆对外征集藏品"))
        await db.write(lambda c: add(c, "other", "周六中午练习手写字"))
        await engine.index_batch()
        now = time.time() + DEFAULTS["half_fact"] * 3.1 * 86400
        result = await engine.search(
            OWN, "博物馆附近的展馆怎么买套票？", mode="hybrid", now=now
        )
        assert [x["id"] for x in result["selected"]] == [expected]
    finally:
        await engine.stop()


async def test_semantic_paraphrase_survives_late_review_but_not_unsupported_fields(db):
    pytest.importorskip("numpy")
    target = "每天通勤骑自行车"
    topic = "项目保存在 Git 仓库"
    reviewed = asyncio.Event()

    class Neighbors(AxisModel):
        async def embed(self, texts, *, query, persona_id, lab=False):
            if query:
                if "许可证" in texts[0]:
                    return [[0, 1, 0, 0]]
                if "照明" in texts[0]:
                    return [[0, 0, 1, 0]]
                return [[1, 0, 0, 0]]
            # Two distinct winners. The third axis is a uniform high baseline,
            # not evidence that every record answers the lighting question.
            scores = {target: (0.57, 0.12), topic: (0.12, 0.62)}
            vectors = []
            for text in texts:
                x, y = scores.get(text, (0.31, 0.31))
                vectors.append([x, y, 0.77, (1 - x**2 - y**2 - 0.77**2) ** 0.5])
            return vectors

        async def deep(self, prompt, *, persona_id, lab):
            reviewed.set()
            await asyncio.Event().wait()

    engine = RecallEngine(db, Neighbors(), {**DEFAULTS, **PRESETS["light"]})
    ids = []
    for item in (target, topic, "家里养猫", "午饭常吃面"):
        ids.append(await db.write(lambda c, text=item: add(c, text, text)))
    await engine.index_batch()
    question = "详细回忆出门代步用的交通工具"
    assert not (await engine.search(OWN, question, mode="keyword"))["selected"]
    fast = await engine.search(OWN, question, deadline=time.perf_counter() + 0.4)
    assert [row["text"] for row in fast["selected"]] == [target]
    assert not reviewed.is_set() and not fast["degraded"]
    await engine.stop()
    engine = RecallEngine(db, Neighbors(), {**DEFAULTS, **PRESETS["deep"]})
    result = await engine.search(OWN, question, deadline=time.perf_counter() + 0.4)
    assert reviewed.is_set() and result["online_timeout"]
    assert [row["text"] for row in result["selected"]] == [target]
    assert "语义" in result["selected"][0]["paths"]
    single = await engine.search(
        OWN,
        "出门代步用什么交通工具？",
        excluded=tuple(ids[1:]),
        deadline=time.perf_counter() + 0.4,
    )
    assert [row["id"] for row in single["selected"]] == [ids[0]]
    for query in ("项目用的是哪个开源许可证？", "室内照明用什么？"):
        result = await engine.search(
            OWN, query, mode="hybrid", deadline=time.perf_counter() + 0.4
        )
        assert result["paths"]["语义"] and not result["selected"]
    await engine.stop()


async def test_library_filters_before_top_k_and_keeps_fresh_matches_without_reembedding(
    db,
):
    pytest.importorskip("numpy")
    model = AxisModel()
    engine = RecallEngine(db, model, DEFAULTS)
    admin = Access(ME, DEFAULTS, admin=True)
    request = forms.Filters(q="青竹", user_id=ME.user_id, semantic=True)
    target = await db.write(lambda c: add(c, "target", "青竹书房"))
    other = replace(ME, user_id="b")
    await db.write(
        lambda c: [add(c, str(i), f"青竹手作系列第{i}册", other) for i in range(35)]
    )
    for _ in range(36):
        if (await engine.index_batch())["state"] == "ready":
            break
    assert (await engine.index_status())["indexed"] == 36
    where = library.filters(admin, request)
    with pytest.raises(PermissionError):
        await engine.rank_library(OWN, request.q, where)
    empty = library.filters(admin, forms.Filters(user_id="missing"))
    assert await engine.rank_library(admin, "另一个查询", empty) == ([], [])
    assert await engine.rank_library(admin, request.q, where) == ([target], [])
    new = await db.write(lambda c: add(c, "pending", "青竹工坊"))
    ranked, notices = await engine.rank_library(admin, request.q, where)
    assert notices and ranked == [target]
    page = await db.read(
        lambda c: library.listing(
            c, admin, request, DEFAULTS, fts=db.fts, semantic_ids=ranked
        )
    )
    assert [item["id"] for item in page["items"]] == [target, new]
    await engine.index_batch()
    ranked, notices = await engine.rank_library(admin, request.q, where)
    assert set(ranked) == {target, new} and not notices
    assert sum(query for query, _, _ in model.calls) == 1


async def test_same_dimension_switch_and_interrupted_rebuild_resume(db):
    pytest.importorskip("numpy")
    model = AxisModel()
    config = {**DEFAULTS, "vector_batch": 1}
    engine = RecallEngine(db, model, config)
    await db.write(lambda c: add(c, "a", "青竹书房"))
    await db.write(lambda c: add(c, "b", "黄昏漫步"))
    assert (await engine.index_batch())["state"] == "building"
    first = await engine.index_batch()
    assert first["state"] == "ready"
    model.revision = "two"
    fallback = await engine.search(OWN, "还记得青竹书房吗？", mode="dense")
    assert "语义" not in fallback["paths"] and "青竹书房" in fallback["text"]
    assert not any(query for query, _, _ in model.calls)
    progress = await engine.index_batch()
    assert progress["indexed"] == 1 and progress["fingerprint"] != first["fingerprint"]
    model.resume.clear()
    model.started.clear()
    pending = asyncio.create_task(engine.index_batch())
    await asyncio.wait_for(model.started.wait(), 2)
    pending.cancel()
    with pytest.raises(asyncio.CancelledError):
        await pending
    await db.close()
    reopened = Database(db.directory)
    await reopened.open()
    try:
        engine = RecallEngine(reopened, model, config)
        assert (await engine.index_status())["indexed"] == 1
        model.resume.set()
        final = await engine.index_batch()
        assert final["state"] == "ready" and final["indexed"] == 2
        assert final["fingerprint"] == progress["fingerprint"]
        assert (await engine.search(OWN, "青竹书房", mode="dense"))["paths"]["语义"]
        assert not any((await check_indexes(reopened)).values())
    finally:
        await reopened.close()


async def test_live_incremental_edits_and_deletions_win_over_late_embedding(db):
    pytest.importorskip("numpy")
    model = AxisModel()
    engine = RecallEngine(db, model, DEFAULTS)
    old = await db.write(lambda c: add(c, "a", "旧书房"))
    deleted = await db.write(lambda c: add(c, "b", "旧车站"))
    model.resume.clear()
    task = asyncio.create_task(engine.index_batch())
    await asyncio.wait_for(model.started.wait(), 2)

    def mutate(c):
        erase(c, [deleted])
        c.execute(
            "UPDATE memories SET text='青竹书房',revision=revision+1 WHERE id=?", (old,)
        )
        index_memory(c, old, "青竹书房")
        return add(c, "c", "河边散步")

    added = await db.write(mutate)
    model.resume.set()
    progress = await task
    assert progress["pending"] == 2 and progress["indexed"] == 0
    assert (await engine.index_batch())["state"] == "ready"
    result = await engine.search(OWN, "青竹", mode="dense")
    assert {item["id"]: item["score"] for item in result["paths"]["语义"]} == {
        old: 1.0,
        added: 0.0,
    }
    assert "旧" not in repr(result)
    assert not any((await check_indexes(db)).values())


async def test_query_dimension_drift_rebuilds_once_without_lab_side_effects(db):
    pytest.importorskip("numpy")
    model = AxisModel()
    engine = RecallEngine(db, model, {**DEFAULTS, "vector_batch": 1})
    for key in ("甲", "乙", "丙"):
        await db.write(lambda c, key=key: add(c, key, "青竹书房" + key))
        await engine.index_batch()
    model.size = 257
    lab = await engine.search(OWN, "青竹书房", mode="dense", lab=True)
    assert lab["degraded"] and "语义" not in lab["paths"]
    assert (await engine.index_status())["state"] == "ready"
    result = await engine.search(OWN, "青竹书房", mode="dense")
    assert result["degraded"] and "青竹书房" in result["text"]
    assert (await engine.index_status())["state"] == "building"
    for indexed in (1, 2, 3):
        state = await engine.index_batch()
        assert state["indexed"] == indexed
        query = await engine.search(OWN, "青竹书房", mode="dense")
        assert bool(query["paths"].get("语义")) == (indexed == 3)
    assert state["dimension"] == 257 and state["state"] == "ready"


@pytest.mark.parametrize(
    ("limit", "total", "expected"), [(3, 6, 3), (5, 3, 2), (3, 1, 1)]
)
async def test_vector_rebuild_bounds_concurrent_batches_and_reuses_new_dimension(
    db, limit, total, expected
):
    pytest.importorskip("numpy")
    model = AxisModel()
    config = {
        **DEFAULTS,
        "vector_batch": 2,
        "vector_concurrency": limit,
        "model_concurrency": total,
    }
    engine = RecallEngine(db, model, config)
    for i in range(9):
        await db.write(lambda c, i=i: add(c, str(i), f"青竹资料第{i}份"))
    model.resume.clear()
    worker = asyncio.create_task(engine.index_batch())
    try:
        await asyncio.wait_for(model.started.wait(), 2)
        await asyncio.sleep(0)
        assert len(model.calls) == expected
        assert all(len(texts) == 2 and not query for query, texts, _ in model.calls)
    finally:
        model.resume.set()
        await worker
    assert (await engine.index_status())["indexed"] == expected * 2
    for _ in range(5):
        if (await engine.index_batch())["state"] == "ready":
            break
    assert (await engine.index_status())["dimension"] == 13
    assert (await engine.search(OWN, "青竹", mode="dense"))["paths"]["语义"]
    # The provider changed its output without changing its public model name.
    model.size = 37
    model.calls.clear()
    await db.write(lambda c: add(c, "new", "青竹新增资料"))
    state = await engine.index_batch()
    assert state["dimension"] == 37 and state["indexed"] == 1
    assert state["pending"] == 9 and state["state"] == "building"
    assert "语义" not in (await engine.search(OWN, "青竹", mode="dense"))["paths"]
    resumed = RecallEngine(db, model, config)
    for _ in range(5):
        state = await resumed.index_batch()
        if state["state"] == "ready":
            break
    assert state["state"] == "ready" and state["bytes"] == 10 * 37 * 4
    assert sum(len(texts) for query, texts, _ in model.calls if not query) == 10
    assert not any((await check_indexes(db)).values())


async def test_vector_batch_failure_isolated_and_mixed_dimensions_back_off(db):
    pytest.importorskip("numpy")
    model = AxisModel()
    config = {
        **DEFAULTS,
        "vector_batch": 1,
        "vector_concurrency": 3,
        "model_concurrency": 4,
    }
    engine = RecallEngine(db, model, config)
    for i in range(3):
        await db.write(lambda c, i=i: add(c, str(i), f"青竹资料第{i}份"))
    original = model.embed

    async def flaky(texts, **kw):
        if "第1" in texts[0]:
            raise RuntimeError("private provider failure")
        return await original(texts, **kw)

    model.embed = flaky
    state = await engine.index_batch()
    assert state["state"] == "failed" and state["pending"] == 1
    assert "private" not in repr(state)
    model.embed = original
    await db.write(
        lambda c: c.execute("UPDATE recall_generation SET retry_at=0").rowcount
    )
    assert (await engine.index_batch())["state"] == "ready"
    assert len(model.calls) == 3
    await engine.rebuild()

    async def inconsistent(texts, **kw):
        vectors = await original(texts, **kw)
        if "第1" in texts[0]:
            vectors[0].append(0.25)
        return vectors

    model.embed = inconsistent
    state = await engine.index_batch()
    assert state["state"] == "failed" and state["indexed"] == 0
    count = len(model.calls)
    await engine.index_batch()
    assert len(model.calls) == count
    assert not any((await check_indexes(db)).values())


async def test_dimension_flapping_does_not_restart_the_shadow_on_every_batch(db):
    pytest.importorskip("numpy")
    model = AxisModel()
    config = {**DEFAULTS, "vector_batch": 1}
    engine = RecallEngine(db, model, config)
    for i in range(3):
        await db.write(lambda c, i=i: add(c, str(i), f"青竹资料第{i}份"))
        await engine.index_batch()
    model.size = 71
    await engine.search(OWN, "青竹资料", mode="dense")
    state = await engine.index_batch()
    assert state["dimension"] == 71 and state["indexed"] == 1
    model.size = 19
    state = await engine.index_batch()
    assert state["state"] == "failed" and state["indexed"] == 1
    calls = len(model.calls)
    resumed = RecallEngine(db, model, config)
    assert (await resumed.index_batch())["dimension"] == 71
    assert len(model.calls) == calls
    await db.write(
        lambda c: c.execute("UPDATE recall_generation SET retry_at=0").rowcount
    )
    for expected in range(1, 4):
        state = await resumed.index_batch()
        assert state["dimension"] == 19 and state["indexed"] == expected
    assert state["state"] == "ready"
    assert not any((await check_indexes(db)).values())


async def test_failed_shadow_keeps_prior_compatible_index_and_redacts_errors(db):
    pytest.importorskip("numpy")
    model = AxisModel()
    engine = RecallEngine(db, model, DEFAULTS)
    await db.write(lambda c: add(c, "a", "青竹书房"))
    await engine.index_batch()
    await engine.rebuild()
    model.fail = True
    failed = await engine.index_batch()
    assert failed["state"] == "failed" and "confidential" not in repr(failed)
    calls = len(model.calls)
    await engine.index_batch()
    assert len(model.calls) == calls
    model.fail = False
    assert (await engine.search(OWN, "青竹", mode="dense"))["paths"]["语义"]
    await db.write(
        lambda c: c.execute("UPDATE recall_generation SET retry_at=0").rowcount,
        changed=False,
    )
    assert (await engine.index_batch())["state"] == "ready"


async def test_embedding_misses_are_coalesced_and_permission_revocation_wins(db):
    pytest.importorskip("numpy")
    epoch = 0
    access = Access(ME, DEFAULTS, current=lambda: epoch)
    model = AxisModel()
    engine = RecallEngine(db, model, DEFAULTS)
    await db.write(lambda c: add(c, "a", "青竹书房"))
    await engine.index_batch()
    model.resume.clear()
    model.started.clear()
    tasks = [
        asyncio.create_task(engine.search(access, "青竹", mode="dense"))
        for _ in range(5)
    ]
    await asyncio.wait_for(model.started.wait(), 2)
    model.resume.set()
    results = await asyncio.gather(*tasks)
    assert all("青竹" in result["text"] for result in results)
    assert sum(bool(query) for query, _, _ in model.calls) == 1
    model.started.clear()
    model.resume.clear()
    task = asyncio.create_task(engine.search(access, "青竹书房", mode="dense"))
    await asyncio.wait_for(model.started.wait(), 2)
    epoch += 1
    engine.clear()
    model.resume.set()
    revoked = await task
    assert not revoked["paths"] and not revoked["text"]
    assert not (await engine.search(access, "青竹", mode="dense"))["selected"]


async def test_singleflight_cancellation_does_not_poison_followers_or_new_epoch():
    cache = Cache(2, 60)
    started = asyncio.Event()
    release = asyncio.Event()

    async def delayed():
        started.set()
        await release.wait()
        return 1

    leader = asyncio.create_task(cache.resolve("key", delayed, {}, "test"))
    await started.wait()
    follower = asyncio.create_task(cache.resolve("key", delayed, {}, "test"))
    await asyncio.sleep(0)
    leader.cancel()
    with pytest.raises(asyncio.CancelledError):
        await leader
    with pytest.raises(TimeoutError):
        await follower
    assert cache.get("key") is None
    started.clear()
    old = asyncio.create_task(cache.resolve("key", delayed, {}, "test"))
    await started.wait()
    cache.clear()
    cache.put("key", 2)
    release.set()
    assert await old == 1
    assert cache.get("key") == 2


@pytest.mark.parametrize("cleanup", [0.01, 0.4])
async def test_slow_embedding_cannot_consume_local_fallback_or_cache_late_data(
    db, cleanup
):
    pytest.importorskip("numpy")

    class LateModel(AxisModel):
        late = True

        async def embed(self, texts, *, query, persona_id, lab=False):
            if query and self.late:
                try:
                    await asyncio.sleep(10)
                except asyncio.CancelledError:
                    await asyncio.sleep(cleanup)
                    return [[1.0] + [0.0] * (self.size - 1)]
            return await super().embed(
                texts, query=query, persona_id=persona_id, lab=lab
            )

    model = LateModel()
    engine = RecallEngine(
        db, model, {**DEFAULTS, "embedding_provider": "fake", "model_timeout": 0.08}
    )
    await db.write(lambda c: add(c, "a", "青竹书房靠近山谷。"))
    await db.write(lambda c: add(c, "b", "黄昏散步到古桥。"))
    await engine.index_batch()
    question = "还记得青竹书房在哪里吗？"
    result = await engine.search(OWN, question, mode="hybrid", retrieval_ms=450)
    assert "山谷" in result["text"] and result["degraded"]
    assert "语义" not in result["paths"]
    model.late = False
    recovered = await engine.search(OWN, question, mode="hybrid", retrieval_ms=450)
    assert recovered["paths"]["语义"][0]["text"] == "青竹书房靠近山谷。"
    assert not recovered["cache"]["查询向量"]


async def test_three_model_steps_can_each_exceed_the_local_sql_budget(db):
    pytest.importorskip("numpy")
    phases = []

    class Network(AxisModel):
        def rerank_fingerprint(self):
            return "test"

        async def embed(self, texts, *, query, persona_id, lab=False):
            if query:
                await asyncio.sleep(0.10)
                phases.append("embedding")
            return await super().embed(
                texts, query=query, persona_id=persona_id, lab=lab
            )

        async def rerank(self, query, documents, *, persona_id, lab):
            await asyncio.sleep(0.10)
            phases.append("rerank")
            return [0.5] * len(documents)

        async def deep(self, prompt, *, persona_id, lab):
            await asyncio.sleep(0.10)
            phases.append("deep")
            return '{"keep":[0]}'

    engine = RecallEngine(
        db,
        Network(),
        {
            **DEFAULTS,
            "mode": "deep",
            "deep_llm": True,
            "rerank": True,
            "embedding_provider": "test",
            "rerank_provider": "test",
            "deep_provider": "test",
            "model_timeout": 0.25,
            "retrieval_ms": 50,
        },
    )
    await db.write(lambda c: add(c, "a", "青竹书房的窗帘是棉布。"))
    await db.write(lambda c: add(c, "b", "青竹书房的窗台是木制。"))
    await engine.index_batch()
    result = await engine.search(OWN, "详细回忆青竹书房有哪些布置？")
    assert phases == ["embedding", "rerank", "deep"]
    assert "青竹书房" in result["text"] and not result["degraded"]

    # Interactive lookup shares one deadline across the same three stages.
    phases.clear()
    engine.clear()
    began = time.perf_counter()
    result = await engine.search(
        OWN, "详细回忆青竹书房有哪些布置？", deadline=began + 0.25, retrieval_ms=250
    )
    assert time.perf_counter() - began < 0.25
    assert phases == ["embedding"] and result["online_timeout"]
    assert "青竹书房" in result["text"]
    await engine.stop()


async def test_damaged_shadow_postings_cannot_replace_a_compatible_active_index(db):
    pytest.importorskip("numpy")
    engine = RecallEngine(db, AxisModel(), {**DEFAULTS, "vector_batch": 1})
    first = await db.write(lambda c: add(c, "a", "青竹书房"))
    await db.write(lambda c: add(c, "b", "黄昏散步"))
    await engine.index_batch()
    assert (await engine.index_batch())["state"] == "ready"
    await engine.rebuild()
    await engine.index_batch()
    await db.write(
        lambda c: (
            c.execute(
                "DELETE FROM recall_buckets WHERE generation=(SELECT target FROM recall_state) AND memory_id=?",
                (first,),
            ).rowcount
        ),
        changed=False,
    )
    assert (await check_indexes(db))["vector_invalid"] == 1
    assert (await engine.index_batch())["state"] == "building"
    active = await engine.search(OWN, "青竹", mode="dense")
    assert active["paths"]["语义"][0]["id"] == first
    await engine.index_batch()
    assert (await engine.index_batch())["state"] == "ready"
    assert not any((await check_indexes(db)).values())


@pytest.mark.parametrize("case", ["empty", "all_filtered", "lagging"])
async def test_dense_supplements_only_authorized_local_evidence_once(
    db, monkeypatch, case
):
    pytest.importorskip("numpy")
    from yun.recall import vectors

    model = AxisModel()
    engine = RecallEngine(db, model, DEFAULTS)
    distractor = await db.write(lambda c: add(c, "a", "白沙餐厅在海边。"))
    await db.write(
        lambda c: add(
            c, "b", "青竹书房在别人的家里。", replace(ME, user_id="other"), scope="user"
        )
    )
    if case == "lagging":
        await engine.index_batch()
    target = await db.write(lambda c: add(c, "c", "青竹书房在山谷里。"))
    if case != "lagging":
        await engine.index_batch()
        monkeypatch.setattr(
            vectors,
            "neighbors",
            lambda *_: [] if case == "empty" else [(distractor, 1.0)],
        )
    result = await engine.search(OWN, "你还记得「青竹书房」在哪里吗？", mode="dense")
    assert [r["id"] for r in result["selected"]] == [target]
    assert "别人" not in repr(result)
    assert result["paths"]["全文"] and result["degraded"]
    assert sum(query for query, *_ in model.calls) == 1


async def test_cancel_resistant_provider_cannot_delay_or_overwrite_chat(db):
    pytest.importorskip("numpy")
    cancelled = asyncio.Event()
    release = asyncio.Event()

    class Slow(AxisModel):
        async def embed(self, texts, *, query, persona_id, lab=False):
            if query:
                try:
                    await release.wait()
                except asyncio.CancelledError:
                    cancelled.set()
                    await release.wait()
            return await super().embed(
                texts, query=query, persona_id=persona_id, lab=lab
            )

    model = Slow()
    engine = RecallEngine(db, model, {**DEFAULTS, "embedding_provider": "test"})
    await db.write(lambda c: add(c, "a", "青竹书房位于山谷。"))
    await engine.index_batch()
    try:
        began = time.perf_counter()
        result = await asyncio.wait_for(
            engine.search(OWN, "青竹书房在哪里？", mode="dense", deadline=began + 0.25),
            1,
        )
        assert time.perf_counter() - began < 0.25
        assert "山谷" in result["text"] and result["online_timeout"]
        before = repr(result)
        await asyncio.wait_for(cancelled.wait(), 1)
        release.set()
        await asyncio.sleep(0.02)
        assert repr(result) == before and "语义" not in result["paths"]
        fresh = await engine.search(OWN, "青竹书房在哪里？", mode="dense")
        assert not fresh["cache"]["查询向量"]
    finally:
        release.set()
        await engine.stop()


@pytest.mark.parametrize("limit", [1, 2])
async def test_chat_has_a_shared_deadline_and_priority_while_indexer_is_busy(
    tmp_path, limit
):
    pytest.importorskip("numpy")
    from types import SimpleNamespace

    from yun.config import nested
    from yun.service import Memory

    started = asyncio.Event()
    release = asyncio.Event()
    calls = []

    class Encoder:
        def meta(self):
            return SimpleNamespace(id="test", model="slow")

        async def get_embeddings(self, texts):
            if texts == ["background"]:
                calls.append("background")
                started.set()
                await release.wait()
            return [[1.0, 0.0] for _ in texts]

        async def get_embedding(self, text):
            calls.append("query")
            return [1.0, 0.0]

    cfg = {
        **DEFAULTS,
        "embedding_provider": "test",
        "mode": "dense",
        "chat_recall_ms": 300,
        "model_concurrency": limit,
    }
    encoder = Encoder()
    mem = Memory(
        SimpleNamespace(get_all_embedding_providers=lambda: [encoder]),
        nested(cfg),
        tmp_path,
    )
    await mem.open()
    try:
        await mem.scheduler.stop()
        await mem.db.write(lambda c: add(c, "a", "青竹书房在山谷里。"))
        await mem.engine.index_batch()
        access = await mem.access(ME)
        async with asyncio.TaskGroup() as tasks:
            tasks.create_task(
                mem.provider.embed(["background"], query=False, persona_id="persona")
            )
            try:
                await asyncio.wait_for(started.wait(), 2)
                began = time.perf_counter()
                result = await mem.recall(access, "青竹书房在哪里？")
                assert time.perf_counter() - began < 0.30
                assert "山谷" in result["text"]
                states = {r["state"] for r in mem.activity.recent}
                if limit == 1:
                    assert calls == ["background"]
                    assert {"online_wait", "online_timeout", "local_fallback"} <= states
                else:
                    assert calls == ["background", "query"]
                    assert not result["degraded"]
            finally:
                release.set()
    finally:
        await mem.close()
