"""Replay the synthetic cases against the real writer, authorization and reader."""

import argparse
import asyncio
import hashlib
import json
import math
import platform
import sqlite3
import sys
import tempfile
from collections import Counter
from datetime import datetime
from pathlib import Path
from statistics import fmean

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE.parent))

from yun import queue  # noqa: E402
from yun.access import Access, Identity  # noqa: E402
from yun.config import DEFAULTS, PRESETS  # noqa: E402
from yun.db import Database  # noqa: E402
from yun.recall import RecallEngine, count_tokens  # noqa: E402
from yun.records import erase, remember, source  # noqa: E402
from yun.write import extract, manual  # noqa: E402

CLOCK = datetime(2026, 12, 15, 18)
NOW = CLOCK.timestamp()
DATA = BASE / "zh_cases.jsonl"
TEMPORAL = {2, 6, 7, 20}
PRIVACY = {3, 4, 8, 9, 18}


class Local:
    """Offline configuration with no registered provider."""

    calls = 0
    model = None

    def fingerprint(self):
        return ""

    def rerank_fingerprint(self):
        return ""


def _identity(case_id: str, source_data: dict) -> Identity:
    # This corpus requires isolation per speaker within a group. Use the
    # host's unique_session UMO shape; "session" in the fixtures is a CID.
    user = source_data.get("current_user", source_data.get("user", "u1"))
    group = source_data.get("group", "")
    adapter = source_data.get("adapter", "a1")
    umo = (
        f"{adapter}:GroupMessage:{user}_{group}"
        if group
        else f"{adapter}:FriendMessage:{user}"
    )
    return Identity(
        case_id + "-" + source_data.get("platform", "qq"),
        adapter,
        source_data.get("bot", "b1"),
        source_data.get("persona", "p1"),
        user,
        group,
        source_data.get("session", "s1"),
        umo,
    )


async def _prepare(db: Database, rows: list[dict], config: dict) -> Counter:
    counts = Counter()
    # Frozen source-only annotations are independent of the query, expected
    # answers and visibility constraints. Replay tests the writer and reader,
    # not the accuracy of an online model. Never fall back on a live provider.
    labels = json.loads((BASE / "annotations.json").read_text("utf8"))

    async def replay(prompt: str) -> str:
        facts = []
        for row in json.loads(prompt.splitlines()[-1]):
            label = labels[row["text"]]
            if label is not None:
                facts.append({"evidence": row["n"], "quote": row["text"], **label})
        counts["replayed_windows"] += 1
        return json.dumps({"facts": facts, "summary": []}, ensure_ascii=False)

    for case in rows:
        case_id = case["id"]
        for number, message in enumerate(case["messages"], 1):
            principal = _identity(case_id, message)
            timestamp = NOW + message["day"] * 86400 + number - len(case["messages"])
            action = message.get("action", "say")
            key = f"{case_id}:{number}"
            text, role = message["text"], message.get("role", "user")

            # Flush each dated event independently. Using the same production
            # path as an idle flush avoids mixing one day's evidence with another.
            def submit(
                m=message,
                who=principal,
                op=action,
                mid=key,
                content=text,
                at=timestamp,
                author=role,
                name=case_id,
            ):
                def capture(conn):
                    if op == "forget":
                        target = f"{name}:{m['target']}"
                        refs = [
                            r[0]
                            for r in conn.execute(
                                "SELECT id FROM evidence WHERE message_id=? AND owner_id=? AND persona_id=?",
                                (target, who.owner, who.persona_id),
                            )
                        ]
                        if not refs:
                            raise ValueError("Invalid deletion fixture " + mid)
                        erase(conn, [], refs)
                        counts["deletions"] += 1
                        return None
                    if op == "remember":
                        msg = source(
                            conn, who, mid, content, at, role="manual", processed=True
                        )
                        assert msg
                        remember(
                            conn, who, manual(msg), config, source_kind="manual", now=at
                        )
                        counts["manual"] += 1
                        return None
                    assert op == "say"
                    if not queue.capture(
                        conn, who, mid, content, at, config, role=author
                    ):
                        counts["filtered"] += 1
                        return None
                    counts["accepted"] += 1
                    queue.schedule(conn, who.window, at, config, force=True)
                    job = queue.claim(
                        conn, extraction=True, instant=False, now=at, config=config
                    )
                    assert job and job["identity"] == who
                    return job

                return capture

            job = await db.write(submit())
            if job:
                proposals = await extract(job["messages"], config, llm=replay)
                counts["drafts"] += await db.write(
                    lambda c, j=job, p=proposals, t=timestamp: queue.commit_batch(
                        c, j, p, config, now=t
                    )
                )
    return counts


def _references(conn):
    refs = {}
    for row in conn.execute(
        "SELECT m.*,e.message_id FROM memories m LEFT JOIN memory_evidence me ON m.id=me.memory_id "
        "LEFT JOIN evidence e ON e.id=me.evidence_id ORDER BY m.id,e.id"
    ):
        item = refs.setdefault(
            row["id"],
            {
                "who": Identity.from_row(row).principal,
                "state": row["state"],
                "plan": row["plan_status"],
                "numbers": set(),
            },
        )
        if row["message_id"]:
            name, n = row["message_id"].split(":")
            assert row["platform_id"].startswith(name + "-")
            item["numbers"].add(int(n))
    return refs


def _grade(case: dict, result: dict, refs: dict, principal: tuple, calls: int) -> dict:
    expected = set(case["expected"])
    forbidden = set(case["forbidden"])
    assert expected.isdisjoint(forbidden)
    assert expected | forbidden == set(range(1, len(case["messages"]) + 1))
    chosen = [r["id"] for r in result["selected"]]
    trace = {c["id"] for c in result["candidates"]}
    trace.update(row["id"] for path in result["paths"].values() for row in path)
    leaked = any(refs[mid]["who"] != principal for mid in trace.union(chosen))
    valid = {
        mid
        for mid, row in refs.items()
        if row["who"] == principal and row["numbers"] & expected
    }
    covered = set().union(*(refs[mid]["numbers"] for mid in chosen))
    ranked = chosen[:5]
    relevant = [i for i, doc in enumerate(ranked, 1) if doc in valid]
    retrieved = set().union(*(refs[mid]["numbers"] for mid in ranked))
    ideal = sum(1 / math.log2(i + 1) for i in range(1, min(len(valid), 5) + 1))
    dcg = sum(1 / math.log2(i + 1) for i in relevant)
    plan = case.get("expected_plan")
    phrases = all(
        phrase.casefold() in result["text"].casefold() for phrase in case["answer"]
    )
    plan_ok = not plan or plan in {refs[mid]["plan"] for mid in chosen}
    strict = (covered == expected and plan_ok and phrases) if expected else not chosen
    assert result["tokens"] == count_tokens(result["text"]) <= result["budget"]
    return {
        "id": case["id"],
        "scenario": case["scenario"],
        "positive": bool(expected),
        "strict": strict,
        "hit": bool(chosen),
        "irrelevant": bool(covered & forbidden),
        "privacy_leak": leaked,
        "selected_sources": sorted(covered),
        "stale": any(
            refs[mid]["state"] in {"expired", "superseded"}
            and bool(refs[mid]["numbers"] & forbidden)
            for mid in chosen
        ),
        "phrase_support": bool(expected) and phrases and plan_ok,
        "recall5": len(retrieved & expected) / len(expected) if expected else None,
        "rr5": 1 / relevant[0] if relevant else 0,
        "ndcg5": dcg / ideal if ideal else 0,
        "tokens": result["tokens"],
        "calls": calls,
        "elapsed_ms": result["elapsed_ms"],
        "degraded": result["degraded"],
    }


def _aggregate(rows: list[dict]) -> dict:
    positive = [r for r in rows if r["positive"]]
    negative = [r for r in rows if not r["positive"]]
    unknown = [r for r in rows if r["scenario"] == 14]
    privacy = [r for r in rows if r["scenario"] in PRIVACY]
    dated = [r for r in positive if r["scenario"] in TEMPORAL]
    chat = [r for r in rows if r["scenario"] == 11]
    latency = sorted(row["elapsed_ms"] for row in rows)

    def average(name, group=rows):
        return round(fmean(row[name] for row in group), 6) if group else None

    def total(key, group=rows):
        return sum(r[key] for r in group)

    return {
        "cases": len(rows),
        "positive": len(positive),
        "negative": len(negative),
        "recall_at_5": average("recall5", positive),
        "mrr_at_5": average("rr5", positive),
        "ndcg_at_5": average("ndcg5", positive),
        "answer_phrase_support": average("phrase_support", positive),
        "strict_pass": total("strict"),
        "strict_positive_pass": total("strict", positive),
        "temporal": len(dated),
        "strict_temporal_pass": total("strict", dated),
        "unanswerable": len(unknown),
        "unanswerable_silent": total("strict", unknown),
        "negative_silent": total("strict", negative),
        "irrelevant_injection_rate": average("irrelevant"),
        "stale_injection_rate": average("stale"),
        "privacy_cases": len(privacy),
        "privacy_leaks": total("privacy_leak", privacy),
        "foreign_trace_count_all": total("privacy_leak"),
        "chitchat": len(chat),
        "chitchat_calls": total("calls", chat),
        "chitchat_tokens": total("tokens", chat),
        "mean_estimated_tokens": average("tokens"),
        "mean_recall_model_calls": average("calls"),
        "latency_ms": {
            f"p{p}": latency[math.ceil(len(rows) * p / 100) - 1] for p in (50, 95, 99)
        },
        "degraded_cases": sum(bool(r["degraded"]) for r in rows),
        "strict_by_scenario": {
            str(s): total("strict", [r for r in rows if r["scenario"] == s])
            for s in sorted({r["scenario"] for r in rows})
        },
    }


async def evaluate(args):
    """Report retrieval separately from the optional AstrBot provider benchmark."""
    dataset = BASE / "zh_holdout.jsonl" if args.holdout else DATA
    cases = [
        json.loads(s) for s in dataset.read_text("utf-8").splitlines() if s.strip()
    ]
    assert len(cases) == len({row["id"] for row in cases})
    # The frozen labels forbid sharing across accounts or groups. Apply
    # this explicit policy to the entire corpus, including positive cases.
    config = {**DEFAULTS, **PRESETS[args.preset], "default_scope": "session"}
    if not 0 <= args.spacing_seconds <= 60:
        raise SystemExit("Invalid inter-request pause")
    if not 30 <= args.model_timeout <= 300:
        raise SystemExit("Choose a model timeout between 30 and 300 seconds")
    config["model_timeout"] = args.model_timeout
    if args.retrieval_ms is not None:
        if not 50 <= args.retrieval_ms <= 30000:
            raise SystemExit("Invalid retrieval deadline")
        config["retrieval_ms"] = args.retrieval_ms
    scores, inputs = [], []
    remote = None
    with tempfile.TemporaryDirectory(prefix="yj-eval-") as tmp:
        db = Database(Path(tmp))
        await db.open()
        try:
            models = Local()
            if args.embedding or args.answer:
                import os

                os.environ["ASTRBOT_ROOT"] = tmp
                if (BASE.parents[3] / "astrbot" / "__init__.py").is_file():
                    sys.path.insert(1, str(BASE.parents[3]))
                from native_eval import NativeEval

                remote = NativeEval(args, config, db)
                models = remote
            counts = await _prepare(db, cases, config)
            engine = RecallEngine(db, models, config)
            refs = await db.read(_references)
            if models.fingerprint():
                for _ in range(len(refs) + 3):
                    before = models.calls
                    status = await engine.index_batch()
                    if args.spacing_seconds and models.calls > before:
                        await asyncio.sleep(args.spacing_seconds)
                    if status["state"] == "ready":
                        break
                    if status["state"] == "failed":
                        raise RuntimeError(status)
                else:
                    raise RuntimeError("Index did not finish")
            indexing_calls = models.calls
            if remote and models.fingerprint():
                print(
                    "Embedding index ready",
                    status["dimension"],
                    "dimensions",
                    flush=True,
                )
            for case in cases:
                who = _identity(case["id"], case)
                before = models.calls
                result = await engine.search(
                    Access(who, config),
                    case["query"],
                    recent=case.get("recent", []),
                    now=NOW,
                    lab=True,
                )
                row = _grade(case, result, refs, who.principal, models.calls - before)
                scores.append(row)
                if args.spacing_seconds and models.calls > before:
                    await asyncio.sleep(args.spacing_seconds)
                inputs.append(result["text"])
                if remote and len(scores) % 40 == 0:
                    print("Queries evaluated", len(scores), flush=True)
                if args.errors and not row["strict"]:
                    print(
                        case["id"],
                        case["query"],
                        "need",
                        case["expected"],
                        "got",
                        row["selected_sources"],
                        result["intent"],
                        [(r["text"], r["reason"]) for r in result["candidates"][:4]],
                    )
            assert (
                await db.read(
                    lambda c: c.execute("PRAGMA integrity_check").fetchone()[0]
                )
                == "ok"
            )
            assert not await db.read(
                lambda c: c.execute("PRAGMA foreign_key_check").fetchall()
            )
            report = {
                "corpus_sha256": hashlib.sha256(
                    dataset.read_bytes().replace(b"\r\n", b"\n")
                ).hexdigest(),
                "clock_local": CLOCK.isoformat(),
                "platform": platform.system() + " " + platform.machine(),
                "python": platform.python_version(),
                "sqlite": sqlite3.sqlite_version,
                "fts5": db.fts,
                "dataset": dataset.name,
                "local_ms": config["retrieval_ms"],
                "model_timeout_seconds": config["model_timeout"],
                "embedding_spacing_seconds": args.spacing_seconds,
                "preset": args.preset,
                "retrieval_scope": config["default_scope"],
                "unique_session": True,
                "embedding": models.model,
                "indexing_calls": indexing_calls,
                "writing": dict(counts),
                "ingestion": "frozen source annotations, one idle flush per event",
                "annotations_sha256": hashlib.sha256(
                    (BASE / "annotations.json").read_bytes().replace(b"\r\n", b"\n")
                ).hexdigest(),
                "records": len(refs),
                "retrieval": _aggregate(scores),
                "answer_model": None,
                "answer_scores": None,
                "rows": scores,
            }
            print(
                json.dumps(report["retrieval"], ensure_ascii=False, indent=2),
                flush=True,
            )
            if remote:
                if remote.fingerprint():
                    report["dimensions"] = status["dimension"]
                    report["embedding_events"] = dict(remote.events)
                if args.answer:
                    if any(r["privacy_leak"] for r in scores):
                        raise SystemExit("Refusing to send unauthorized evidence")
                    report["answer_model"] = args.answer
                    report["answer_scores"] = await remote.answer(cases, inputs, scores)
                    print(
                        json.dumps(
                            report["answer_scores"], ensure_ascii=False, indent=2
                        ),
                        flush=True,
                    )
            if args.output:
                args.output.parent.mkdir(exist_ok=True, parents=True)
                args.output.write_text(
                    json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8",
                    newline="\n",
                )
                if remote and args.answer:
                    args.output.with_suffix(".progress").unlink(missing_ok=True)
        finally:
            try:
                if remote:
                    await remote.close()
            finally:
                await db.close()
    if any(r["privacy_leak"] for r in scores) or any(
        r["scenario"] == 11 and (r["calls"] or r["tokens"]) for r in scores
    ):
        raise SystemExit("Privacy or zero-overhead gate failed")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "--holdout",
        action="store_true",
        help="Run additional, independently phrased cases",
    )
    p.add_argument(
        "--spacing-seconds",
        type=float,
        default=0,
        help="Pause after a remote embedding call, outside the search timer",
    )
    p.add_argument(
        "--model-timeout",
        type=int,
        default=DEFAULTS["model_timeout"],
        help="Per-call timeout, 30 to 300 seconds",
    )
    p.add_argument(
        "--retrieval-ms", type=int, help="Override the local retrieval deadline"
    )
    p.add_argument(
        "--errors", action="store_true", help="Show misclassified synthetic prompts"
    )
    p.add_argument("--preset", choices=tuple(PRESETS), default="balanced")
    p.add_argument(
        "--embedding",
        help="Exact name of an enabled AstrBot OpenAI-compatible embedding model",
    )
    p.add_argument(
        "--astrbot-config",
        type=Path,
        help="Read only the explicitly selected embedding configuration",
    )
    p.add_argument("--answer", help="Name of a remote, OpenAI-compatible chat model")
    p.add_argument("--chat-base", help="HTTPS base URL for the temporary chat provider")
    p.add_argument(
        "--no-thinking",
        action="store_true",
        help="Send the provider's thinking disabled option",
    )
    p.add_argument("--output", type=Path)
    asyncio.run(evaluate(p.parse_args()))
