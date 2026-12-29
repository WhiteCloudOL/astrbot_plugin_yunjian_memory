"""Asynchronous, deadline-bounded orchestration for all recall consumers."""

from __future__ import annotations

import asyncio
import math
import sqlite3
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from ..access import Access, Identity, digest
from ..config import DEFAULTS, recall_timeout
from ..prompts import context_header, verification_prompt
from ..write import clean, decode_response, lifecycle
from ..write.dates import local_time
from .cache import Cache
from .groups import GroupSource, group_query
from .query import _CALENDAR, Query, analyze, date_followup
from .retrieve import Hit, Paths, Records, hydrate, primary, secondary
from .selection import Candidate, conflicts, fuse, select
from .text import count_tokens, truncate_tokens
from .vectors import Models, VectorIndex

if TYPE_CHECKING:
    from ..db import Database
    from ..ledger import Ledger

type _Selection = tuple[dict[str, Any], list[Candidate], Records]


def _remaining(deadline: float) -> float:
    return max(0.0, deadline - time.perf_counter())


class RecallEngine:
    """One policy-aware pipeline shared by requests, commands, tools and simulations."""

    def __init__(
        self,
        db: Database,
        provider: Models,
        config: Mapping[str, Any],
        ledger: Ledger | None = None,
        *,
        groups: Callable[[Identity], Mapping[str, str]] | None = None,
    ) -> None:
        self.db, self.provider, self.config = db, provider, config
        self.ledger = ledger
        self._groups = groups
        self._network: set[asyncio.Task[Any]] = set()
        self._index = VectorIndex(db, provider, config)
        size = int(config.get("cache_size", 256))
        ttl = int(config.get("cache_ttl", 90))
        self._local = Cache(size, ttl)
        self._relations = Cache(size, ttl)
        self._scores = Cache(size, ttl)
        self._verified = Cache(size, ttl)

    def clear(self) -> None:
        """Invalidate all cached work and revoke in-flight read generations."""
        self._index.clear()
        for cache in (self._local, self._relations, self._scores, self._verified):
            cache.clear()

    def _release(self, task: asyncio.Task[Any]) -> None:
        self._network.discard(task)
        if not task.cancelled():
            task.exception()

    async def stop(self) -> None:
        """Cancel any outstanding provider cleanup before the database is detached."""
        tasks = tuple(self._network)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    def prune(self) -> None:
        """Expire cached entries on demand, independently of LRU eviction."""
        for cache in (
            self._local,
            self._relations,
            self._scores,
            self._verified,
            self._index.queries,
            self._index.results,
            self._index.documents,
        ):
            cache.prune()

    async def index_status(self) -> dict[str, Any]:
        """Return current model progress without invoking the provider."""
        return await self._index.status()

    async def rebuild(self) -> dict[str, Any]:
        """Start an online shadow rebuild for the configured embedding model."""
        return await self._index.rebuild()

    async def index_batch(self) -> dict[str, Any]:
        """Advance a bounded set of resumable vector batches."""
        return await self._index.index_batch()

    async def neighbors(
        self, memory_id: int, limit: int = 6
    ) -> list[tuple[int, float]]:
        """Suggest local same-owner, same-audience records for consolidation."""
        return await self._index.related(memory_id, limit)

    async def rank_library(
        self, access: Access, text: str, where: tuple[str, list[Any]]
    ) -> tuple[list[int], list[str]]:
        """Rank a filtered dashboard view without inferring a chat speaker.

        Args:
            access: Live dashboard administrator grant.
            text: Literal search input after the user opted in to embedding.
            where: Bound metadata filters produced by the library query builder.

        Returns:
            Ordered vector neighbors and any fallback notices. The caller
            intersects them with the live grant again before displaying rows.
        """
        if not access.valid or not access.admin:
            raise PermissionError
        query = clean(text)[:500]
        clause, args = where
        if not query or not await self.db.read(
            lambda c: c.execute(
                f"SELECT 1 FROM memories m WHERE {clause} LIMIT 1", args
            ).fetchone()
        ):
            return [], []
        version = self.db.version
        coverage: dict[str, bool] = {}
        try:
            async with asyncio.timeout(
                recall_timeout(self.config, mode="dense", rerank=False)
            ):
                dense = await self._index.search(
                    access, query, where, lab=True, cache={}, coverage=coverage
                )
        except TimeoutError:
            return [], ["向量检索超时，已使用本地搜索"]
        except Exception:
            return [], ["向量模型或索引暂不可用，已使用本地搜索"]
        if not access.valid or self.db.version != version:
            return [], ["检索期间数据已更新，已使用最新的本地结果"]
        notices = (
            ["向量索引尚未追平，已补充本地搜索结果"] if coverage.get("lagging") else []
        )
        return [doc for doc, similarity in dense if similarity > 0], notices

    async def search(
        self,
        access: Access,
        text: str,
        *,
        recent: Sequence[str] = (),
        budget: int | None = None,
        mode: str | None = None,
        rerank: bool | None = None,
        lab: bool = False,
        start: float | None = None,
        end: float | None = None,
        now: float | None = None,
        explicit: bool = False,
        max_tokens: int | None = None,
        retrieval_ms: int | None = None,
        deadline: float | None = None,
        speaker: bool = False,
        other_sessions: bool = False,
        group_id: str = "",
        question: str = "",
        excluded: tuple[int, ...] = (),
        summaries_only: bool = False,
        omit_echo: bool = False,
        participant: str = "",
    ) -> dict[str, Any]:
        """Retrieve authorized evidence without writing usage or strengthening facts.

        Args:
            access: Host-derived immutable authorization snapshot.
            text: Current input or requested search topic.
            recent: Authorized previous texts, oldest first, for short follow-ups.
            budget: Optional smaller budget for a tool or simulation.
            mode: auto, keyword (offline), dense, hybrid, or deep.
            rerank: Override the configured optional reranker.
            lab: Suppress normal provider statistics for simulations.
            start: Inclusive event timestamp.
            end: Exclusive event timestamp.
            now: Fixed Unix clock for reproducible evaluations.
            explicit: The caller represents an intentional recall action.
            max_tokens: Optional caller policy overriding the default hard limit.
            retrieval_ms: Local work budget.
            deadline: Absolute monotonic cutoff shared with the calling hook or tool.
            speaker: Restrict results to the authenticated actor.
            other_sessions: Search authorized sources outside this AstrBot session.
            group_id: Exact group filter for a normal, authorized search.
            question: Originating user question for a tool invocation.
            excluded: IDs shown earlier during this same event.
            summaries_only: Interpret explicit tool date bounds as event time.
            omit_echo: Remove repeated assertions individually during chat.
            participant: Exact account from a current-group OneBot mention.

        Returns:
            Final context, conservative token estimate and an authorized lab trace.
        """
        began = time.perf_counter()
        effective = (
            int(self.config.get("max_tokens", DEFAULTS["max_tokens"]))
            if max_tokens is None
            else max_tokens
        )
        if budget is not None:
            effective = min(effective, budget)
        mode = mode or str(self.config.get("mode", DEFAULTS["mode"]))
        if mode not in {"auto", "keyword", "dense", "hybrid", "deep"}:
            raise ValueError("未知检索模式")
        if rerank is None:
            rerank = bool(
                self.config.get("rerank") and self.config.get("rerank_provider")
            )
        timeout = (
            int(self.config.get("retrieval_ms", 1200))
            if retrieval_ms is None
            else retrieval_ms
        )
        when = time.time() if now is None else now
        follow = date_followup(question or text, recent) if recent else None
        if follow:
            text, question = follow[0], ""
        source = GroupSource("", text, "")
        if (
            access.valid
            and not access.admin
            and (group_id or "群" in text or "群" in question or other_sessions)
        ):
            source = group_query(
                clean(text)[:768],
                access.identity,
                self._groups(access.identity) if self._groups else {},
                recent=recent,
                question=clean(question)[:768],
                group_id=group_id,
                other_sessions=other_sessions,
            )
        target, topic, user_question, scope = source or GroupSource("", "", "")
        if follow and source and topic:
            # Resolve a possible group-only switch first, then replace the old
            # calendar window instead of concatenating two conflicting dates.
            topic = (
                _CALENDAR.sub(follow[1], topic, count=1)
                if _CALENDAR.search(topic)
                else follow[1] + " " + topic
            )
        q = analyze(
            topic if access.valid else "",
            recent=recent,
            now=when,
            limit=effective if source is not None else 0,
            explicit=explicit or bool(target or scope),
            start=start,
            end=end,
            speaker=speaker,
            other_sessions=other_sessions,
            group_id=target,
            group_scope=scope,
            # Tool-generated keywords can omit the person in the question.
            # A verified member already supplies a stricter source filter.
            user_question="" if participant else user_question or question,
            excluded=excluded,
            summaries_only=summaries_only,
            omit_echo=omit_echo,
            zone=access.zone,
        )
        if participant:
            q = replace(
                q,
                participant=participant,
                intent="群友印象",
                budget=min(q.budget, 480)
                if access.identity.platform_id == "aiocqhttp"
                and target
                and target == access.identity.group_id
                else 0,
                archive=False,
            )
        if (
            (q.speaker or q.own_reply or q.other_sessions or q.mention or q.group_only)
            and not q.words
            and not q.kinds
        ):
            mode = "keyword"
        result: dict[str, Any] = {
            "mode": mode,
            "intent": q.intent if source is not None else "待确认来源群",
            "query": q.text,
            "keywords": list(q.words),
            "budget": q.budget,
            "tokens": 0,
            "estimated": True,
            "text": "",
            "paths": {},
            "candidates": [],
            "selected": [],
            "cache": {},
            "degraded": [],
            "stages": {"意图识别": round((time.perf_counter() - began) * 1000, 3)},
        }
        interactive = deadline is not None
        if interactive and (
            source is None or q.third_party or q.named_subject or q.intent == "无需回忆"
        ):
            result["skip_fallback"] = True
        if source is None:
            result["miss_reason"] = "group_unresolved"
        elif q.group_only:
            result["group_filter"] = True
        if deadline is None:
            deadline = began + recall_timeout(
                self.config, mode=mode, rerank=rerank, local_ms=timeout
            )
        remaining = _remaining(deadline)
        # The last slice belongs to the caller's live check and temporary injection.
        if interactive:
            deadline -= min(0.05, remaining * 0.1)
        reserve = min(_remaining(deadline) * 0.3, 0.2, max(0.04, timeout / 4000))
        if q.budget and access.valid and _remaining(deadline) > 0:
            try:
                async with asyncio.timeout(max(0.0, deadline - time.perf_counter())):
                    await self._run(
                        access,
                        q,
                        mode,
                        rerank,
                        lab,
                        when,
                        now is not None,
                        deadline - reserve,
                        reserve / 2,
                        result,
                        interactive,
                        timeout / 1000,
                    )
            except TimeoutError:
                result["degraded"].append("检索超时，本轮未注入")
            except sqlite3.Error:
                result["degraded"].append("本地索引暂不可用，请检查存储")
            except RuntimeError:
                result["degraded"].append("检索任务暂不可用，本轮未注入")
        result["cache"] = dict(result["cache"])
        result["elapsed_ms"] = round((time.perf_counter() - began) * 1000, 3)
        return result

    async def _run(
        self,
        access: Access,
        q: Query,
        mode: str,
        rerank: bool,
        lab: bool,
        now: float,
        fixed_clock: bool,
        deadline: float,
        grace: float,
        result: dict[str, Any],
        interactive: bool,
        local_seconds: float,
    ) -> None:
        version, epoch = self.db.version, self._local.epoch
        cache, timings, errors = result["cache"], result["stages"], result["degraded"]
        local_key = digest(
            access.key,
            version,
            mode,
            lab,
            q.original,
            q.text,
            q.words,
            q.attribute,
            q.kinds,
            q.third_party,
            q.start,
            q.end,
            q.archive,
            q.historical,
            q.explicit,
            q.speaker,
            q.named_subject,
            q.first_person,
            q.other_sessions,
            q.group_id,
            q.group_only,
            q.other_groups,
            q.participant,
            q.own_reply,
            q.excluded,
            q.summaries_only,
            q.mention,
            now if fixed_clock else int(now // 15),
        )
        where = q.where(access, now)
        mark = time.perf_counter()

        def stamp(stage: str) -> None:
            nonlocal mark
            point = time.perf_counter()
            timings[stage] = round((point - mark) * 1000, 3)
            mark = point

        async def model_call[T](request: Callable[[], Awaitable[T]]) -> T:
            if _remaining(deadline) <= 0:
                raise TimeoutError
            if not interactive:
                async with asyncio.timeout(_remaining(deadline) + grace):
                    async with asyncio.timeout(_remaining(deadline)) as timer:
                        response = await request()
                if timer.expired() or _remaining(deadline) <= 0:
                    raise TimeoutError
                return response
            # A provider can catch CancelledError. Bound the number of ongoing
            # cleanups and never join a slow cancellation on the reply path.
            if len(self._network) >= max(
                4, int(self.config.get("model_concurrency", 2)) * 3
            ):
                raise TimeoutError

            async def invoke() -> T:
                return await request()

            task = asyncio.create_task(invoke(), name="yun-recall-online")
            self._network.add(task)
            task.add_done_callback(self._release)
            try:
                done, _ = await asyncio.wait((task,), timeout=_remaining(deadline))
                if not done or task.cancelled() or _remaining(deadline) <= 0:
                    raise TimeoutError
                return task.result()
            finally:
                if not task.done():
                    task.cancel()

        def lexical(conn: sqlite3.Connection) -> Paths | None:
            grant, params = where
            if not conn.execute(
                f"SELECT 1 FROM memories m WHERE {grant} LIMIT 1", params
            ).fetchone():
                return None
            return primary(conn, q, where, self.db.fts, access)

        def ranked(conn: sqlite3.Connection, paths: Paths) -> list[Candidate]:
            rows = hydrate(conn, q, access, now, self.config, paths)
            return fuse(q, access, now, self.config, paths, rows)

        async def expand(paths: Paths, anchors: tuple[int, ...]) -> list[Candidate]:
            details = await self._relations.resolve(
                (local_key, anchors),
                lambda: self.db.read(
                    lambda c: secondary(c, q, where, self.db.fts, access, anchors)
                ),
                cache,
                "证据与关系",
            )
            paths.update(details)
            return await self.db.read(lambda c: ranked(c, paths))

        expanded = False
        async with asyncio.timeout(local_seconds):
            primary_paths = await self._local.resolve(
                local_key, lambda: self.db.read(lexical), cache, "本地候选"
            )
            if primary_paths is None:
                result["miss_reason"] = (
                    "no_matching_source" if q.group_only else "no_visible_memory"
                )
                return
            local_paths = dict(primary_paths)
            local_candidates = await self.db.read(lambda c: ranked(c, local_paths))
            stamp("本地检索")
            # Prepare summaries and historical versions for comparisons before
            # a slow model can use the time left for optional online work.
            if interactive and mode != "dense" and (q.raw or q.complex or q.compare):
                local_candidates = await expand(
                    local_paths,
                    tuple(c.doc for c in local_candidates if not c.reason)[:6],
                )
                expanded = True
                stamp("证据复核")
        if not access.valid or epoch != self._local.epoch:
            return
        paths = dict(local_paths)
        candidates = local_candidates
        precise = not (q.complex or q.raw) and (
            (
                q.attribute
                and not q.specific
                and any(hit.score == 1 for hit in paths.get("事实", ()))
            )
            or (
                paths.get("全文")
                and (q.anchors or any(ch.isdigit() for word in q.words for ch in word))
            )
        )
        use_vectors = mode != "keyword" and (
            mode != "auto"
            or (not precise and (q.personal or q.raw or q.kinds or q.complex))
        )
        if use_vectors:
            try:
                if self._index.model():
                    coverage: dict[str, bool] = {}
                    dense = await model_call(
                        lambda: self._index.search(
                            access,
                            q.text,
                            where,
                            lab=lab,
                            cache=cache,
                            scope_key=local_key,
                            coverage=coverage,
                        )
                    )
                    if mode == "dense":
                        if not dense:
                            errors.append("向量未命中，已补充本地候选")
                        elif coverage.get("lagging"):
                            errors.append("向量索引尚未追平，已补充本地候选")
                        else:
                            paths = {}
                    paths["语义"] = tuple(Hit(doc, score) for doc, score in dense)
                elif mode == "dense" or self.config.get("embedding_provider"):
                    errors.append("向量模型不可用，已降级为本地检索")
            except TimeoutError:
                errors.append("向量检索超时，已降级为本地检索")
                result["online_timeout"] = True
            except Exception:
                errors.append("向量模型或索引暂不可用，已降级为本地检索")
            stamp("向量检索")
        if paths.get("语义"):
            candidates = await self.db.read(lambda c: ranked(c, paths))
        stamp("权限与融合")
        available = [c for c in candidates if not c.reason]
        close_semantic = (
            mode == "deep"
            and len(available) > 1
            and available[0].semantic
            and available[1].semantic
            and available[0].score - available[1].score < 0.12
        )
        risk = (
            q.raw
            or q.complex
            or close_semantic
            or bool(conflicts(candidates))
            or (not available and (q.explicit or q.historical or bool(q.kinds)))
        )
        if (
            mode != "dense"
            and risk
            and (not expanded or paths.get("语义"))
            and _remaining(deadline) > 0
        ):
            anchors = tuple(c.doc for c in available[:6])
            candidates = await expand(paths, anchors)
            available = [c for c in candidates if not c.reason]
            stamp("证据复核")
        scores: dict[int, float] = {}
        if (
            self.ledger
            and not result.get("online_timeout")
            and available
            and (rerank or self.config.get("deep_llm"))
            and mode != "keyword"
        ):
            if not await self.ledger.verify(
                memories=tuple(c.doc for c in available[:12])
            ):
                errors.append("来源轮次已变化，本轮未注入")
                return
        reviewed: set[int] | None = None
        if (
            mode != "keyword"
            and rerank
            and not result.get("online_timeout")
            and len(available) >= 2
            and available[0].score - available[1].score < 0.24
            and _remaining(deadline) > 0
            and access.valid
            and epoch == self._local.epoch
            and version == self.db.version
        ):
            try:
                scores = await model_call(
                    lambda: self._rerank(access, q, available[:12], lab, cache)
                )
            except TimeoutError:
                result["online_timeout"] = True
                errors.append("重排序超时，保留已完成的检索结果")
            except Exception:
                errors.append("重排序不可用，保留已完成的检索结果")
            stamp("重排序")
        if (
            mode not in {"keyword", "dense"}
            and self.config.get("deep_llm")
            and not result.get("online_timeout")
            and risk
            and available
            and _remaining(deadline) > 0
            and access.valid
            and epoch == self._local.epoch
            and version == self.db.version
        ):
            try:
                reviewed = await model_call(
                    lambda: self._verify(access, q, available[:8], lab, cache)
                )
                if interactive:
                    # A valid review is final even when it kept no candidates.
                    # A partner keyword lookup must not undo that decision.
                    result["skip_fallback"] = True
            except TimeoutError:
                result["online_timeout"] = True
                errors.append("深度模型超时，保留已完成的检索结果")
            except Exception:
                errors.append("深度模型校验不可用，保留已完成的检索结果")
            stamp("模型校验")
        if not access.valid or epoch != self._local.epoch:
            errors.append("权限已变化，本轮未注入")
            return

        final_version = self.db.version
        reference = now if fixed_clock else time.time()
        header = context_header(self.config, compact=q.intent == "简短交流")

        def finish(
            conn: sqlite3.Connection,
            paths: Paths,
            proposed: list[Candidate],
            scores: dict[int, float],
            reviewed: set[int] | None,
        ) -> _Selection:
            previous = {c.doc: (c.row["uid"], c.row["revision"]) for c in proposed}
            rows = hydrate(conn, q, access, reference, self.config, paths)
            rows = {
                doc: row
                for doc, row in rows.items()
                if previous.get(doc) == (row["uid"], row["revision"])
            }
            ranked_rows = fuse(q, access, reference, self.config, paths, rows, scores)
            selected, context = select(
                q,
                ranked_rows,
                reviewed=reviewed,
                header=header,
            )
            trace = {
                name: [
                    {
                        "id": hit.doc,
                        "score": round(hit.score, 6),
                        "text": rows[hit.doc]["text"][:512],
                    }
                    for hit in hits
                    if hit.doc in rows
                    and (name != "主题词" or rows[hit.doc].get("_topics"))
                ]
                for name, hits in paths.items()
            }
            return (
                {
                    "paths": {name: hits for name, hits in trace.items() if hits},
                    "candidates": [c.explain() for c in ranked_rows],
                    "text": context,
                },
                selected,
                rows,
            )

        def authorize(conn: sqlite3.Connection) -> _Selection:
            # A late online stage cannot erase an earlier successful one. Only
            # completed stages publish paths or scores. Reauthorize them all.
            final, chosen, rows = finish(conn, paths, candidates, scores, reviewed)
            if mode == "dense" and paths.get("语义") and not chosen:
                fallback, chosen, local_rows = finish(
                    conn, local_paths, local_candidates, {}, None
                )
                fallback["paths"]["语义"] = final["paths"].get("语义", [])
                fallback["local_fallback"] = True
                return fallback, chosen, rows | local_rows
            return final, chosen, rows

        final, chosen, rows = await self.db.read(authorize)
        if final.pop("local_fallback", False):
            errors.append("语义候选未通过最终筛选，已复核本地候选")
        if (
            self.ledger
            and chosen
            and not await self.ledger.verify(memories=tuple(c.doc for c in chosen))
        ):
            errors.append("来源轮次已变化，本轮未注入")
            return
        # The wall clock can cross a validity boundary without any revision
        # change. Never promote another row after the final source check.
        if not fixed_clock:
            finished = time.time()
            hidden: set[int] = set()
            states = {}
            for doc, row in rows.items():
                state = states[doc] = lifecycle(row, finished, self.config)
                if (
                    row["valid_from"] > finished
                    or (state == "expired" and not q.historical)
                    or (state == "archived" and not q.archive)
                ):
                    hidden.add(doc)
            if hidden:
                final["candidates"] = [
                    r for r in final["candidates"] if r["id"] not in hidden
                ]
                final["paths"] = {
                    name: visible
                    for name, hits in final["paths"].items()
                    if (visible := [hit for hit in hits if hit["id"] not in hidden])
                }
            if any(c.doc in hidden or states[c.doc] != c.row["state"] for c in chosen):
                kept = [c for c in chosen if c.doc not in hidden]
                for c in kept:
                    c.row["state"] = states[c.doc]
                    c.reason = c.rendered = ""
                chosen, final["text"] = select(q, kept, header=header)
        final["selected"] = [{**c.explain(), "rendered": c.rendered} for c in chosen]
        final["tokens"] = count_tokens(final["text"])
        stamp("联合选择")
        if (
            not access.valid
            or epoch != self._local.epoch
            or final_version != self.db.version
        ):
            errors.append("记录或权限刚刚变化，本轮未注入")
            return
        result.update(final)
        if not final["selected"]:
            result["miss_reason"] = (
                "filtered" if final["candidates"] else "no_candidates"
            )

    async def _rerank(
        self,
        access: Access,
        q: Query,
        candidates: Sequence[Candidate],
        lab: bool,
        cache: dict[str, bool],
    ) -> dict[int, float]:
        fingerprint = self.provider.rerank_fingerprint()
        if not fingerprint:
            raise RuntimeError("No reranker")
        texts = [
            truncate_tokens(
                (
                    "相关话题 " + "、".join(c.row["_topics"]) + "\n"
                    if c.row.get("_topics")
                    else ""
                )
                + c.body,
                900,
            )
            for c in candidates
        ]
        key = digest(access.key, self.db.version, fingerprint, lab, q.text, texts)

        async def rerank() -> tuple[float, ...]:
            raw = await self.provider.rerank(
                q.text, texts, persona_id=access.identity.persona_id, lab=lab
            )
            if len(raw) != len(texts) or not all(
                type(v) in (int, float) and math.isfinite(v) for v in raw
            ):
                raise ValueError("Invalid rerank scores")
            return tuple(raw)

        raw = await self._scores.resolve(key, rerank, cache, "重排序")
        lo, hi = min(raw), max(raw)
        if hi == lo or not math.isfinite(hi - lo):
            return {}
        return {
            c.doc: (score - lo) / (hi - lo)
            for c, score in zip(candidates, raw, strict=True)
        }

    async def _verify(
        self,
        access: Access,
        q: Query,
        candidates: Sequence[Candidate],
        lab: bool,
        cache: dict[str, bool],
    ) -> set[int]:
        # The verifier may only remove proposed rows. Generated prose is never used.
        evidence = [
            {
                "i": i,
                "claim": truncate_tokens(c.row["text"], 360),
                **({"topics": c.row["_topics"]} if c.row.get("_topics") else {}),
                "subject": c.row["subject"],
                "subject_name": c.row.get("subject_name", ""),
                "current_speaker": not c.other_speaker,
                **(
                    {"speaker_in_scene": c.row["_speaker"]}
                    if c.row.get("_speaker")
                    else {}
                ),
                "current_session": not c.other_session,
                "state": c.row["state"],
                "kind": c.row["kind"],
                "plan_status": c.row["plan_status"],
                "event_at": local_time(c.row["event_at"], q.zone).isoformat(
                    timespec="seconds"
                ),
                "said_at": local_time(
                    c.row.get("_speaker_at", c.row["valid_from"]), q.zone
                ).isoformat(timespec="seconds"),
                "polarity": c.row["polarity"],
            }
            for i, c in enumerate(candidates)
        ]
        prompt = verification_prompt(self.config, q.text, evidence)
        if count_tokens(prompt) > 9200:
            raise ValueError("Verification budget exceeded")
        model = self.provider.deep_fingerprint()
        if not model:
            raise RuntimeError("No verification model")
        key = digest(
            access.key,
            self.db.version,
            model,
            lab,
            prompt,
            [(c.row["uid"], c.row["revision"]) for c in candidates],
        )

        async def verify() -> tuple[int, ...]:
            answer = await self.provider.deep(
                prompt, persona_id=access.identity.persona_id, lab=lab
            )
            if count_tokens(answer) > 512:
                raise ValueError("Oversized verification result")
            value = decode_response(answer)
            if (
                not isinstance(value, dict)
                or set(value) != {"keep"}
                or not isinstance(value["keep"], list)
                or not all(
                    type(i) is int and 0 <= i < len(candidates) for i in value["keep"]
                )
                or len(set(value["keep"])) != len(value["keep"])
            ):
                raise ValueError("Invalid verification result")
            return tuple(value["keep"])

        # Cache only positions, never claims. The final read revalidates live rows.
        kept = await self._verified.resolve(key, verify, cache, "模型校验")
        return {candidates[i].doc for i in kept}
