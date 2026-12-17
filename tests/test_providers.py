"""Verify quota accounting and service isolation during provider failures."""

import asyncio
from types import SimpleNamespace

import pytest

from yun.config import DEFAULTS
from yun.providers import ProviderBackoff, Providers, token_report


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
