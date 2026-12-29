"""Supervised workers independent of the number of sessions and messages."""

import asyncio
import sqlite3
import time
from typing import Any

from . import queue
from .backup import Backups
from .db import Database
from .ledger import Ledger
from .maintenance import inspect_storage, maintain
from .providers import ProviderBackoff, Providers
from .recall.schema import rebuild_text
from .records import Config, Row, WriteCounts
from .write import ExtractionStats, extract
from .write.extract import ReviewUnavailable


class Scheduler:
    """Own all persistent queue, maintenance and vector operations for one plugin."""

    def __init__(
        self,
        db: Database,
        provider: Providers,
        engine: Any,
        backups: Backups,
        config: Config,
        ledger: Ledger | None = None,
    ) -> None:
        self.db, self.provider, self.engine = db, provider, engine
        self.backups, self.config = backups, config
        self.activity = provider.activity
        self.ledger = ledger
        self._tasks: list[asyncio.Task[None]] = []
        self._signals = {
            key: asyncio.Event() for key in ("extract", "maintenance", "vector")
        }
        self._lease: dict[str, Row] = {}

    async def start(self, *, provider_changed: bool = False) -> None:
        """Rearm persistent windows, then start a bounded pool shared by both modes."""
        if self._tasks:
            return
        await self.db.write(
            lambda c: queue.prepare(
                c, self.config, time.time(), provider_changed=provider_changed
            ),
            changed=False,
        )
        workers = min(
            self.config["extract_concurrency"],
            max(1, self.config["model_concurrency"] - 1),
        )
        for index in range(workers):
            self._tasks.append(
                asyncio.create_task(
                    self._run("extract", index), name=f"yun-extract-{index}"
                )
            )
        for name in ("maintenance", "vector"):
            self._tasks.append(asyncio.create_task(self._run(name), name="yun-" + name))
        self._tasks.append(
            asyncio.create_task(self.provider.accounting(), name="yun-accounting")
        )

    def notify(self, name: str = "extract") -> None:
        """Coalesce bursts of wakeups without creating tasks."""
        self._signals[name].set()

    async def stop(self) -> None:
        """Cancel outstanding requests and release leases only after their workers finish."""
        for task in self._tasks:
            task.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
            self._tasks.clear()
            # The producer is closed before shutdown. Account for accepted
            # foreground events even if the writer had no chance to start.
            await self.provider.accounting(drain=True)

            def release(c: sqlite3.Connection) -> None:
                # The durable reservation time precedes the actual dispatch by
                # the SQLite commit delay. Preserve real spacing across reloads.
                if self.provider.last_dispatch_at is not None:
                    c.execute(
                        "UPDATE maintenance SET value=? WHERE key='last_extract_start'",
                        (str(self.provider.last_dispatch_at),),
                    )
                queue.recover(c, time.time(), self.config["extract_retries"])

            await self.db.write(release, changed=False)
        self._lease.clear()

    async def _run(self, name: str, index: int = 0) -> None:
        key = f"{name}-{index}"
        signal = self._signals[name]
        is_extract = name == "extract"

        def poll(c: sqlite3.Connection) -> tuple[Row | None, bool]:
            # A claim can discard expired or revoked rows and return no lease.
            # Only an unchanged queue is idle. Keep one claim per transaction
            # so a large backlog cannot monopolize the writer.
            before = c.total_changes
            job = queue.claim(
                c, extraction=is_extract, now=time.time(), config=self.config
            )
            return job, c.total_changes != before

        next_tick = 0.0
        while True:
            signal.clear()
            delay = 5.0
            try:
                if name == "vector":
                    if self.provider.fingerprint():
                        status = await self.engine.index_batch()
                        if status["state"] == "building" and status["pending"]:
                            delay = 0.035
                        elif status["state"] == "failed":
                            delay = 15
                    else:
                        delay = 30
                else:
                    if not is_extract and time.monotonic() >= next_tick:
                        next_tick = time.monotonic() + 15
                        await self.db.write(
                            lambda c: queue.tick(c, self.config, time.time()),
                            changed=False,
                        )
                        self.notify()
                        if self.ledger:
                            await self.ledger.verify()
                    if (
                        not is_extract
                        or self.config["auto_capture"]
                        and self.config["use_llm"]
                    ):
                        job, progressed = await self.db.write(poll, changed=False)
                        if job:
                            self._lease[key] = job
                            await self._perform(job)
                            self._lease.pop(key, None)
                        if progressed:
                            delay = 0.01
            except (Exception, asyncio.CancelledError) as exc:
                if isinstance(exc, asyncio.CancelledError):
                    worker = asyncio.current_task()
                    if worker is None or worker.cancelling():
                        raise
                category = (
                    exc.category
                    if isinstance(exc, ReviewUnavailable)
                    else type(exc).__name__
                )
                self.provider.warn(
                    "worker-"
                    + name
                    + ("-" + category if category in queue.REVIEW_ERRORS else "")
                    + (
                        "-" + exc.detail
                        if isinstance(exc, ReviewUnavailable) and exc.detail
                        else ""
                    ),
                    exc,
                )
                self.activity.mark("failed")
                delay = 1 if name == "extract" else 10
                if leased := self._lease.pop(key, None):
                    try:
                        reasons = (
                            exc.reasons if isinstance(exc, ReviewUnavailable) else {}
                        )
                        await self.db.write(
                            lambda c, j=leased, e=category, review=reasons: (
                                queue.finish(c, j, e, config=self.config, review=review)
                            ),
                            changed=False,
                        )
                    except Exception as problem:
                        self.provider.warn("lease", problem)
            try:
                async with asyncio.timeout(delay):
                    await signal.wait()
            except TimeoutError:
                pass

    async def _perform(self, job: Row) -> None:
        kind = job["kind"]
        if kind in ("extract", "instant"):
            who = job["identity"]
            started = time.perf_counter()
            stats = ExtractionStats()
            self.activity.debug(
                "extract started fragments=%d attempt=%d",
                len(job["messages"]),
                job["attempts"],
            )

            async def authorized() -> bool:
                if who.platform_id == "aiocqhttp" and self.ledger:
                    await self.ledger.flush()
                if (
                    job["linked"]
                    and self.ledger
                    and not await self.ledger.verify(job_id=job["id"])
                ):
                    return False
                return await self.db.read(
                    lambda c: queue.dispatchable(c, job, self.config)
                )

            async def generate(prompt: str) -> str:
                # Keep prior responses and chat text out of retry hints. Add
                # the correction at the end to retain the reusable prefix.
                if job["error"] in {
                    "ReviewEvidence",
                    "ReviewTruncated",
                    "ReviewSchema",
                    "ReviewJSON",
                    "ReviewEmpty",
                }:
                    prefix, sep, rows = prompt.rpartition("\n")
                    if job["error"] == "ReviewEvidence":
                        hint = (
                            "上次候选的身份、来源或格式无法确认。本次通读窗口，使用真实发言者 ID，"
                            "消息编号无法确定时可留空，按事件提炼，"
                            "保留关键人物、时间、行动和结果。"
                            '例如 {"events":[{"scene":"@{实际ID}完成了手工作品","evidence":[1]}],"facts":[]}。'
                            "不要使用示例中的占位符。"
                        )
                    elif job["error"] == "ReviewTruncated":
                        hint = "上次输出被截断。先保留证据最充分的几件事，只写必要字段，省略解释、空字段与跳过清单，确保 JSON 完整。"
                    elif (
                        job["error"] in {"ReviewJSON", "ReviewSchema"}
                        and self.config["auto_summary"]
                        and len(job["messages"]) > 1
                    ):
                        hint = '这次只给简洁事件，格式 {"events":[{"scene":"一句话概括","evidence":[1,2]}],"facts":[]}。请用本窗的 @{发言者ID} 和编号。'
                    else:
                        hint = "只输出符合格式的 JSON 对象，不要输出解释或代码围栏。"
                    prompt = (
                        prefix
                        + sep
                        + hint
                        + '没有值得记录的事实或事件时返回 {"facts":[]}\n'
                        + rows
                    )
                return await self.provider.complete(
                    prompt,
                    persona_id=who.persona_id,
                    provider=job["provider"],
                    authorized=authorized,
                    native_options=job["error"] == "ReviewProvider",
                )

            if (
                job["linked"]
                and self.ledger
                and not await self.ledger.verify(job_id=job["id"])
            ):
                self.activity.mark("revoked")
                return
            try:
                settings = self.config
                if job["error"] == "ReviewTruncated":
                    # Keep the full context, reduce output on the next
                    # scheduled attempt and never fan out into extra calls.
                    settings = {
                        **settings,
                        "extract_limit": max(
                            1,
                            settings["extract_limit"]
                            // (2 ** min(max(1, job["attempts"] - 1), 3)),
                        ),
                    }
                proposals = await extract(
                    job["messages"], settings, generate, stats=stats
                )
            except Exception as exc:
                if isinstance(exc.__cause__, ProviderBackoff):
                    self.activity.mark("provider_wait")
                    await self.db.write(
                        lambda c, wait=exc.__cause__.delay: queue.defer_unsent(
                            c, job, wait
                        ),
                        changed=False,
                    )
                    return
                self.activity.debug(
                    "extract failed fragments=%d attempt=%d model_status=%s",
                    len(job["messages"]),
                    job["attempts"],
                    stats.model_status,
                )
                raise
            if self.ledger and who.platform_id == "aiocqhttp":
                await self.ledger.flush()
            if (
                job["linked"]
                and self.ledger
                and not await self.ledger.verify(job_id=job["id"])
            ):
                self.activity.mark("revoked")
                return
            counts = WriteCounts()

            def committed() -> None:
                applied = counts.added + counts.revised + counts.merged
                unverified = len(stats.rejected)
                if unverified:
                    self.activity.mark("unverified")
                if stats.model_filtered:
                    self.activity.mark("low_score")
                if applied:
                    self.notify("vector")
                    self.activity.write(
                        "instant" if kind == "instant" else "automatic", counts
                    )
                elif not (stats.model_filtered or unverified):
                    self.activity.mark(
                        "unselected"
                        if stats.model_status == "ok" and not stats.model_facts
                        else "filtered"
                    )
                self.activity.debug(
                    "extract finished fragments=%d model_attempts=%d model_status=%s "
                    "model_facts=%d model_filtered=%d covered=%d skipped=%d reasons=%s "
                    "limited=%d proposed=%d applied=%d elapsed_ms=%.1f",
                    len(job["messages"]),
                    stats.attempts,
                    stats.model_status,
                    stats.model_facts,
                    stats.model_filtered,
                    stats.covered,
                    unverified,
                    str(dict(stats.reasons)),
                    stats.limited,
                    len(proposals),
                    applied,
                    (time.perf_counter() - started) * 1000,
                )

            await self.db.write(
                lambda c: queue.commit_batch(
                    c, job, proposals, self.config, counts=counts, stats=stats
                ),
                changed=bool(proposals),
                on_commit=committed,
            )
            return
        if kind == "backup":
            await self.backups.create()
        elif kind == "check":
            await inspect_storage(self.db, self.engine, repair=False)
        elif kind == "maintain":
            await maintain(self.db, self.engine, self.backups, self.config)
            self.notify("vector")
        elif kind == "reindex":
            await rebuild_text(self.db)
            await self.engine.rebuild()
            self.notify("vector")
        elif kind == "summarize":

            def seal(conn: sqlite3.Connection) -> bool:
                if not conn.execute(
                    "SELECT 1 FROM jobs WHERE id=? AND ticket=? AND state='running'",
                    (job["id"], job["ticket"]),
                ).fetchone():
                    return False
                if not conn.execute(
                    "SELECT 1 FROM job_reports WHERE job_id=?", (job["id"],)
                ).fetchone():
                    # A pending maintenance job from a pre-report database.
                    queue.attach_summary(conn, job["id"])
                threads = conn.execute(
                    "SELECT DISTINCT bucket FROM pending_window WHERE summary_id=? AND job_id IS NULL LIMIT 32",
                    (job["id"],),
                ).fetchall()
                if not threads:
                    queue.finish(conn, job)
                    return False
                now = time.time()
                for row in threads:
                    queue.schedule(conn, row[0], now, self.config, force=True)
                return True

            while await self.db.write(seal, changed=False):
                self.notify()
                await asyncio.sleep(0)
            self.notify()
            return
        else:
            raise ValueError("Invalid maintenance task")
        await self.db.write(lambda c: queue.finish(c, job), changed=False)
        self.activity.debug("maintenance completed (%s)", kind)
