"""AstrBot provider selection, quotas and redacted usage accounting."""

import asyncio
import copy
import math
import re
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import AsyncExitStack, asynccontextmanager, nullcontext
from contextvars import ContextVar
from datetime import date
from functools import partial
from types import SimpleNamespace
from typing import Any

from astrbot.api import logger

from .access import digest
from .activity import ActivityLog
from .db import Database, join_critical
from .prompts import extraction_parts
from .recall.text import count_tokens
from .records import Config, insert, require_room
from .write.types import ContextLimit, OutputTruncated

foreground = ContextVar("yunjian_foreground", default=False)
active_model: ContextVar[str] = ContextVar("yunjian_chat_model", default="")
TASKS = ("recall", "extract", "embedding", "rerank", "deep", "tool")
_TYPES = {
    "llm": "get_all_providers",
    "embedding": "get_all_embedding_providers",
    "rerank": "get_all_rerank_providers",
}


async def _end_attempt(error: Exception, *_args: Any, **_kwargs: Any) -> None:
    # There is no prior conversation to trim from a structured request.
    # The extraction queue owns retries, including validation of the window.
    raise error


def token_report(response: Any) -> dict[str, int]:
    """Prefer normalized AstrBot usage and preserve only verified cache counts.

    A default zero on TokenUsage also occurs when an adapter has no cache
    statistics. Only an explicit provider field proves a reported zero.
    """

    def field(obj: Any, key: str) -> Any:
        return obj.get(key) if isinstance(obj, Mapping) else getattr(obj, key, None)

    def count(obj: Any, key: str) -> int | None:
        value = field(obj, key)
        return value if type(value) is int and 0 <= value <= 2**40 else None

    usage = field(response, "usage")
    raw = field(response, "raw_completion")
    vendor = field(raw, "usage")
    choices = field(raw, "choices")
    if vendor is None and isinstance(choices, (list, tuple)) and choices:
        vendor = field(choices[0], "usage")
    if vendor is None:
        vendor = (
            field(raw, "usage_metadata") or field(response, "usage_metadata") or usage
        )
    other = count(usage, "input_other")
    cached = count(usage, "input_cached")
    output = count(usage, "output")
    read = next(
        (
            n
            for n in (
                count(vendor, "prompt_cache_hit_tokens"),
                count(field(vendor, "prompt_tokens_details"), "cached_tokens"),
                count(field(vendor, "input_tokens_details"), "cached_tokens"),
                count(vendor, "cache_read_input_tokens"),
                count(vendor, "cached_content_token_count"),
            )
            if n is not None
        ),
        None,
    )
    written = count(vendor, "cache_creation_input_tokens")
    miss = count(vendor, "prompt_cache_miss_tokens")
    total = other + (cached or 0) if other is not None else None
    if not total:
        total = count(vendor, "prompt_tokens")
        if total is None:
            total = count(vendor, "input_tokens")
            if total is not None:
                total += (count(vendor, "cache_read_input_tokens") or 0) + (
                    written or 0
                )
        if total is None and read is not None and miss is not None:
            total = read + miss
        if total is None:
            total = count(vendor, "prompt_token_count")
            if total is not None:
                total += count(vendor, "tool_use_prompt_token_count") or 0
    if not output:
        raw_output = count(vendor, "completion_tokens")
        if raw_output is None:
            raw_output = count(vendor, "output_tokens")
        if raw_output is None:
            raw_output = count(vendor, "candidates_token_count")
            if raw_output is not None:
                raw_output += count(vendor, "thoughts_token_count") or 0
        if raw_output is not None or not (other or cached):
            output = raw_output
    if total is None or output is None or total + output == 0:
        return {}
    report = {"input": total, "output": output}
    if read is None:
        read = cached or None
    if read is None and miss is not None and miss <= total:
        read = total - miss
    if read is not None and read <= total and (miss is None or read + miss == total):
        report.update(cache_read=read, cache_miss=total - read)
    if written is not None and written <= total - (read or 0):
        report["cache_write"] = written
    return report


class ProviderBackoff(RuntimeError):
    """An upstream cooldown or exhausted quota prevented dispatch."""

    def __init__(self, message: str, delay: float = 5.0) -> None:
        super().__init__(message)
        self.delay = delay


class Providers:
    """Use only selected, live provider instances belonging to this AstrBot host."""

    def __init__(self, context: Any, db: Database, config: Config) -> None:
        self.context, self.db, self.config = context, db, config
        self.activity = ActivityLog(config["activity_log"])
        self._call_number = 0
        self._capacity = config["model_concurrency"]
        self._slots = asyncio.Condition()
        self._extract_start = asyncio.Lock()
        self._last_extraction: float | None = None
        self.last_dispatch_at: float | None = None
        self._running = self._background = self._waiting = 0
        self._counts: asyncio.Queue[
            tuple[dict[str, Any], list[tuple[str, float, int, int]]]
        ] = asyncio.Queue(256)
        self._warned: dict[str, float] = {}
        self._retry_at: dict[str, float] = {}
        # AstrBot initializes plugins before populating the provider registry.
        self._startup_until = time.monotonic() + config["model_timeout"]
        self.closed = False

    def _instances(self, kind: str) -> list[tuple[str, str, Any]]:
        result = []
        getter = getattr(self.context, _TYPES[kind], None)
        # AstrBot 4.30.0 has the registry but no Context accessor for rerankers.
        if kind == "rerank" and not getter:
            instances = self.context.provider_manager.rerank_provider_insts
        else:
            instances = getter() if getter else ()
        for item in instances:
            try:
                meta = item.meta()
                raw = getattr(item, "provider_config", {})
                name = (
                    getattr(meta, "model", None)
                    or raw.get("embedding_model")
                    or raw.get("rerank_model")
                    or raw.get("model")
                    or ""
                )
                if isinstance(meta.id, str) and isinstance(name, str):
                    result.append((meta.id, name, item))
            except (AttributeError, ValueError, TypeError, KeyError):
                continue
        return result

    def models(self) -> list[dict[str, str]]:
        """List safe selector labels; connection settings and keys never leave the host."""
        return [
            {"id": pid, "model": model, "type": kind}
            for kind in _TYPES
            for pid, model, _ in self._instances(kind)
        ]

    def _get(self, kind: str, pid: str) -> tuple[str, Any] | None:
        if pid and not self.closed:
            for key, model, provider in self._instances(kind):
                if key == pid:
                    return model, provider
        return None

    def _fingerprint(self, kind: str) -> str:
        pid = self.config[kind + "_provider"]
        found = self._get(kind, pid)
        if not found:
            return ""
        model, provider = found
        raw = getattr(provider, "provider_config", {})
        keys = (
            "type",
            "embedding_model",
            "model",
            "rerank_model",
            "embedding_dimensions",
            "embedding_dimensions_mode",
            "revision",
            "api_base",
            "base_url",
            "api_version",
            "embedding_api_base",
            "rerank_api_base",
            "embedding_model_version",
        )
        return digest(
            kind,
            pid,
            model,
            [str(raw.get(k, "")) for k in keys],
            self.config["embedding_revision"],
            self.config["query_prefix"],
            self.config["document_prefix"],
            "text",
            "cosine-l2-v1",
        )

    def fingerprint(self) -> str:
        """Identify the selected embedding space independently of output length."""
        return self._fingerprint("embedding")

    def rerank_fingerprint(self) -> str:
        """Identify the selected document scoring model."""
        return self._fingerprint("rerank")

    def deep_fingerprint(self) -> str:
        """Identify the current verification provider, including the session fallback."""
        pid = (
            self.config["deep_provider"]
            or self.config["extract_provider"]
            or active_model.get()
        )
        found = self._get("llm", pid)
        if not found:
            return ""
        model, provider = found
        raw = getattr(provider, "provider_config", {})
        return digest(
            pid,
            model,
            id(provider),
            raw.get("api_base"),
            str(raw.get("custom_extra_body")),
        )

    @asynccontextmanager
    async def _lease(self) -> AsyncIterator[None]:
        # A multi-slot host keeps one slot for chat. With a single slot,
        # interactive waiters have priority as soon as the active call exits.
        front = foreground.get()
        async with self._slots:

            def available() -> bool:
                return self._running < self._capacity and (
                    front
                    or (
                        not self._waiting
                        and self._background < max(1, self._capacity - 1)
                    )
                )

            if front and not available():
                self.activity.mark("online_wait")
            self._waiting += int(front)
            try:
                await self._slots.wait_for(available)
            finally:
                self._waiting -= int(front)
                self._slots.notify_all()
            self._running += 1
            self._background += int(not front)
        try:
            yield
        finally:
            async with self._slots:
                self._running -= 1
                self._background -= int(not front)
                self._slots.notify_all()

    def defer(
        self,
        task: str,
        persona_id: str,
        model: str = "",
        *,
        recalled: list[tuple[str, float, int, int]] | None = None,
        **values: Any,
    ) -> None:
        """Offer read-only metrics to a bounded writer without delaying injection."""
        if self.closed or task not in TASKS:
            return
        if self._counts.full():
            self.activity.mark("stats_full")
            return
        self._counts.put_nowait(
            (
                {
                    "at": time.time(),
                    "task": task,
                    "persona_id": persona_id,
                    "model": model[:256],
                    **values,
                },
                recalled or [],
            )
        )

    async def accounting(self, *, drain: bool = False) -> None:
        """Commit short batches of numeric usage and authorized recall metadata.

        Args:
            drain: On shutdown, flush the bounded backlog without awaiting new data.
        """
        while not drain or not self._counts.empty():
            batch = [await self._counts.get()]
            while len(batch) < 32 and not self._counts.empty():
                batch.append(self._counts.get_nowait())

            def flush(conn: Any, items=batch) -> None:
                require_room(conn, self.config)
                for row, selected in items:
                    insert(conn, "usage", row)
                    if selected:
                        conn.executemany(
                            "UPDATE memories SET reason=?,recalled_at=? WHERE id=? AND revision=?",
                            selected,
                        )

            try:
                # Once dequeued, the batch is invisible to shutdown's final
                # drain, including while SQLite admission is still pending.
                await join_critical(
                    asyncio.create_task(self.db.write(flush, changed=False))
                )
            except Exception as exc:
                self.warn("accounting", exc)
                if (worker := asyncio.current_task()) and worker.cancelling():
                    raise asyncio.CancelledError from exc
            finally:
                for _ in batch:
                    self._counts.task_done()

    async def record(
        self, task: str, persona_id: str, model: str = "", **values: Any
    ) -> None:
        """Persist only aggregate counts and timings. No prompt is stored."""
        if self.closed or task not in TASKS:
            return
        try:

            def append(conn: Any) -> None:
                require_room(conn, self.config)
                insert(
                    conn,
                    "usage",
                    {
                        "at": time.time(),
                        "task": task,
                        "persona_id": persona_id,
                        "model": model[:256],
                        **values,
                    },
                )

            await self.db.write(append, changed=False)
        except Exception as exc:
            self.warn("accounting", exc)

    def warn(self, stage: str, exc: BaseException) -> None:
        """Throttle by fixed stage names and suppress provider error bodies."""
        now = time.monotonic()
        if now >= self._warned.get(stage, 0):
            self._warned[stage] = now + 60
            logger.warning("YunJian %s degraded (%s)", stage, type(exc).__name__)

    async def _reserve(self, extraction: bool, until: float | None) -> bool:
        """Count a dispatch only once the caller can actually use its slot."""

        def reserve(conn: Any) -> tuple[str, str, str] | None:
            if self.closed:
                return None
            day = date.today().isoformat()
            limit = self.config["daily_calls"]
            if not conn.execute(
                "INSERT INTO quotas VALUES (?,1) ON CONFLICT(day) DO UPDATE "
                "SET calls=calls+1 WHERE ?=0 OR calls<?",
                (day, limit, limit),
            ).rowcount:
                return None
            if not extraction:
                return day, "", ""
            previous = conn.execute(
                "SELECT value FROM maintenance WHERE key='last_extract_start'"
            ).fetchone()
            stamp = str(time.time())
            conn.execute(
                "INSERT OR REPLACE INTO maintenance VALUES ('last_extract_start',?)",
                (stamp,),
            )
            return day, previous[0] if previous else "", stamp

        # A cancelled SQLite awaiter can still commit. Drain the actual write
        # before deciding whether this unstarted request needs a refund.
        pending = asyncio.create_task(self.db.write(reserve, changed=False))
        try:
            receipt = await join_critical(pending)
            if not receipt:
                return False
            if self.closed:
                raise RuntimeError("Provider suspended before dispatch")
            if until is not None and asyncio.get_running_loop().time() >= until:
                raise TimeoutError("Model deadline expired before dispatch")
        except (asyncio.CancelledError, RuntimeError, TimeoutError):
            if (
                not pending.cancelled()
                and not pending.exception()
                and (hold := pending.result())
            ):
                day, previous, stamp = hold

                def release(conn: Any) -> None:
                    conn.execute(
                        "UPDATE quotas SET calls=calls-1 WHERE day=? AND calls>0",
                        (day,),
                    )
                    if stamp and previous:
                        conn.execute(
                            "UPDATE maintenance SET value=? WHERE key='last_extract_start' AND value=?",
                            (previous, stamp),
                        )
                    elif stamp:
                        conn.execute(
                            "DELETE FROM maintenance WHERE key='last_extract_start' AND value=?",
                            (stamp,),
                        )

                await join_critical(
                    asyncio.create_task(self.db.write(release, changed=False))
                )
            raise
        return True

    async def _call(
        self,
        task: str,
        persona_id: str,
        model: str,
        predicted: int,
        run: Callable[[], Awaitable[Any]],
        *,
        lab: bool,
        provider_id: str,
        authorized: Callable[[], Awaitable[bool]] | None = None,
        output_limit: int = 0,
    ) -> Any:
        extraction = task == "extract"
        loop = asyncio.get_running_loop()
        timeout = self.config["extract_timeout" if extraction else "model_timeout"]
        async with (
            asyncio.timeout(None if extraction else timeout) as deadline,
            AsyncExitStack() as slots,
        ):
            # Pace real starts, not enqueue times. Release the gate before awaiting
            # the response, and never occupy a chat slot while waiting for it.
            async with self._extract_start if extraction else nullcontext():
                if extraction:
                    interval = self.config["extract_interval_ms"] / 1000
                    if self._last_extraction is None:
                        previous = await self.db.read(
                            lambda c: c.execute(
                                "SELECT value FROM maintenance WHERE key='last_extract_start'"
                            ).fetchone()
                        )
                        age = (
                            max(0.0, time.time() - float(previous[0]))
                            if previous
                            else interval
                        )
                        self._last_extraction = time.perf_counter() - age
                    # On Windows an event-loop timer can fire one clock tick
                    # early. Verify the elapsed time under the start lock.
                    due = self._last_extraction + interval
                    while (delay := due - time.perf_counter()) > 0:
                        if self.closed:
                            raise RuntimeError("Extraction stopped")
                        await asyncio.sleep(delay)
                await slots.enter_async_context(self._lease())
                if time.monotonic() < self._retry_at.get(provider_id, 0):
                    self.activity.debug("model skipped task=%s reason=backoff", task)
                    raise ProviderBackoff(
                        "Provider temporarily rate-limited",
                        self._retry_at[provider_id] - time.monotonic(),
                    )
                if authorized is not None and not await authorized():
                    raise PermissionError("Source lease revoked before dispatch")
                if self.closed or not await self._reserve(extraction, deadline.when()):
                    self.activity.debug(
                        "model skipped task=%s reason=%s",
                        task,
                        "closed" if self.closed else "quota",
                    )
                    if extraction and not self.closed:
                        raise ProviderBackoff("Daily quota exhausted")
                    raise RuntimeError("Model quota exhausted or provider suspended")
                if extraction:
                    self._last_extraction = time.perf_counter()
                    deadline.reschedule(loop.time() + timeout)
            self._call_number += 1
            number = self._call_number
            self.activity.debug(
                "model started task=%s call=%d estimated_input=%d timeout_s=%d lab=%s",
                task,
                number,
                predicted,
                timeout,
                "true" if lab else "false",
            )
            start = time.perf_counter()
            report: dict[str, Any] = {"estimated_input": predicted}
            outcome = "error"
            owner = asyncio.current_task()
            cancelling = owner.cancelling() if owner else 0
            try:
                try:
                    if extraction:
                        self.last_dispatch_at = time.time()
                    response = await run()
                finally:
                    # Some transports consume cancellation during their cleanup.
                    if owner and owner.cancelling() > cancelling:
                        raise asyncio.CancelledError
                until = deadline.when()
                if deadline.expired() or until is not None and loop.time() >= until:
                    raise TimeoutError("Model response arrived after the deadline")
                if task in ("extract", "deep"):
                    if getattr(response, "role", None) != "assistant" or getattr(
                        response, "tools_call_name", None
                    ):
                        raise ValueError("Invalid assistant response")
                    report = token_report(response) or report
                    raw = getattr(response, "raw_completion", None)
                    choices = (
                        raw.get("choices")
                        if isinstance(raw, Mapping)
                        else getattr(raw, "choices", None)
                    )
                    choice = (
                        choices[0]
                        if isinstance(choices, (list, tuple)) and choices
                        else raw
                    )
                    finish = (
                        choice.get("finish_reason")
                        if isinstance(choice, Mapping)
                        else getattr(choice, "finish_reason", None)
                    )
                    if finish in ("length", "max_tokens", "max_output_tokens"):
                        raise OutputTruncated("Model output limit reached")
                    text = response.completion_text
                    if text is None:
                        text = ""
                    if not isinstance(text, str) or len(text) > 65536:
                        raise ValueError("Invalid completion size")
                    if (
                        not text.strip()
                        and output_limit
                        and report.get("output", 0) >= output_limit
                    ):
                        # Some gateways omit finish_reason for reasoning-only replies.
                        raise OutputTruncated(
                            "Output allowance consumed before the answer"
                        )
                    if "output" not in report:
                        report["estimated_output"] = count_tokens(text)
                    response = text
                outcome = "ok"
                return response
            except asyncio.CancelledError:
                outcome = "timeout" if deadline.expired() else "cancelled"
                if owner and not owner.cancelling() and not deadline.expired():
                    # An adapter may replace its connection and cancel just
                    # the pending response. Keep the calling worker alive.
                    raise RuntimeError(
                        "Provider cancelled the pending response"
                    ) from None
                raise
            except OutputTruncated:
                outcome = "truncated"
                raise
            except Exception as exc:
                if isinstance(exc, TimeoutError) or any(
                    kind.__name__ in {"APITimeoutError", "TimeoutException"}
                    for kind in type(exc).__mro__
                ):
                    outcome = "timeout"
                    self.warn(task, exc)
                    raise TimeoutError("Model request timed out") from None
                if (
                    task in ("extract", "deep")
                    and getattr(exc, "status_code", getattr(exc, "status", None))
                    in (None, 400, 413, 422)
                    and (
                        getattr(exc, "code", None) == "context_length_exceeded"
                        or re.search(
                            r"context_length_exceeded|maximum context length|context length (?:limit )?exceeded",
                            str(exc)[:4096],
                            re.I,
                        )
                    )
                ):
                    outcome = "context_limit"
                    self.warn(task + "-context-limit", exc)
                    raise ContextLimit("Model context limit exceeded") from None
                if (
                    getattr(exc, "status_code", None) == 429
                    or getattr(exc, "status", None) == 429
                ):
                    outcome = "rate_limited"
                    headers = (
                        getattr(getattr(exc, "response", None), "headers", {}) or {}
                    )
                    try:
                        delay = float(headers.get("retry-after", 30))
                    except (TypeError, ValueError):
                        delay = 30
                    if not math.isfinite(delay) or delay <= 0:
                        delay = 30
                    if len(self._retry_at) >= 128 and provider_id not in self._retry_at:
                        self._retry_at.pop(next(iter(self._retry_at)))
                    self._retry_at[provider_id] = max(
                        self._retry_at.get(provider_id, 0),
                        time.monotonic() + min(3600, delay),
                    )
                    self.warn(task + "-rate-limit", exc)
                else:
                    self.warn(task, exc)
                raise RuntimeError("Model request failed") from None
            finally:
                elapsed = (time.perf_counter() - start) * 1000
                # A local accounting delay cannot turn a completed call into
                # a timeout and trigger another dispatch of the same window.
                if not deadline.expired():
                    deadline.reschedule(None)
                await slots.aclose()
                self.activity.debug(
                    "model finished task=%s call=%d outcome=%s elapsed_ms=%.1f",
                    task,
                    number,
                    outcome,
                    elapsed,
                )
                if not lab and foreground.get():
                    self.defer(
                        task,
                        persona_id,
                        model,
                        **report,
                        success=int(outcome == "ok"),
                        degraded=int(outcome != "ok"),
                        calls=1,
                        elapsed_ms=elapsed,
                    )
                elif not lab:
                    await self.record(
                        task,
                        persona_id,
                        model,
                        **report,
                        success=int(outcome == "ok"),
                        degraded=int(outcome != "ok"),
                        calls=1,
                        elapsed_ms=elapsed,
                    )

    async def complete(
        self,
        prompt: str,
        *,
        persona_id: str,
        provider: str = "",
        task: str = "extract",
        lab: bool = False,
        authorized: Callable[[], Awaitable[bool]] | None = None,
        native_options: bool = False,
    ) -> str:
        """Request a bounded JSON response without a chat session, tools or history."""
        pid = (
            (self.config["deep_provider"] if task == "deep" else "")
            or self.config["extract_provider"]
            or provider
            or active_model.get()
        )
        found = self._get("llm", pid)
        if (
            not found
            and pid
            and not self.closed
            and task == "extract"
            and authorized is not None
            and time.monotonic() < self._startup_until
        ):
            raise ProviderBackoff("Waiting for the host provider registry")
        if not found or not self.config["use_llm"] and task == "extract":
            self.activity.debug(
                "model skipped task=%s reason=%s",
                task,
                "unavailable" if not found else "disabled",
            )
            raise RuntimeError("No extraction model available")
        model, llm = found
        if len(prompt.encode("utf-8")) > (24000 if task == "deep" else 65536):
            raise ContextLimit("Extraction prompt too large")
        # Reasoning can consume the same allowance as the JSON body.
        output_limit = self.config["extract_max_tokens"] if task == "extract" else 768
        # The native OpenAI adapter reads generation options from its instance
        # config. Keep per-call limits isolated from the shared chat provider.
        raw = getattr(llm, "provider_config", {})
        system = ""
        user = prompt
        if raw.get("type") == "openai_chat_completion" and hasattr(
            getattr(llm, "client", None), "with_options"
        ):
            private = copy.copy(llm)
            if private is llm:
                raise RuntimeError("Provider cannot isolate generation options")
            llm = private
            if callable(getattr(llm, "_handle_api_error", None)):
                llm._handle_api_error = _end_attempt
            llm.client = llm.client.with_options(
                timeout=float(
                    self.config[
                        "extract_timeout" if task == "extract" else "model_timeout"
                    ]
                ),
                max_retries=0,
            )
            extra = dict(raw.get("custom_extra_body") or {})
            if task == "extract" and not native_options:
                system, user = extraction_parts(prompt)
            # DeepSeek V4 defaults to high reasoning. A window can exhaust
            # the entire allowance before emitting any JSON. Only optimize
            # this private request copy, and respect explicit host options.
            if (
                task == "extract"
                and not native_options
                and re.fullmatch(
                    r"(?:.*/)?deepseek-(?:v4(?:\.\d+)?-(?:flash(?:-eco)?|pro)|flash)(?:-\d{4,8})?",
                    str(extra.get("model") or model),
                    re.I,
                )
                and not {
                    "thinking",
                    "reasoning",
                    "reasoning_effort",
                    "enable_thinking",
                    "think",
                    "extra_body",
                    "chat_template_kwargs",
                }.intersection(extra.keys() | raw.keys())
            ):
                extra["thinking"] = {"type": "disabled"}
            field = (
                "max_completion_tokens"
                if "max_completion_tokens" in extra
                else "max_tokens"
            )
            if type(extra.get(field)) is int and extra[field] > 0:
                output_limit = min(output_limit, extra[field])
            extra[field] = output_limit
            llm.provider_config = {**raw, "custom_extra_body": extra}
        return await self._call(
            task,
            persona_id,
            model or pid,
            count_tokens(system) + count_tokens(user) if system else count_tokens(user),
            lambda: llm.text_chat(
                prompt=user,
                contexts=[],
                request_max_retries=1,
                max_tokens=output_limit,
                **({"system_prompt": system} if system else {}),
            ),
            lab=lab,
            provider_id=pid,
            authorized=authorized,
            output_limit=output_limit,
        )

    async def deep(self, prompt: str, *, persona_id: str, lab: bool = False) -> str:
        """Run at most the explicitly enabled verification step."""
        if not self.config["deep_llm"]:
            raise RuntimeError("Deep verification disabled")
        return await self.complete(prompt, persona_id=persona_id, task="deep", lab=lab)

    async def embed(
        self,
        texts: list[str],
        *,
        query: bool,
        persona_id: str,
        lab: bool = False,
    ) -> list[list[float]]:
        """Call the native ordered embedding API with model-specific prefixes."""
        pid = self.config["embedding_provider"]
        selected = self._get("embedding", pid)
        if not selected or not texts:
            self.activity.debug(
                "model skipped task=embedding reason=%s",
                "unavailable" if not selected else "empty",
            )
            raise RuntimeError("No embedding model available")
        model, provider = selected
        raw = getattr(provider, "provider_config", {})
        if raw.get("type") in {"openai_embedding", "volcengine_embedding"} and hasattr(
            getattr(provider, "client", None), "with_options"
        ):
            provider = copy.copy(provider)
            provider.client = provider.client.with_options(
                timeout=float(self.config["model_timeout"]), max_retries=0
            )
        prefix = self.config["query_prefix" if query else "document_prefix"]
        inputs = [prefix + text for text in texts]

        async def run() -> list[list[float]]:
            if query and len(inputs) == 1:
                vectors = [await provider.get_embedding(inputs[0])]
            else:
                vectors = await provider.get_embeddings(inputs)
            if len(vectors) != len(inputs):
                raise ValueError("Incomplete embedding batch")
            return vectors

        return await self._call(
            "embedding",
            persona_id,
            model or pid,
            sum(map(count_tokens, inputs)),
            run,
            lab=lab,
            provider_id=pid,
        )

    async def rerank(
        self,
        query: str,
        documents: list[str],
        *,
        persona_id: str,
        lab: bool = False,
    ) -> list[float]:
        """Restore input order and reject incomplete or ambiguous reranker responses."""
        pid = self.config["rerank_provider"]
        selected = self._get("rerank", pid)
        if not selected:
            self.activity.debug("model skipped task=rerank reason=unavailable")
            raise RuntimeError("No reranker available")
        model, provider = selected
        raw = getattr(provider, "provider_config", {})
        session = getattr(provider, "client", None)
        if (
            raw.get("type")
            in {"vllm_rerank", "tei_rerank", "bailian_rerank", "nvidia_rerank"}
            and session is not None
            and not session.closed
        ):
            # These native adapters make POST requests through one shared
            # aiohttp session. Override only this call's total timeout.
            provider = copy.copy(provider)
            provider.client = SimpleNamespace(
                closed=False,
                post=partial(session.post, timeout=float(self.config["model_timeout"])),
            )

        async def run() -> list[float]:
            rows = await provider.rerank(query, documents, top_n=len(documents))
            scores = [math.nan] * len(documents)
            for row in rows:
                if isinstance(row, Mapping):
                    idx, score = row["index"], row["relevance_score"]
                else:
                    idx, score = row.index, row.relevance_score
                if (
                    type(idx) is not int
                    or not 0 <= idx < len(scores)
                    or type(score) not in (int, float)
                    or not math.isfinite(score)
                    or math.isfinite(scores[idx])
                ):
                    raise ValueError("Invalid reranker response")
                scores[idx] = float(score)
            if not all(map(math.isfinite, scores)):
                raise ValueError("Incomplete reranker response")
            return scores

        return await self._call(
            "rerank",
            persona_id,
            model or pid,
            count_tokens(query) + sum(map(count_tokens, documents)),
            run,
            lab=lab,
            provider_id=pid,
        )
