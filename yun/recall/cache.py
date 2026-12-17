"""Small per-engine caches with cancellation-safe single-flight misses."""

import asyncio
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Hashable
from time import monotonic
from typing import Any, cast

_MISSING = object()


class Cache:
    """Loop-local TTL/LRU cache. Values contain IDs, scores or vectors, never prompts."""

    def __init__(self, size: int, ttl: int) -> None:
        self.size = max(1, min(size, 2048))
        self.ttl = max(1, min(ttl, 3600))
        self._entries: OrderedDict[Hashable, tuple[float, Any]] = OrderedDict()
        self._pending: dict[Hashable, asyncio.Future[Any]] = {}
        self.epoch = 0

    def clear(self) -> None:
        """Invalidate prior values and prevent in-flight operations repopulating them."""
        self.epoch += 1
        self._entries.clear()
        self._pending.clear()

    def prune(self) -> None:
        """Remove expired entries during maintenance."""
        now = monotonic()
        for key, (expires, _) in tuple(self._entries.items()):
            if expires <= now:
                del self._entries[key]

    def get(self, key: Hashable, default: Any = None) -> Any:
        """Read an unexpired value and refresh its LRU position."""
        entry = self._entries.get(key)
        if entry is None:
            return default
        if entry[0] <= monotonic():
            del self._entries[key]
            return default
        self._entries.move_to_end(key)
        return entry[1]

    def put(self, key: Hashable, value: Any) -> None:
        """Insert immutable data and bound the number of live entries."""
        self._entries[key] = (monotonic() + self.ttl, value)
        self._entries.move_to_end(key)
        if len(self._entries) > self.size:
            self._entries.popitem(last=False)

    async def resolve[T](
        self,
        key: Hashable,
        factory: Callable[[], Awaitable[T]],
        trace: dict[str, bool],
        label: str,
    ) -> T:
        """Coalesce concurrent misses without spawning detached background tasks.

        Args:
            key: Scope, data version, model and digest of the request.
            factory: Coroutine run by the first caller only.
            trace: Per-request cache diagnostics.
            label: Human-readable cache name.

        Returns:
            A shared immutable value. Failure and cancellation are not cached.
        """
        value = self.get(key, _MISSING)
        pending = self._pending.get(key)
        trace[label] = value is not _MISSING or pending is not None
        if value is not _MISSING:
            return cast(T, value)
        if pending is not None:
            return await asyncio.shield(pending)
        if len(self._pending) >= 64:
            raise RuntimeError("Too many pending retrievals")
        pending = asyncio.get_running_loop().create_future()
        self._pending[key] = pending
        try:
            task = asyncio.current_task()
            prior = task.cancelling() if task else 0
            result = await factory()
            # Some adapters swallow cancellation and return late data.
            if task and task.cancelling() > prior:
                raise asyncio.CancelledError
            if self._pending.get(key) is pending:
                self.put(key, result)
            pending.set_result(result)
            return result
        except BaseException as exc:
            # A leader's cancellation must not cancel an unrelated chat request.
            if isinstance(exc, asyncio.CancelledError):
                pending.set_exception(TimeoutError("Shared retrieval cancelled"))
            else:
                pending.set_exception(exc)
            pending.exception()
            raise
        finally:
            if self._pending.get(key) is pending:
                del self._pending[key]
