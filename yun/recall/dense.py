"""Local cosine index with deterministic multi-probe random-hyperplane buckets."""

from __future__ import annotations

import heapq
import sqlite3
from collections import Counter
from functools import lru_cache
from typing import TYPE_CHECKING, Any

from .schema import BANDS

if TYPE_CHECKING:
    import numpy as np

_BITS = 12
_EXACT_LIMIT = 512
_MAX_CANDIDATES = 1536


def normalize_batch(values: list[list[float]], expected: int) -> list[bytes]:
    """Validate ordered provider output and encode normalized little-endian vectors.

    Args:
        values: Provider embeddings mapped to the original input positions.
        expected: Number of input documents.

    Returns:
        A vector for each document, in input order.

    Raises:
        ValueError: Count, dimension, element type or numerical validity failed.
    """
    import numpy as np

    if not isinstance(values, (list, tuple)) or len(values) != expected or not values:
        raise ValueError("Invalid embedding batch length")
    dimension = len(values[0])
    if not 1 <= dimension <= 32768:
        raise ValueError("Invalid embedding dimension")
    for vector in values:
        if (
            not isinstance(vector, (list, tuple, np.ndarray))
            or len(vector) != dimension
        ):
            raise ValueError("Inconsistent embedding dimensions")
        if isinstance(vector, np.ndarray):
            if vector.ndim != 1 or vector.dtype.kind not in "iuf":
                raise ValueError("Invalid embedding array")
        elif any(
            not isinstance(x, (float, int, np.integer, np.floating))
            or isinstance(x, bool)
            for x in vector
        ):
            raise ValueError("Non-numeric embedding element")
    matrix = np.asarray(values, dtype=np.float64)
    scale = np.max(np.abs(matrix), axis=1, keepdims=True)
    if not np.isfinite(scale).all() or (scale == 0).any():
        raise ValueError("Non-finite or empty embedding")
    # Scaling before the norm avoids overflow even for very large finite inputs.
    matrix /= scale
    matrix /= np.linalg.norm(matrix, axis=1, keepdims=True)
    return [row.tobytes() for row in matrix.astype("<f4")]


@lru_cache(maxsize=2)
def _planes(dimension: int) -> np.ndarray:
    import numpy as np

    # The matrix contains only public coefficients. No model or chat data.
    rng = np.random.Generator(np.random.PCG64(79097))
    return rng.standard_normal((BANDS * _BITS, dimension), dtype=np.float32)


def buckets(vectors: list[bytes]) -> list[tuple[int, ...]]:
    """Hash float32 vectors into independent bands for indexed candidate lookup."""
    import numpy as np

    matrix = np.frombuffer(b"".join(vectors), dtype="<f4").reshape(len(vectors), -1)
    projection = np.einsum("ij,kj->ik", matrix, _planes(matrix.shape[1]))
    bits = (projection >= 0).reshape(len(vectors), BANDS, _BITS)
    codes = (bits << np.arange(_BITS)).sum(axis=2) + (np.arange(BANDS) << _BITS)
    return [tuple(map(int, row)) for row in codes]


def neighbors(
    conn: sqlite3.Connection,
    where: tuple[str, list[Any]],
    generation: int,
    query: bytes,
) -> list[tuple[int, float]]:
    """Use exact scoring in small scopes and a bounded, ACL-filtered shortlist otherwise.

    Args:
        conn: The read snapshot used to evaluate the supplied policy.
        where: SQL predicate and parameters for authorized, valid memories.
        generation: Active index generation in that snapshot.
        query: A normalized embedding from a compatible model and dimension.

    Returns:
        Up to 32 IDs with exact cosine scores within the shortlist.
    """
    import numpy as np

    clause, args = where
    ids = [
        row[0]
        for row in conn.execute(
            f"SELECT m.id FROM memories m WHERE {clause} LIMIT ?",
            (*args, _EXACT_LIMIT + 1),
        )
    ]
    if len(ids) > _EXACT_LIMIT:
        codes = buckets([query])[0]
        counts: Counter[int] = Counter()
        sql = (
            "SELECT b.memory_id FROM recall_buckets b CROSS JOIN memories m "
            "ON m.id=b.memory_id WHERE b.generation=? AND b.code=? "
            f"AND {clause} ORDER BY b.memory_id DESC LIMIT 96"
        )
        # Probe the exact buckets first, then each Hamming-distance-one bucket.
        for mask in (0, *(1 << bit for bit in range(_BITS))):
            for code in codes:
                for (doc,) in conn.execute(sql, (generation, code ^ mask, *args)):
                    counts[doc] += 1 if mask else 2
            if len(counts) > 3 * _MAX_CANDIDATES:
                break
        ids = [doc for doc, _ in counts.most_common(_MAX_CANDIDATES)]
    vector = np.frombuffer(query, dtype="<f4")
    step = max(1, min(256, 4_194_304 // len(query)))
    scores: list[tuple[int, float]] = []
    for pos in range(0, len(ids), step):
        chunk = ids[pos : pos + step]
        marks = ",".join("?" for _ in chunk)
        rows = conn.execute(
            "SELECT memory_id,vector FROM recall_vectors WHERE generation=? "
            f"AND memory_id IN ({marks}) AND length(vector)=?",
            (generation, *chunk, len(query)),
        ).fetchall()
        if not rows:
            continue
        matrix = np.frombuffer(b"".join(row[1] for row in rows), dtype="<f4").reshape(
            len(rows), -1
        )
        cosine = np.einsum("ij,j->i", matrix, vector)
        scores.extend(
            (row[0], min(1.0, max(-1.0, float(sim))))
            for row, sim in zip(rows, cosine, strict=True)
            if np.isfinite(sim) and -1.0001 <= sim <= 1.0001
        )
    return heapq.nlargest(32, scores, key=lambda item: (item[1], item[0]))
