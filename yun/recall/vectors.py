"""Durable batch indexing, generation promotion and same-model query checks."""

from __future__ import annotations

import asyncio
import sqlite3
import time
from collections.abc import Mapping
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
    async def embed(
        self, texts: list[str], *, query: bool, persona_id: str, lab: bool = False
    ) -> list[list[float]]: ...
    async def rerank(
        self, query: str, documents: list[str], *, persona_id: str, lab: bool = False
    ) -> list[float]: ...
    async def deep(self, prompt: str, *, persona_id: str, lab: bool = False) -> str: ...


def _generation(model: str, dimension: int) -> str:
    return digest(model, dimension, "text", "l2-f32le", "gaussian-lsh-8x12-v1")


def _prepare(conn: sqlite3.Connection, model: str) -> int:
    """Create a shadow index. Existing vectors remain searchable until promotion."""
    generation = conn.execute(
        "INSERT INTO recall_generation(model) VALUES(?) RETURNING id", (model,)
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
    """One background writer with generation guards and no detached workers."""

    def __init__(
        self, db: Database, provider: Models, config: Mapping[str, Any]
    ) -> None:
        self.db = db
        self.provider = provider
        self._batch = int(config.get("vector_batch", 16))
        self._capacity = int(config.get("storage_mb", 2048)) * 1024 * 1024
        self._lock = asyncio.Lock()
        size = int(config.get("cache_size", 256))
        ttl = int(config.get("cache_ttl", 90))
        self.documents = Cache(size, ttl)
        self.queries = Cache(size, ttl)
        self.results = Cache(size, ttl)
        self._dimension_change = ""

    def clear(self) -> None:
        """Invalidate embedding and candidate caches on policy or configuration changes."""
        self.documents.clear()
        self.queries.clear()
        self.results.clear()
        self._dimension_change = ""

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
            model and info["model"] == model and self._dimension_change != model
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
        """Advance one durable batch and back off automatically after provider errors."""
        async with self._lock:
            model = self.model()
            if not model:
                return await self.status()
            head = await self.db.read(_head)
            if head["model"] != model or self._dimension_change == model:
                self.clear()
                await self.db.write(lambda c: _prepare(c, model), changed=False)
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
                        (self._batch,),
                    )
                ]
            )
            if rows:
                rows = [
                    row for row in rows if row["persona_id"] == rows[0]["persona_id"]
                ]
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
            (version, gen, model, row["audience"], digest(row["text"])) for row in rows
        ]
        found = {key: self.documents.get(key) for key in keys}
        new = {
            key: row["text"]
            for key, row in zip(keys, rows, strict=True)
            if found[key] is None
        }
        try:
            if new:
                values = await self.provider.embed(
                    list(new.values()), query=False, persona_id=rows[0]["persona_id"]
                )
                packed = await self.db.read(lambda _: normalize_batch(values, len(new)))
                found.update(zip(new, packed, strict=True))
            vectors = [found[key] for key in keys]
            if len({len(v) for v in vectors}) != 1:
                self.documents.clear()
                raise ValueError("Mixed embedding dimensions")
            codes = await self.db.read(lambda _: buckets(vectors))
        except Exception as exc:
            error = (
                "向量维度或数值无效，已安排重试"
                if isinstance(exc, (ValueError, TypeError, OverflowError))
                else "向量服务暂不可用，已安排重试"
            )
            retry_at = time.time() + min(1800, 5 * 2 ** min(10, head["failures"]))
            await self.db.write(
                lambda c: (
                    c.execute(
                        "UPDATE recall_generation SET error=?, failures=failures+1, "
                        "retry_at=? WHERE id=?",
                        (error, retry_at, gen),
                    ).rowcount
                ),
                changed=False,
            )
            return
        if epoch != self.documents.epoch or model != self.model():
            return
        if version == self.db.version:
            for key in new:
                self.documents.put(key, found[key])
        await self.db.write(
            lambda c: self._commit(c, gen, model, rows, vectors, codes), changed=False
        )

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
            _prepare(conn, model)
            return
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
        if not model or model == self._dimension_change:
            return []

        def lookup(conn: sqlite3.Connection) -> list[tuple[int, float]]:
            row = conn.execute(
                "SELECT m.owner_id,m.audience,v.vector,g.id,g.dimension,g.fingerprint "
                "FROM recall_state s JOIN recall_generation g ON s.active=g.id "
                "JOIN recall_generation t ON s.target=t.id "
                "JOIN recall_vectors v ON v.generation=g.id "
                "JOIN memories m ON m.id=v.memory_id "
                "WHERE s.slot=1 AND g.model=? AND m.id=? "
                "AND (t.model<>g.model OR t.dimension IN (0,g.dimension))",
                (model, memory_id),
            ).fetchone()
            if not row or row["fingerprint"] != _generation(model, row["dimension"]):
                return []
            where = (
                "m.owner_id=? AND m.audience=? AND m.id<>? "
                "AND m.state IN ('active','fading','dormant') "
                "AND m.valid_from<=? AND (m.valid_to IS NULL OR m.valid_to>?)",
                [row["owner_id"], row["audience"], memory_id, time.time(), time.time()],
            )
            if len(row["vector"]) != row["dimension"] * 4:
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
        if not model or model == self._dimension_change:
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
        key = (access.key, self.db.version, meta["fingerprint"], digest(query), lab)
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
                if not lab and meta["target"] == meta["id"]:
                    self._dimension_change = model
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

        result_key = (key, meta["id"], meta["indexed"], scope_key or digest(where))
        hits = await self.results.resolve(
            result_key, lambda: self.db.read(lookup), cache, "向量候选"
        )
        if not access.valid or epoch != self.queries.epoch or model != self.model():
            raise RuntimeError("Stale request")
        return hits
