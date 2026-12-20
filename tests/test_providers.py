"""Verify quota accounting and service isolation during provider failures."""

import asyncio
from types import SimpleNamespace

import pytest

from yun.config import DEFAULTS
from yun.providers import ProviderBackoff, Providers, token_report
from yun.write.types import OutputTruncated


async def test_background_extraction_has_its_own_response_deadline(db):
    async def slow(**kwargs):
        await asyncio.sleep(0.08)
        return SimpleNamespace(role="assistant", completion_text="{}")

    model = SimpleNamespace(
        meta=lambda: SimpleNamespace(id="slow", model="stub"), text_chat=slow
    )
    config = {
        **DEFAULTS,
        "extract_provider": "slow",
        "model_timeout": 0.02,
        "extract_timeout": 0.5,
    }
    provider = Providers(SimpleNamespace(get_all_providers=lambda: [model]), db, config)
    assert await provider.complete("window", persona_id="p") == "{}"
    with pytest.raises(TimeoutError):
        await provider.complete("query", persona_id="p", task="deep")


async def test_provider_startup_grace_and_empty_capped_responses(db):
    """Cold-start registry misses do not consume attempts, quota or requests."""
    available = []
    config = {**DEFAULTS, "extract_provider": "cold", "extract_max_tokens": 5632}
    provider = Providers(
        SimpleNamespace(get_all_providers=lambda: available), db, config
    )

    async def authorized():
        return True

    async def invoke():
        return await provider.complete("test", persona_id="p", authorized=authorized)

    with pytest.raises(ProviderBackoff):
        await invoke()
    assert not await db.read(lambda c: c.execute("SELECT 1 FROM quotas").fetchone())
    provider._startup_until = 0
    with pytest.raises(RuntimeError, match="No extraction model"):
        await invoke()

    async def limited(**kwargs):
        assert kwargs["max_tokens"] == 5632
        return SimpleNamespace(
            role="assistant",
            completion_text=None,
            usage=SimpleNamespace(input_other=154, input_cached=0, output=5632),
        )

    available.append(
        SimpleNamespace(
            meta=lambda: SimpleNamespace(id="cold", model="c"), text_chat=limited
        )
    )
    with pytest.raises(OutputTruncated):
        await invoke()
    assert await db.read(
        lambda c: tuple(
            c.execute(
                "SELECT calls,success,degraded,output FROM usage WHERE task='extract'"
            ).fetchone()
        )
    ) == (1, 0, 1, 5632)


async def test_rate_limited_provider_does_not_spend_quota_when_skipped(db):
    class Throttled(Exception):
        status_code = 429
        response = SimpleNamespace(headers={"retry-after": "120"})

    class Encoder:
        def __init__(self, name):
            self.name = name
            self.requests = 0

        def meta(self):
            return SimpleNamespace(id=self.name, model="same-model")

        async def get_embedding(self, text):
            self.requests += 1
            if self.name == "first":
                raise Throttled("opaque transport details")
            return [1.0, 0.0]

    first, second = Encoder("first"), Encoder("second")
    context = SimpleNamespace(get_all_embedding_providers=lambda: [first, second])
    config = {
        **DEFAULTS,
        "embedding_provider": "first",
        "daily_calls": 2,
        "model_concurrency": 1,
    }
    client = Providers(context, db, config)

    async def ask():
        return await client.embed(["synthetic"], query=True, persona_id="test")

    results = await asyncio.gather(ask(), ask(), ask(), return_exceptions=True)
    assert str(results[0]) == "Model request failed"
    assert all(isinstance(x, ProviderBackoff) for x in results[1:])
    assert first.requests == 1
    config["embedding_provider"] = "second"
    assert await ask() == [[1.0, 0.0]]
    with pytest.raises(RuntimeError, match="quota"):
        await ask()
    assert second.requests == 1
    assert await db.read(
        lambda c: tuple(
            c.execute("SELECT count(*),sum(calls),sum(success) FROM usage").fetchone()
        )
    ) == (2, 2, 1)


def test_unreported_provider_cache_is_not_counted_as_zero_cache_hits():
    response = SimpleNamespace(
        usage=SimpleNamespace(input_other=5, input_cached=0, output=2)
    )
    assert token_report(response) == {"input": 5, "output": 2}
    response.raw_completion = SimpleNamespace(
        usage=SimpleNamespace(prompt_tokens_details=SimpleNamespace(cached_tokens=0))
    )
    assert token_report(response) == {
        "input": 5,
        "output": 2,
        "cache_read": 0,
        "cache_miss": 5,
    }


async def test_cache_accounting_uses_reported_input_denominators_only(db):
    from yun.admin.forms import Usage
    from yun.admin.stats import usage

    service = Providers(SimpleNamespace(), db, DEFAULTS)
    for task, read, other in (("deep", 36000, 56000), ("extract", 2000, 6000)):
        report = token_report(
            SimpleNamespace(
                usage=SimpleNamespace(input_other=other, input_cached=read, output=10)
            )
        )
        await service.record(task, "a", **report)
    await service.record("deep", "a", input=777, output=4)
    await service.record("chat", "a", "rejected", input=999, output=3)
    service.defer("chat", "a", "rejected", input=999, output=3)
    assert service._counts.empty()
    assert not await db.read(
        lambda c: c.execute("SELECT 1 FROM usage WHERE task='chat'").fetchone()
    )
    await db.write(
        lambda c: (
            c.execute(
                "INSERT INTO usage(at,persona_id,task,model,input,output,cache_read,cache_miss,calls) "
                "VALUES (1,'a','chat','host-only',90000,300,90000,0,9)"
            ).rowcount
        )
    )
    await service.record("recall", "a", cache_hits=0, cache_checks=12)
    info = await db.read(lambda c: usage(c, Usage()))
    assert info["cache_rate"] == 0 and info["checks"] == 12
    assert info["provider_cache_rate"] == pytest.approx(38000 / 100000)
    assert [(r["task"], r["reported"], r["samples"]) for r in info["sources"]] == [
        ("deep", 1, 2),
        ("extract", 1, 1),
    ]
    assert (info["input"], info["output"], info["calls"]) == (100777, 24, 0)
    assert "chat" not in info["tasks"] and "host-only" not in info["models"]
    assert sum(row["input"] for row in info["trend"]) == 100777
    legacy = await db.read(lambda c: usage(c, Usage(model="host-only")))
    assert (
        not legacy["input"]
        and not legacy["trend"]
        and legacy["provider_cache_rate"] is None
    )
    only = await db.read(lambda c: usage(c, Usage(task="extract")))
    assert only["cache_rate"] is None and only["provider_cache_rate"] == pytest.approx(
        2000 / 8000
    )
    none = await db.read(lambda c: usage(c, Usage(task="recall")))
    assert none["provider_cache_rate"] is None and none["cache_read"] is None


def test_native_usage_and_vendor_details_are_not_added_twice():
    native = {"input_other": 40, "input_cached": 0, "output": 9}
    assert token_report(
        {"usage": native, "raw_completion": {"usage": {"prompt_cache_hit_tokens": 12}}}
    ) == {"input": 40, "output": 9, "cache_read": 12, "cache_miss": 28}
    native["input_cached"] = 12
    vendor = {
        "cache_creation_input_tokens": 8,
        "cache_read_input_tokens": 12,
        "input_tokens": 32,
        "output_tokens": 9,
    }
    counts = {
        "input": 52,
        "output": 9,
        "cache_read": 12,
        "cache_miss": 40,
        "cache_write": 8,
    }
    assert (
        token_report({"usage": native, "raw_completion": {"usage": vendor}}) == counts
    )
    assert token_report({"raw_completion": {"usage": vendor}}) == counts
    assert (
        token_report({"usage": {"input_other": 0, "input_cached": 0, "output": 0}})
        == {}
    )
    assert token_report(
        {
            "usage": {"input_other": 40, "input_cached": 0, "output": 7},
            "raw_completion": {
                "usage": {"prompt_tokens_details": {"cached_tokens": 71}}
            },
        }
    ) == {"input": 40, "output": 7}
