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
_EXACT_BYTES = 16 * 1024 * 1024
_MAX_CANDIDATES = 1536
_PROBES_PER_BAND = 96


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
    if not isinstance(values[0], (list, tuple, np.ndarray)) or (
        isinstance(values[0], np.ndarray) and values[0].ndim != 1
    ):
        raise ValueError("Invalid embedding vector")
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


def unit_rows(matrix: np.ndarray) -> np.ndarray:
    """Validate stored normalized vectors before treating a dot product as cosine.

    Args:
        matrix: Rows decoded from little-endian float32 vectors.

    Returns:
        A boolean mask excluding non-finite, zero and incorrectly scaled rows.
    """
    import numpy as np

    with np.errstate(over="ignore", invalid="ignore"):
        return np.abs(np.einsum("ij,ij->i", matrix, matrix) - 1) <= 0.0001


@lru_cache(maxsize=2)
def _planes(dimension: int) -> np.ndarray:
    import numpy as np

    # The matrix contains only public coefficients. No model or chat data.
    rng = np.random.Generator(np.random.PCG64(79097))
    return rng.standard_normal((BANDS * _BITS, dimension), dtype=np.float32)


def _project(vectors: list[bytes]) -> tuple[np.ndarray, np.ndarray]:
    """Share the on-disk bit layout between indexing and query probes."""
    import numpy as np

    matrix = np.frombuffer(b"".join(vectors), dtype="<f4").reshape(len(vectors), -1)
    projections = np.einsum("ij,kj->ik", matrix, _planes(matrix.shape[1])).reshape(
        len(vectors), BANDS, _BITS
    )
    codes = ((projections >= 0) << np.arange(_BITS)).sum(axis=2) + (
        np.arange(BANDS) << _BITS
    )
    return codes, projections


def buckets(vectors: list[bytes]) -> list[tuple[int, ...]]:
    """Hash float32 vectors into independent bands for indexed candidate lookup."""
    codes, _ = _project(vectors)
    return [tuple(map(int, row)) for row in codes]


def _probes(query: bytes) -> np.ndarray:
    """Visit nearby buckets first when several bits lie close to a boundary."""
    import numpy as np

    codes, projections = _project([query])
    margins = np.abs(projections[0])
    # Each bit flip costs the distance to its separating plane. Accumulate
    # the subset sums in bit-mask order without materializing vector copies.
    costs = np.zeros((BANDS, 1 << _BITS), dtype=np.float32)
    for bit in range(_BITS):
        width = 1 << bit
        costs[:, width : 2 * width] = costs[:, :width] + margins[:, bit : bit + 1]
    # Always include the exact and all one-bit buckets in the first pass.
    costs[:, 0] = -2
    costs[:, 1 << np.arange(_BITS)] = -1
    masks = np.argsort(costs, axis=1, kind="stable")[:, :_PROBES_PER_BAND]
    return codes[0] ^ masks.T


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
    if (
        not isinstance(query, bytes)
        or not 4 <= len(query) <= 32768 * 4
        or len(query) % 4
    ):
        return []
    vector = np.frombuffer(query, dtype="<f4")
    if not unit_rows(vector[None, :])[0]:
        return []
    # Preserve the small-scope guarantee even for unusually wide vectors.
    # For typical dimensions, avoid an early switch to approximate search
    # when an exact pass is still inexpensive. Each chunk is bounded below.
    exact_limit = max(512, min(4096, _EXACT_BYTES // len(query)))
    ids = [
        row[0]
        for row in conn.execute(
            f"SELECT m.id FROM memories m WHERE {clause} LIMIT ?",
            (*args, exact_limit + 1),
        )
    ]
    if len(ids) > exact_limit:
        counts: Counter[int] = Counter()
        sql = (
            "SELECT b.memory_id FROM recall_buckets b CROSS JOIN memories m "
            "ON m.id=b.memory_id WHERE b.generation=? AND b.code=? "
            f"AND {clause} ORDER BY b.memory_id DESC LIMIT 96"
        )
        for rank, codes in enumerate(_probes(query)):
            weight = 4 if not rank else 2 if rank <= _BITS else 1
            for code in codes:
                for (doc,) in conn.execute(sql, (generation, int(code), *args)):
                    counts[doc] += weight
            if len(counts) > 3 * _MAX_CANDIDATES:
                break
        ids = [doc for doc, _ in counts.most_common(_MAX_CANDIDATES)]
    step = max(1, min(256, 4_194_304 // len(query)))
    scores: list[tuple[int, float]] = []
    for pos in range(0, len(ids), step):
        chunk = ids[pos : pos + step]
        marks = ",".join("?" for _ in chunk)
        rows = conn.execute(
            "SELECT memory_id,vector FROM recall_vectors WHERE generation=? "
            f"AND memory_id IN ({marks}) AND typeof(vector)='blob' AND length(vector)=?",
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
            for row, sim, valid in zip(rows, cosine, unit_rows(matrix), strict=True)
            if valid and -1.0001 <= sim <= 1.0001
        )
    return heapq.nlargest(32, scores, key=lambda item: (item[1], item[0]))
