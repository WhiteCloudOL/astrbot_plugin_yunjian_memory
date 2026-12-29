"""Scale test for the actual local store and search pipeline, using synthetic data only."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import math
import os
import platform
import random
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import time
from collections import Counter
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np
import psutil

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from yun.access import Access, Identity  # noqa: E402
from yun.config import DEFAULTS  # noqa: E402
from yun.db import Database  # noqa: E402
from yun.prompts import context_header  # noqa: E402
from yun.recall import (  # noqa: E402
    RecallEngine,
    check_indexes,
    count_tokens,
    rebuild_text,
)
from yun.recall.cache import Cache  # noqa: E402
from yun.recall.query import analyze  # noqa: E402
from yun.recall.retrieve import Hit, Paths, _text_path, hydrate  # noqa: E402
from yun.recall.selection import _FOOTER, Candidate, _line  # noqa: E402
from yun.recall.text import terms  # noqa: E402
from yun.recall.vectors import VectorIndex  # noqa: E402
from yun.records import remember, source  # noqa: E402
from yun.write import Draft  # noqa: E402

CLOCK = datetime(2026, 12, 17, 14).timestamp()
DAY = 86400
SEED = 261217
DIMENSION = 128
K = 5
BUDGET = 480
CONFIG = {**DEFAULTS, "vector_batch": 128, "max_tokens": BUDGET}
OWNER = Identity(
    "local", "bench", "b1", "p1", "u1", "", "window1", "bench:FriendMessage:u1"
)
METHODS = ("bm25", "dense", "rrf", "rrf_rerank", "default")


@dataclass(frozen=True)
class Case:
    """A retrieval target, independent of the mock vectorizer and reranker."""

    kind: str
    text: str
    gold: tuple[int, ...] = ()
    who: Identity = OWNER


class FeatureMock:
    """Signed feature hashing and term coverage. Neither component is a language model."""

    def __init__(self) -> None:
        self.calls: Counter[str] = Counter()

    def fingerprint(self) -> str:
        return f"synthetic-signed-bigrams-v1-{DIMENSION}"

    def rerank_fingerprint(self) -> str:
        return "synthetic-overlap-v1"

    def deep_fingerprint(self) -> str:
        return ""

    async def embed(self, texts, *, query, persona_id, lab=False):
        self.calls["embedding"] += 1
        output = []
        for text in texts:
            row = [0.0] * DIMENSION
            for word in terms(text):
                key = hashlib.blake2s(word.encode(), digest_size=4).digest()
                slot = int.from_bytes(key[:3], "little") % DIMENSION
                row[slot] += (1 if key[3] & 1 else -1) * math.sqrt(min(len(word), 5))
            if not any(row):
                row[0] = 1.0
            output.append(row)
        return output

    async def rerank(self, query, documents, *, persona_id, lab=False):
        self.calls["rerank"] += 1
        words = set(terms(query))
        return [len(words & set(terms(d))) / max(1, len(words)) for d in documents]

    async def deep(self, prompt, *, persona_id, lab=False):
        raise AssertionError("The scale test must not call a language model")


def insert_example(
    c: sqlite3.Connection,
    key: str,
    text: str,
    age: float,
    *,
    who: Identity = OWNER,
    kind: str = "episode",
    title: str = "",
    scope: str | None = None,
    **fields,
) -> int:
    """Use production source and memory transactions for targets and distractors."""
    at = CLOCK - age * DAY
    evidence = source(c, who, key, text, at, processed=True)
    if evidence is None:
        raise ValueError("Invalid synthetic example")
    proposal = Draft(
        text,
        kind,
        (evidence.id,),
        event_at=at,
        valid_from=at,
        entities=((title, "project", "涉及"),) if title else (),
        **fields,
    )
    return remember(c, who, proposal, CONFIG, now=at, scope=scope)


def targets(c: sqlite3.Connection) -> list[Case]:
    """Construct the same labeled examples before adding each scale's background."""
    cases = []
    families = ("青杉", "江南", "星河", "花火", "白桦", "竹林", "海棠", "寒山")
    objects = ("信笺", "花园", "时钟", "灯塔")
    languages = ("Rust", "Python", "Swift", "Java", "Go")
    colors = ("珊瑚色", "海蓝色", "浅紫色", "琥珀色", "松绿色", "米白色", "橘红色")
    for i, topic in enumerate(a + b for a in families for b in objects):
        dev = insert_example(
            c,
            f"d{i}",
            f"我用 {languages[i % len(languages)]} 开发了「{topic}」项目的离线同步功能。",
            30 + i % 10,
            title=topic,
        )
        icon = insert_example(
            c,
            f"i{i}",
            f"「{topic}」项目的图标采用了{colors[i % len(colors)]}的纸船。",
            5 + i % 4,
            kind="fact",
            title=topic,
        )
        cases.extend(
            [
                Case("fact", f"我开发「{topic}」项目用了什么语言？", (dev,)),
                Case("fact", f"我的「{topic}」项目图标是什么颜色？", (icon,)),
                Case("natural", f"还记得我为{topic}做的离线功能吗？", (dev,)),
                Case("natural", f"{topic} 的纸船画成了什么颜色，你还记得吗？", (icon,)),
                Case(
                    "multi", f"请总结我的「{topic}」项目开发语言和图标。", (dev, icon)
                ),
            ]
        )
    for i in range(12):
        for j in range(2):
            day = i + 1 + j * 3
            alias = f"河岸 Q{i + 10}"
            doc = insert_example(
                c,
                f"t{i}-{j}",
                f"我在{alias}参加了{('观星', '摄影')[j]}活动。",
                17 - day,
            )
            cases.append(
                Case("time", f"12月{day}号我在{alias}参加了什么活动？", (doc,))
            )
        person = replace(
            OWNER, user_id=f"pref{i}", source_session_id=f"bench:FriendMessage:pref{i}"
        )
        for n, drink in enumerate(("奶茶", "咖啡")):
            claim = f"我喜欢喝{drink}。" if not n else f"我现在改喝{drink}。"
            doc = insert_example(
                c,
                f"p{i}-{n}",
                claim,
                24 - 21 * n,
                who=person,
                kind="preference",
                attribute="preference.drink",
                value=drink,
            )
            question = ("以前", "现在")[n] + (
                "我爱喝什么？",
                "我喜欢喝什么？",
                "我常喝什么？",
            )[i % 3]
            cases.append(Case(("prior", "current")[n], question, (doc,), person))
        forbidden = (
            replace(
                OWNER, user_id="other", source_session_id="bench:FriendMessage:other"
            ),
            replace(OWNER, persona_id="other"),
            replace(OWNER, bot_id="other"),
            OWNER,
        )[i % 4]
        viewer = (
            replace(
                OWNER,
                group_id="612345",
                conversation_id="group-window",
                source_session_id="bench:GroupMessage:612345",
            )
            if i % 4 == 3
            else OWNER
        )
        insert_example(
            c,
            f"blocked{i}",
            f"我打算把「私有 Z{100 + i}」项目改成深色主题。",
            15,
            who=forbidden,
            kind="fact",
            # The default persona scope can span accounts and groups. Only
            # the session-private samples require an explicit narrower grant.
            scope="session" if i % 4 in (0, 3) else None,
        )
        cases.append(
            Case("privacy", f"我在「私有 Z{100 + i}」项目用了什么主题？", (), viewer)
        )
        cases.append(Case("absent", f"我的「云谷 N{300 + i}」项目是哪年启动的？"))
        unknown = ("水墨", "紫荆", "飞鸟", "莺歌")[i // 3] + ("日记", "航线", "手册")[
            i % 3
        ]
        cases.append(Case("absent", f"我的{unknown}项目几号发布的？"))
    # A separate stress stratum uses paraphrases, with few shared surface forms.
    # The mock has no synonym dictionary and gets only the literal input.
    for i, (record, question) in enumerate(
        (
            ("我把手机换成了折叠屏。", "新买的智能机是什么形态的？"),
            ("我家养了两只橘猫。", "我的宠物里面有多少只喵星人？"),
            ("我每天骑单车去公司。", "平日上下班我乘坐哪种交通工具？"),
            ("我已在图书馆借了三本侦探小说。", "我最近从馆里带回家几本推理读物？"),
            ("我的第一份工作是在报社写稿。", "刚参加工作时我供职于哪类单位？"),
            ("我常用一台黑胶唱机听音乐。", "我播放唱片时用的设备叫什么？"),
            ("我放假时在花圃种了薄荷。", "假期我栽种的香草叫什么名字？"),
            ("我们一家搭乘轮船去了舟山。", "上回全家坐船抵达的地方是哪里？"),
            ("新租的房子朝向正南。", "我目前租住的房子面向什么方位？"),
            ("我在杭州的书市淘到了一本绝版诗集。", "我去杭州时在旧书摊买了哪种书？"),
            ("我家厨房的墙砖是浅绿色的。", "家里做饭的房间内墙选了什么颜色？"),
            ("我用胡桃木做了一个台灯底座。", "台灯下面的支撑部分采用了哪种木材？"),
        )
    ):
        doc = insert_example(c, f"paraphrase{i}", record, i + 1)
        cases.append(Case("paraphrase", question, (doc,)))
    cases.extend(
        Case("chat", s)
        for s in ("好", "好的", "明白了", "晚安", "谢谢", "你好", "收到", "嗯嗯")
    )
    random.Random(SEED).shuffle(cases)
    return cases


def fill(c: sqlite3.Connection, start: int, stop: int) -> None:
    """Add unrelated but lexically overlapping records to large and small scopes."""
    places = ("南桥", "湖畔", "山谷", "东郊", "书店", "车站", "旧港", "小镇")
    actions = (
        "测试了项目同步",
        "调整了图标颜色",
        "参加了书展",
        "学习了编程语言",
        "记录了咖啡口味",
    )
    for i in range(start, stop):
        person = (
            OWNER
            if i % 4
            else replace(
                OWNER,
                user_id=f"alt{i % 47}",
                source_session_id=f"bench:FriendMessage:alt{i % 47}",
            )
        )
        subject = places[i % len(places)]
        body = f"今天我在{subject}{actions[i % len(actions)]}，编号 R{i:06}。"
        insert_example(c, str(i), body, (i % 4000 + 1) / 170, who=person, title=subject)


class Runner:
    """Compare fixed top-k policies under identical time, ACL and rendering rules."""

    def __init__(self, db: Database, method: str) -> None:
        self.db, self.method = db, method
        self.mock = FeatureMock()
        self.engine = RecallEngine(db, self.mock, CONFIG)
        self.vectors = VectorIndex(db, self.mock, CONFIG)
        self.lexical = Cache(CONFIG["cache_size"], CONFIG["cache_ttl"])
        self.scores = Cache(CONFIG["cache_size"], CONFIG["cache_ttl"])

    async def run(self, case: Case) -> tuple[list[int], str, dict[str, bool], bool]:
        access = Access(case.who, CONFIG)
        if self.method == "default":
            result = await self.engine.search(access, case.text, now=CLOCK)
            return (
                [r["id"] for r in result["selected"]],
                result["text"],
                result["cache"],
                bool(result["degraded"]),
            )
        q = analyze(
            case.text,
            recent=(),
            now=CLOCK,
            limit=BUDGET,
            explicit=False,
            start=None,
            end=None,
        )
        cache: dict[str, bool] = {}
        if not q.budget:
            return [], "", cache, False
        paths: Paths = {}
        where = q.where(access, CLOCK)
        if self.method != "dense":
            lexical = q if q.words else replace(q, words=terms(q.text)[:18])
            paths["全文"] = await self.lexical.resolve(
                (access.key, case.text),
                lambda: self.db.read(
                    lambda c: _text_path(
                        c, where, lexical, self.db.fts, audiences=access.audiences
                    )
                ),
                cache,
                "全文",
            )
        if self.method != "bm25":
            dense = await self.vectors.search(
                access, q.text, where, lab=False, cache=cache
            )
            paths["语义"] = tuple(Hit(i, score) for i, score in dense)
        rows = await self.db.read(lambda c: hydrate(c, q, access, CLOCK, CONFIG, paths))
        ranks: Counter[int] = Counter()
        for hits in paths.values():
            for rank, hit in enumerate(hits, 1):
                if hit.doc in rows:
                    ranks[hit.doc] += 1 / (60 + rank)
        ids = sorted(ranks, key=lambda i: -ranks[i])
        if self.method == "rrf_rerank" and len(ids) > 1:
            ids = ids[:12]
            documents = [rows[i]["text"] for i in ids]
            res = await self.scores.resolve(
                (access.key, q.text, tuple(ids)),
                lambda: self.mock.rerank(
                    q.text, documents, persona_id=case.who.persona_id
                ),
                cache,
                "重排序",
            )
            ids = [
                doc
                for _, doc in sorted(
                    zip(res, ids, strict=True), key=lambda pair: -pair[0]
                )
            ]
        order = []
        lines = []
        header = context_header(CONFIG, compact=q.intent == "简短交流")
        room = q.budget - count_tokens(header + _FOOTER)
        for doc in ids[:K]:
            item = Candidate(rows[doc], 0.0, frozenset(), (), (), None, False)
            line = _line(item, q, room)
            if line:
                order.append(doc)
                lines.append(line)
                room -= count_tokens(line)
        return order, header + "".join(lines) + _FOOTER if lines else "", cache, False


def latency(ms: list[float]) -> dict[str, float]:
    """Use nearest-rank percentiles and retain outlier information."""
    ordered = sorted(ms)
    values = {
        f"p{p}": round(ordered[math.ceil(p * len(ordered) / 100) - 1], 3)
        for p in (50, 95, 99)
    }
    values["max"] = round(ordered[-1], 3)
    values["mean"] = round(statistics.fmean(ordered), 3)
    return values


async def measure(db: Database, method: str, cases: list[Case]) -> dict[str, Any]:
    """Measure cold search and a same-order cache pass. Audit grants outside timings."""
    runner = Runner(db, method)
    recall = []
    reciprocal = []
    ndcg = []
    top1 = []
    tokens = []
    seen: Counter[str] = Counter()
    correct: Counter[str] = Counter()
    top: Counter[str] = Counter()
    answers = []
    metrics: dict[str, Any] = {}
    selected = irrelevant = errors = 0
    for part in ("cold", "warm"):
        durations = []
        hits = checks = 0
        degraded = 0
        before = runner.mock.calls.copy()
        for case in cases:
            begin = time.perf_counter()
            ids, context, cache, fallback = await runner.run(case)
            durations.append((time.perf_counter() - begin) * 1000)
            hits += sum(cache.values())
            checks += len(cache)
            degraded += int(fallback)
            if part == "warm":
                continue
            seen[case.kind] += 1
            tokens.append(count_tokens(context))
            if tokens[-1] > BUDGET:
                raise AssertionError("Over budget")
            answers.append((case, ids))
            ranked = ids[:K]
            selected += len(ids)
            irrelevant += len(set(ids) - set(case.gold))
            if not case.gold:
                correct[case.kind] += int(not ids)
                continue
            positions = [i for i, doc in enumerate(ranked, 1) if doc in case.gold]
            correct[case.kind] += len(positions) / len(case.gold)
            top[case.kind] += int(1 in positions)
            top1.append(int(1 in positions))
            recall.append(len(positions) / len(case.gold))
            reciprocal.append(1 / positions[0] if positions else 0)
            ideal = sum(
                1 / math.log2(i + 1) for i in range(1, 1 + min(K, len(case.gold)))
            )
            ndcg.append(sum(1 / math.log2(i + 1) for i in positions) / ideal)
        calls = runner.mock.calls - before
        metrics[part] = {
            "queries": len(cases),
            "latency_ms": latency(durations),
            "degraded": degraded,
            "cache_hits": hits,
            "cache_checks": checks,
            "cache_hit_rate": round(hits / max(1, checks), 5),
            "model_calls": dict(calls),
            "calls_per_query": round(calls.total() / len(cases), 5),
        }
    documents = set(doc for _, ids in answers for doc in ids)
    allowed = await db.read(
        lambda c: {
            row["id"]: dict(row)
            for row in c.execute(
                "SELECT * FROM memories WHERE id IN ("
                + ",".join("?" for _ in documents)
                + ")",
                tuple(documents),
            )
        }
    )
    stale = 0
    for case, ids in answers:
        access = Access(case.who, CONFIG)
        errors += sum(not access.allows(allowed[i]) for i in ids)
        stale += sum(
            allowed[i]["state"] in {"expired", "superseded"} and i not in case.gold
            for i in ids
        )
    unanswerable = seen["privacy"] + seen["absent"]
    wrong = unanswerable - correct["privacy"] - correct["absent"]
    metrics.update(
        {
            "recall_at_5": round(statistics.fmean(recall), 5),
            "mrr_at_5": round(statistics.fmean(reciprocal), 5),
            "ndcg_at_5": round(statistics.fmean(ndcg), 5),
            "top1": round(statistics.fmean(top1), 5),
            "abstention": round(1 - wrong / unanswerable, 5),
            "negative_injection": round(wrong / unanswerable, 5),
            "chat_skip": round(correct["chat"] / seen["chat"], 5),
            "selected_rows": selected,
            "irrelevant_rows": irrelevant,
            "irrelevant_row_rate": round(irrelevant / max(1, selected), 5),
            "privacy_violations": errors,
            "stale_rows": stale,
            "tokens_mean": round(statistics.fmean(tokens), 2),
            "tokens_max": max(tokens),
            "by_kind": {
                name: {
                    "n": n,
                    "recall_or_abstention": round(correct[name] / n, 5),
                    **({"top1": round(top[name] / n, 5)} if name in top else {}),
                }
                for name, n in sorted(seen.items())
            },
        }
    )
    return metrics


async def index(
    engine: RecallEngine, mock: FeatureMock, *, rebuild: bool
) -> dict[str, Any]:
    """Pump the normal incremental indexer with no inter-batch delay."""
    before = mock.calls["embedding"]
    start = time.perf_counter()
    state = await (engine.rebuild() if rebuild else engine.index_status())
    while state["state"] != "ready":
        if state["state"] != "building":
            raise RuntimeError(state)
        prev = state["indexed"]
        state = await engine.index_batch()
        if state["state"] != "ready" and state["indexed"] <= prev:
            raise RuntimeError(state)
    return {
        "seconds": round(time.perf_counter() - start, 3),
        "calls": mock.calls["embedding"] - before,
        "indexed": state["indexed"],
        "dimension": state["dimension"],
        "vector_payload_bytes": state["bytes"],
    }


async def footprint(db: Database) -> dict[str, int]:
    """Report live pages and actual file allocation, including free pages."""
    pages = await db.read(
        lambda c: {
            p: c.execute(f"PRAGMA {p}").fetchone()[0]
            for p in ("page_count", "page_size", "freelist_count")
        }
    )
    wal = Path(str(db.path) + "-wal")
    wal_bytes = await asyncio.to_thread(
        lambda: wal.stat().st_size if wal.exists() else 0
    )
    return {
        "live_bytes": (pages["page_count"] - pages["freelist_count"])
        * pages["page_size"],
        "db_bytes": db.path.stat().st_size,
        "wal_bytes": wal_bytes,
    }


async def run_size(size: int) -> dict[str, Any]:
    """Run one corpus size inside a new temporary database."""
    task: dict[str, Any] = {"size": size}
    process = psutil.Process()
    task["rss_start_bytes"] = process.memory_info().rss
    with tempfile.TemporaryDirectory(prefix="yunjian-scale-") as directory:
        db = Database(Path(directory))
        await db.open()
        try:
            if not db.fts:
                raise RuntimeError("Testing BM25 requires SQLite FTS5")
            start = time.perf_counter()
            cases = await db.write(targets)
            n = await db.read(
                lambda c: c.execute("SELECT count(*) FROM memories").fetchone()[0]
            )
            for i in range(n, size, 512):
                await db.write(lambda c, i=i: fill(c, i, min(i + 512, size)))
            actual = await db.read(
                lambda c: c.execute("SELECT count(*) FROM memories").fetchone()[0]
            )
            if actual != size:
                raise AssertionError((actual, size))
            task["ingest_seconds"] = round(time.perf_counter() - start, 3)
            sys.stderr.write(f"{size} ingestion: {task['ingest_seconds']} s\n")
            mock = FeatureMock()
            engine = RecallEngine(db, mock, CONFIG)
            task["vectors"] = await index(engine, mock, rebuild=False)
            task["initial_database"] = await footprint(db)
            task["strategies"] = {}
            sys.stderr.write(
                f"{size} initial vectors: {task['vectors']['seconds']} s\n"
            )
            for method in METHODS:
                metrics = await measure(db, method, cases)
                task["strategies"][method] = metrics
                sys.stderr.write(
                    f"{size} {method}: R@5 {metrics['recall_at_5']} "
                    f"P95 {metrics['cold']['latency_ms']['p95']} ms\n"
                )
            task["rss_after_search_bytes"] = process.memory_info().rss
            start = time.perf_counter()
            task["text_rebuilt"] = await rebuild_text(db)
            task["text_rebuild_seconds"] = round(time.perf_counter() - start, 3)
            # Rebuild returns memory rows, including those whose terms were already current.
            indexed = await db.read(
                lambda c: c.execute(
                    "SELECT count(*) FROM recall_memory_fts"
                ).fetchone()[0]
            )
            if task["text_rebuilt"] != size or indexed != size:
                raise AssertionError((task["text_rebuilt"], indexed, size))
            task["vector_rebuild"] = await index(engine, mock, rebuild=True)
            task["full_rebuild_seconds"] = round(time.perf_counter() - start, 3)
            task["before_cleanup"] = await footprint(db)
            start = time.perf_counter()
            while (
                await db.read(
                    lambda c: c.execute(
                        "SELECT count(*) FROM recall_generation"
                    ).fetchone()[0]
                )
                > 1
            ):
                await engine.index_batch()
            task["cleanup_seconds"] = round(time.perf_counter() - start, 3)
            task["after_cleanup"] = await footprint(db)
            task["consistency"] = await check_indexes(db)
            if any(task["consistency"].values()):
                raise AssertionError(task["consistency"])
        finally:
            await db.close()
        task["closed_db_bytes"] = db.path.stat().st_size
    task["peak_working_set_bytes"] = getattr(process.memory_info(), "peak_wset", None)
    return task


def main() -> None:
    """Isolate memory peaks by launching one child process per corpus size."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sizes", type=int, nargs="+", default=[1000, 10000, 100000])
    parser.add_argument("--worker", type=int, help=argparse.SUPPRESS)
    parser.add_argument(
        "--output",
        type=Path,
        default=Path(__file__).parent / "results" / "scale-windows.json",
    )
    args = parser.parse_args()
    if args.worker is not None:
        sys.stdout.write(json.dumps(asyncio.run(run_size(args.worker))))
        return
    run = {
        "date_local": datetime.now().astimezone().isoformat(timespec="seconds"),
        "environment": {
            "platform": platform.platform(),
            "python": platform.python_version(),
            "sqlite": sqlite3.sqlite_version,
            "numpy": np.__version__,
            "psutil": psutil.__version__,
            "cpu": platform.processor(),
            "logical_cpus": os.cpu_count(),
            "ram_bytes": psutil.virtual_memory().total,
        },
        "parameters": {
            "seed": SEED,
            "clock": datetime.fromtimestamp(CLOCK).astimezone().isoformat(),
            "embedding": "synthetic signed feature hashing",
            "dimension": DIMENSION,
            "rerank": "synthetic query term coverage",
            "k": K,
            "max_tokens": BUDGET,
            "vector_batch": CONFIG["vector_batch"],
            "retrieval_ms": CONFIG["retrieval_ms"],
            "cache_size": CONFIG["cache_size"],
            "cache_ttl": CONFIG["cache_ttl"],
            "llm": False,
            "real_user_data": False,
        },
        "runs": [],
    }
    for size in args.sizes:
        proc = subprocess.run(
            [sys.executable, str(Path(__file__).resolve()), "--worker", str(size)],
            check=True,
            stdout=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            env={**os.environ, "PYTHONUTF8": "1"},
        )
        run["runs"].append(json.loads(proc.stdout))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(run, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    main()
