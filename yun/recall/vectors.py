"""Durable batch indexing, generation promotion and same-model query checks."""

from __future__ import annotations

import asyncio
import sqlite3
import time
from collections.abc import Mapping
from itertools import batched, islice
from typing import TYPE_CHECKING, Any, Protocol

from ..access import digest
from .cache import Cache
from .dense import buckets, neighbors, normalize_batch
from .schema import BANDS

if TYPE_CHECKING:
    from ..access import Access
    from ..db import Database


class Models(Protocol):
    """Host-side provider adapter contract; no API credentials enter this layer."""

    def fingerprint(self) -> str: ...
    def rerank_fingerprint(self) -> str: ...
    def deep_fingerprint(self) -> str: ...
    async def embed(
        self, texts: list[str], *, query: bool, persona_id: str, lab: bool = False
    ) -> list[list[float]]: ...
    async def rerank(
        self, query: str, documents: list[str], *, persona_id: str, lab: bool = False
    ) -> list[float]: ...
    async def deep(self, prompt: str, *, persona_id: str, lab: bool = False) -> str: ...


def _generation(model: str, dimension: int) -> str:
    return digest(model, dimension, "text", "l2-f32le", "gaussian-lsh-8x12-v1")


def _prepare(conn: sqlite3.Connection, model: str, dimension: int = 0) -> int:
    """Create a shadow index and immediately fence off incompatible old vectors."""
    generation = conn.execute(
        "INSERT INTO recall_generation(model,dimension,fingerprint) VALUES(?,?,?) RETURNING id",
        (model, dimension, _generation(model, dimension) if dimension else ""),
    ).fetchone()[0]
    conn.execute(
        "UPDATE recall_state SET target=?,total=(SELECT count(*) FROM memories),"
        "epoch=epoch+1 WHERE slot=1",
        (generation,),
    )
    conn.execute(
        "INSERT OR IGNORE INTO recall_pending(memory_id) SELECT id FROM memories"
    )
    return generation


def _head(conn: sqlite3.Connection) -> dict[str, Any]:
    return dict(
        conn.execute(
            "SELECT s.*,g.model,g.dimension,g.fingerprint,g.indexed,g.bytes,g.error,"
            "g.retry_at,g.failures FROM recall_state s LEFT JOIN recall_generation g "
            "ON s.target=g.id WHERE s.slot=1"
        ).fetchone()
    )


def _retire(conn: sqlite3.Connection) -> None:
    """Release superseded generations in bounded pieces outside the atomic switch."""
    old = conn.execute(
        "SELECT g.id FROM recall_generation g CROSS JOIN recall_state s "
        "WHERE g.id IS NOT s.active AND g.id IS NOT s.target ORDER BY g.id LIMIT 1"
    ).fetchone()
    if old:
        conn.execute(
            "DELETE FROM recall_vectors WHERE generation=? AND memory_id IN "
            "(SELECT memory_id FROM recall_vectors WHERE generation=? LIMIT 256)",
            (old[0], old[0]),
        )
        conn.execute(
            "DELETE FROM recall_generation WHERE id=? AND NOT EXISTS "
            "(SELECT 1 FROM recall_vectors WHERE generation=?)",
            (old[0], old[0]),
        )


class VectorIndex:
    """A bounded encoding pool feeds one generation-checked SQLite writer."""

    def __init__(
        self, db: Database, provider: Models, config: Mapping[str, Any]
    ) -> None:
        self.db = db
        self.provider = provider
        self._batch = int(config.get("vector_batch", 16))
        self._parallel = min(
            int(config.get("vector_concurrency", 1)),
            max(1, int(config.get("model_concurrency", 2)) - 1),
        )
        self._capacity = int(config.get("storage_mb", 2048)) * 1024 * 1024
        self._lock = asyncio.Lock()
        size = int(config.get("cache_size", 256))
        ttl = int(config.get("cache_ttl", 90))
        self.documents = Cache(size, ttl)
        self.queries = Cache(size, ttl)
        self.results = Cache(size, ttl)
        self._dimension_change = ("", 0)

    def clear(self) -> None:
        """Invalidate embedding and candidate caches on policy or configuration changes."""
        self.documents.clear()
        self.queries.clear()
        self.results.clear()
        self._dimension_change = ("", 0)

    def model(self) -> str:
        """Return an opaque deployment signature, or an empty string when disabled."""
        signature = self.provider.fingerprint()
        return (
            digest(signature, "text", "l2-f32le", "gaussian-lsh-8x12-v1")
            if signature
            else ""
        )

    async def status(self) -> dict[str, Any]:
        """Inspect progress without starting, retrying or counting a model call."""
        model = self.model()
        info = await self.db.read(_head)
        current = bool(
            model and info["model"] == model and self._dimension_change[0] != model
        )
        indexed = info["indexed"] if current else 0
        total = info["total"]
        error = info["error"] if current else ""
        if not model:
            state = "off"
        elif error:
            state = "failed"
        elif current and info["active"] == info["target"] and indexed == total:
            state = "ready"
        else:
            state = "building"
        return {
            "state": state,
            "total": total,
            "indexed": indexed,
            "pending": max(0, total - indexed) if model else 0,
            "dimension": info["dimension"] if current else 0,
            "fingerprint": (info["fingerprint"] if current else "") or model,
            "error": error,
            "bytes": info["bytes"] if current else 0,
        }

    async def rebuild(self) -> dict[str, Any]:
        """Enqueue the current corpus and leave the prior compatible index online."""
        async with self._lock:
            model = self.model()
            if model:
                self.clear()
                await self.db.write(lambda c: _prepare(c, model), changed=False)
        return await self.status()

    async def index_batch(self) -> dict[str, Any]:
        """Process at most the configured number of batches, leaving failures pending."""
        async with self._lock:
            model = self.model()
            if not model:
                return await self.status()
            head = await self.db.read(_head)
            changed, dimension = self._dimension_change
            if head["model"] != model or changed == model:
                await self.db.write(
                    lambda c: _prepare(c, model, dimension if changed == model else 0),
                    changed=False,
                )
                self.clear()
                head = await self.db.read(_head)
            if head["retry_at"] > time.time():
                return await self.status()
            await self.db.write(_retire, changed=False)
            rows: list[dict[str, Any]] = await self.db.read(
                lambda c: [
                    dict(row)
                    for row in c.execute(
                        "SELECT m.id,m.uid,m.text,m.persona_id,m.audience "
                        "FROM recall_pending p CROSS JOIN memories m ON p.memory_id=m.id "
                        "ORDER BY p.memory_id LIMIT ?",
                        (self._batch * self._parallel,),
                    )
                ]
            )
            if rows:
                await self._embed_rows(model, head, rows)
            elif (
                head["active"] != head["target"]
                or head["error"]
                or head["indexed"] != head["total"]
            ):
                await self.db.write(
                    lambda c: self._commit(c, head["target"], model, [], [], []),
                    changed=False,
                )
        return await self.status()

    async def _embed_rows(
        self, model: str, head: dict[str, Any], rows: list[dict[str, Any]]
    ) -> None:
        epoch = self.documents.epoch
        version = self.db.version
        gen = head["target"]
        keys = [
            (version, gen, model, r["persona_id"], r["audience"], digest(r["text"]))
            for r in rows
        ]
        found: dict[tuple, bytes] = {}
        pending: dict[str, dict[tuple, str]] = {}
        for key, row in zip(keys, rows, strict=True):
            if cached := self.documents.get(key):
                found[key] = cached
            else:
                pending.setdefault(row["persona_id"], {})[key] = row["text"]

        async def encode(persona: str, batch: tuple[tuple, ...]) -> dict[tuple, bytes]:
            values = await self.provider.embed(
                [pending[persona][key] for key in batch],
                query=False,
                persona_id=persona,
            )
            packed = await self.db.read(lambda _: normalize_batch(values, len(batch)))
            return dict(zip(batch, packed, strict=True))

        # Never queue a task per memory. Cancellation joins every child, and
        # a failed request cannot discard the other batches' completed work.
        batches = (
            (persona, batch)
            for persona, requests in pending.items()
            for batch in batched(requests, self._batch)
        )
        results = await asyncio.gather(
            *(
                encode(persona, batch)
                for persona, batch in islice(batches, self._parallel)
            ),
            return_exceptions=True,
        )
        if epoch != self.documents.epoch or model != self.model():
            return
        fresh: dict[tuple, bytes] = {}
        problem: Exception | None = None
        for result in results:
            if isinstance(result, Exception):
                problem = result
            elif isinstance(result, BaseException):
                raise result
            else:
                fresh.update(result)
        dimensions = {len(vector) // 4 for vector in fresh.values()}
        # Conflicting sizes in the same round are not a reliable model change.
        # Discard the round and retry after backoff instead of flipping indexes.
        if len(dimensions) > 1:
            problem = ValueError("Inconsistent embedding dimensions")
            fresh.clear()
            found.clear()
        elif dimensions and head["dimension"] and head["dimension"] not in dimensions:
            found.clear()
            # A second change during a rebuild may be a rolling deployment.
            # Back off once before discarding progress on the current shadow.
            if head["target"] != head["active"] and not head["failures"]:
                problem = ValueError("Embedding dimension changed during rebuild")
                fresh.clear()
        found.update(fresh)
        accepted = [
            (row, found[key])
            for row, key in zip(rows, keys, strict=True)
            if key in found
        ]
        vectors = [data for _, data in accepted]
        try:
            codes = await self.db.read(lambda _: buckets(vectors)) if vectors else []
        except Exception as exc:
            problem = exc
            accepted = []
            codes = []
        if epoch != self.documents.epoch or model != self.model():
            return
        if accepted:
            if head["dimension"] not in (0, len(vectors[0]) // 4):
                self.clear()
            elif version == self.db.version:
                for key, vector in fresh.items():
                    self.documents.put(key, vector)
        error = ""
        if problem:
            error = (
                "向量维度或数值无效，已安排重试"
                if isinstance(problem, (ValueError, TypeError, OverflowError))
                else "向量服务暂不可用，已安排重试"
            )

        def save(conn: sqlite3.Connection) -> None:
            if _head(conn)["target"] != gen:
                return
            if accepted:
                self._commit(
                    conn, gen, model, [row for row, _ in accepted], vectors, codes
                )
            if error:
                retry_at = time.time() + min(1800, 5 * 2 ** min(10, head["failures"]))
                conn.execute(
                    "UPDATE recall_generation SET error=?,failures=?,retry_at=? "
                    "WHERE id=(SELECT target FROM recall_state WHERE slot=1) "
                    "AND model=? AND retry_at<=? AND EXISTS(SELECT 1 FROM recall_pending)",
                    (error, head["failures"] + 1, retry_at, model, time.time()),
                )

        await self.db.write(save, changed=False)

    def _commit(
        self,
        conn: sqlite3.Connection,
        generation: int,
        model: str,
        rows: list[dict[str, Any]],
        vectors: list[bytes],
        codes: list[tuple[int, ...]],
    ) -> None:
        current = _head(conn)
        if generation != current["target"] or current["model"] != model:
            return
        size = len(vectors[0]) // 4 if vectors else current["dimension"]
        if current["dimension"] not in {0, size}:
            # Keep this first verified batch. The new generation, pending
            # rows and first vectors are published in one transaction.
            generation = _prepare(conn, model, size)
        page_size = conn.execute("PRAGMA page_size").fetchone()[0]
        pages = conn.execute("PRAGMA page_count").fetchone()[0]
        free = conn.execute("PRAGMA freelist_count").fetchone()[0]
        estimate = (pages - free) * page_size + len(rows) * (size * 4 + 512)
        if rows and estimate > self._capacity * 0.96:
            conn.execute(
                "UPDATE recall_generation SET error=?,retry_at=? WHERE id=?",
                (
                    "向量索引空间不足，请清理数据或提高容量上限",
                    time.time() + 1800,
                    generation,
                ),
            )
            return
        conn.execute(
            "UPDATE recall_generation SET dimension=?,fingerprint=?,"
            "failures=0,retry_at=0,error='' WHERE id=?",
            (size, _generation(model, size), generation),
        )
        for row, data, band in zip(rows, vectors, codes, strict=True):
            doc = row["id"]
            # A deletion, edit or restore may have occurred while waiting for the model.
            if not conn.execute(
                "SELECT 1 FROM memories WHERE id=? AND uid=? AND text=? AND audience=?",
                (doc, row["uid"], row["text"], row["audience"]),
            ).fetchone():
                continue
            conn.execute(
                "INSERT INTO recall_vectors(generation,memory_id,vector) VALUES(?,?,?)",
                (generation, doc, data),
            )
            conn.executemany(
                "INSERT INTO recall_buckets(generation,memory_id,code) VALUES(?,?,?)",
                ((generation, doc, code) for code in band),
            )
            conn.execute("DELETE FROM recall_pending WHERE memory_id=?", (doc,))
        info = _head(conn)
        if not conn.execute("SELECT 1 FROM recall_pending LIMIT 1").fetchone():
            ready = (
                info["indexed"] == info["total"]
                and info["bytes"] == 4 * size * info["total"]
            )
            if ready and info["active"] != generation:
                count = conn.execute(
                    "SELECT count(*) FROM recall_buckets WHERE generation=?",
                    (generation,),
                ).fetchone()[0]
                ready = count == BANDS * info["total"]
            if ready:
                conn.execute(
                    "UPDATE recall_state SET active=?,epoch=epoch+1 WHERE slot=1",
                    (generation,),
                )
            else:
                _prepare(conn, model)

    async def related(self, memory_id: int, limit: int) -> list[tuple[int, float]]:
        """Find maintenance candidates within exactly one owner and audience."""
        model = self.model()
        if not model or model == self._dimension_change[0]:
            return []

        def lookup(conn: sqlite3.Connection) -> list[tuple[int, float]]:
            now = time.time()
            row = conn.execute(
                "SELECT m.owner_id,m.audience,m.group_id,m.source_session_id,m.persona_id,v.vector,g.id,g.dimension,g.fingerprint "
                "FROM recall_state s JOIN recall_generation g ON s.active=g.id "
                "JOIN recall_generation t ON s.target=t.id "
                "JOIN recall_vectors v ON v.generation=g.id "
                "JOIN memories m ON m.id=v.memory_id "
                "WHERE s.slot=1 AND g.model=? AND m.id=? "
                "AND m.state IN ('active','fading','dormant') "
                "AND m.valid_from<=? AND (m.valid_to IS NULL OR m.valid_to>?) "
                "AND (t.model<>g.model OR t.dimension IN (0,g.dimension))",
                (model, memory_id, now, now),
            ).fetchone()
            if not row or row["fingerprint"] != _generation(model, row["dimension"]):
                return []
            where = (
                "m.owner_id=? AND m.audience=? AND m.group_id=? AND m.source_session_id=? AND m.persona_id=? AND m.id<>? "
                "AND m.state IN ('active','fading','dormant') "
                "AND m.valid_from<=? AND (m.valid_to IS NULL OR m.valid_to>?)",
                [
                    row["owner_id"],
                    row["audience"],
                    row["group_id"],
                    row["source_session_id"],
                    row["persona_id"],
                    memory_id,
                    now,
                    now,
                ],
            )
            if (
                not isinstance(row["vector"], bytes)
                or len(row["vector"]) != row["dimension"] * 4
            ):
                return []
            return neighbors(conn, where, row["id"], row["vector"])[: max(0, limit)]

        return await self.db.read(lookup)

    async def search(
        self,
        access: Access,
        query: str,
        where: tuple[str, list[Any]],
        *,
        lab: bool,
        cache: dict[str, bool],
        scope_key: str = "",
        coverage: dict[str, bool] | None = None,
    ) -> list[tuple[int, float]]:
        """Query only a fully promoted, fingerprint-matched index."""
        model = self.model()
        if not model or model == self._dimension_change[0]:
            raise RuntimeError("Embedding unavailable")
        meta = await self.db.read(
            lambda c: c.execute(
                "SELECT g.id,g.dimension,g.fingerprint,g.indexed,s.target,s.total "
                "FROM recall_state s JOIN recall_generation g ON g.id=s.active "
                "JOIN recall_generation t ON t.id=s.target WHERE s.slot=1 AND g.model=? "
                "AND (t.model<>g.model OR t.dimension IN (0,g.dimension))",
                (model,),
            ).fetchone()
        )
        if not meta:
            raise RuntimeError("Embedding index not ready")
        if coverage is not None:
            coverage["lagging"] = meta["indexed"] < meta["total"]
        if not meta["indexed"]:
            return []
        if meta["fingerprint"] != _generation(model, meta["dimension"]):
            raise RuntimeError("Embedding index signature mismatch")
        # A write changes the set of eligible rows, not the embedding of the
        # same question. Keep the query scoped to this caller and model.
        key = (access.key, meta["fingerprint"], digest(query), lab)
        epoch = self.queries.epoch

        async def embed() -> bytes:
            if not access.valid or model != self.model():
                raise RuntimeError("Stale request")
            values = await self.provider.embed(
                [query], query=True, persona_id=access.identity.persona_id, lab=lab
            )
            result = await self.db.read(lambda _: normalize_batch(values, 1)[0])
            if len(result) != 4 * meta["dimension"]:
                # Repeated foreground queries must not restart a shadow rebuild.
                if (
                    not lab
                    and access.valid
                    and epoch == self.queries.epoch
                    and model == self.model()
                    and meta["target"] == meta["id"]
                ):
                    self.clear()
                    self._dimension_change = (model, len(result) // 4)
                raise ValueError("Embedding dimension changed")
            return result

        vector = await self.queries.resolve(key, embed, cache, "查询向量")
        if not access.valid or epoch != self.queries.epoch or model != self.model():
            raise RuntimeError("Stale request")

        def lookup(conn: sqlite3.Connection) -> list[tuple[int, float]]:
            active = conn.execute(
                "SELECT active FROM recall_state WHERE slot=1"
            ).fetchone()
            if active[0] != meta["id"]:
                raise RuntimeError("Index changed during query")
            return neighbors(conn, where, meta["id"], vector)

        result_key = (
            key,
            self.db.version,
            meta["id"],
            meta["indexed"],
            scope_key or digest(where),
        )
        hits = await self.results.resolve(
            result_key, lambda: self.db.read(lookup), cache, "向量候选"
        )
        if not access.valid or epoch != self.queries.epoch or model != self.model():
            raise RuntimeError("Stale request")
        return hits
