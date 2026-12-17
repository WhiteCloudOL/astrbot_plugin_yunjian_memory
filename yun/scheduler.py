"""Three supervised workers, independent of the number of sessions and messages."""

import asyncio
import sqlite3
import time
from typing import Any

from . import queue
from .backup import Backups
from .db import Database
from .maintenance import inspect_storage, maintain
from .providers import Providers
from .recall.schema import rebuild_text
from .records import Config, Row, WriteCounts
from .write import ExtractionStats, extract


class Scheduler:
    """Own all persistent queue, maintenance and vector operations for one plugin."""

    def __init__(
        self,
        db: Database,
        provider: Providers,
        engine: Any,
        backups: Backups,
        config: Config,
    ) -> None:
        self.db, self.provider, self.engine = db, provider, engine
        self.backups, self.config = backups, config
        self.activity = provider.activity
        self._tasks: list[asyncio.Task[None]] = []
        self._signals = {
            key: asyncio.Event() for key in ("extract", "maintenance", "vector")
        }
        self._lease: dict[str, Row] = {}

    def start(self) -> None:
        """Start one worker for each independent queue, once per generation."""
        if not self._tasks:
            self._tasks = [
                asyncio.create_task(self._run(name), name=f"yun-{name}")
                for name in self._signals
            ]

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
            await self.db.write(
                lambda c: (
                    c.execute(
                        "UPDATE jobs SET state='pending',ready_at=?,ticket='',attempts=max(attempts-1,0) "
                        "WHERE state='running'",
                        (time.time(),),
                    ).rowcount
                ),
                changed=False,
            )
        self._lease.clear()

    async def _run(self, name: str) -> None:
        signal = self._signals[name]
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
                    is_extract = name == "extract"
                    if not is_extract and time.monotonic() >= next_tick:
                        next_tick = time.monotonic() + 15
                        await self.db.write(
                            lambda c: queue.tick(c, self.config, time.time()),
                            changed=False,
                        )
                        self.notify()
                    if not is_extract or self.config["auto_capture"]:
                        job = await self.db.write(
                            lambda c, active=is_extract: queue.claim(
                                c, extraction=active, now=time.time()
                            ),
                            changed=False,
                        )
                        if job:
                            self._lease[name] = job
                            await self._perform(job)
                            self._lease.pop(name, None)
                            delay = 0.01
            except Exception as exc:
                self.provider.warn("worker-" + name, exc)
                delay = 10
                if leased := self._lease.pop(name, None):
                    try:
                        category = type(exc).__name__
                        await self.db.write(
                            lambda c, j=leased, e=category: queue.finish(c, j, e),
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
        if kind == "extract":
            who = job["identity"]
            started = time.perf_counter()
            stats = ExtractionStats()
            self.activity.debug(
                "extract started fragments=%d attempt=%d",
                len(job["messages"]),
                job["attempts"],
            )

            async def generate(prompt: str) -> str:
                return await self.provider.complete(
                    prompt, persona_id=who.persona_id, provider=job["provider"]
                )

            if not who.permitted(self.config):
                proposals = []
            else:
                async with asyncio.timeout(2 * self.config["model_timeout"] + 5):
                    proposals = await extract(
                        job["messages"],
                        self.config,
                        generate if self.config["use_llm"] else None,
                        stats=stats,
                    )
            counts = WriteCounts()
            applied = await self.db.write(
                lambda c: queue.commit_batch(
                    c, job, proposals, self.config, counts=counts
                )
            )
            self.notify("vector")
            self.activity.write("automatic", counts)
            self.activity.debug(
                "extract finished fragments=%d local=%d model_attempts=%d model_status=%s "
                "model_facts=%d model_filtered=%d proposed=%d applied=%d elapsed_ms=%.1f",
                len(job["messages"]),
                stats.local,
                stats.attempts,
                stats.model_status,
                stats.model_facts,
                stats.model_filtered,
                len(proposals),
                applied,
                (time.perf_counter() - started) * 1000,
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
            if not self.config["auto_capture"]:
                raise ValueError("Automatic capture disabled")

            def seal(conn: sqlite3.Connection) -> int:
                now = time.time()
                threads = conn.execute(
                    "SELECT thread FROM buffers ORDER BY ready_at LIMIT 32"
                ).fetchall()
                return sum(
                    queue.schedule(conn, row[0], now, self.config, force=True)
                    for row in threads
                )

            while await self.db.write(seal, changed=False):
                self.notify()
                await asyncio.sleep(0)
        else:
            raise ValueError("Invalid maintenance task")
        await self.db.write(lambda c: queue.finish(c, job), changed=False)
        self.activity.debug("maintenance completed (%s)", kind)
