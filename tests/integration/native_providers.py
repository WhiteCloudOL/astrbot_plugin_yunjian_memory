"""Exercise native HTTP adapters entirely in memory, with no live credentials."""

import json
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import patch

import httpx
from astrbot.core.provider.sources.openai_embedding_source import (
    OpenAIEmbeddingProvider,
)
from astrbot.core.provider.sources.openai_source import ProviderOpenAIOfficial
from astrbot.core.provider.sources.vllm_rerank_source import VLLMRerankProvider


async def probe(memory) -> None:
    """Check per-call deadlines and payload limits without mutating shared clients."""
    seconds = 137
    extraction_seconds = 191
    seen = []
    oversized = False
    models = {"timeout": 3, "id": "synthetic"}
    chat = ProviderOpenAIOfficial(
        {
            **models,
            "type": "openai_chat_completion",
            "key": ["example"],
            "api_base": "https://mock.invalid/v1",
            "model": "deepseek-v4.1-flash",
            "custom_extra_body": {"max_tokens": 9000},
        },
        {},
    )
    embed = OpenAIEmbeddingProvider(
        {
            **models,
            "type": "openai_embedding",
            "embedding_api_key": "example",
            "embedding_api_base": "https://mock.invalid/v1",
            "embedding_model": "vector",
        },
        {},
    )
    ranker = VLLMRerankProvider(
        {
            **models,
            "type": "vllm_rerank",
            "rerank_model": "rank",
            "rerank_api_base": "https://mock.invalid",
        },
        {},
    )
    context = SimpleNamespace(
        get_all_embedding_providers=lambda: [embed],
        get_all_providers=lambda: [chat],
        get_all_rerank_providers=lambda: [ranker],
    )
    config = {
        **memory.config,
        "model_timeout": seconds,
        "extract_timeout": extraction_seconds,
        "daily_calls": 8,
        "extract_interval_ms": 100,
        "extract_provider": "synthetic",
        "embedding_provider": "synthetic",
        "rerank_provider": "synthetic",
        "deep_llm": True,
    }
    service = type(memory.provider)(context, memory.db, config)

    def respond(request):
        assert request.url.host == "mock.invalid"
        payload = json.loads(request.content)
        deadline = (
            extraction_seconds if payload.get("max_tokens") in (8192, 1700) else seconds
        )
        assert request.extensions["timeout"]["read"] == deadline
        if request.url.path.endswith("embeddings"):
            seen.append("embedding")
            return httpx.Response(
                200,
                json={
                    "object": "list",
                    "data": [
                        {"embedding": [0.25, 0.75], "index": 0, "object": "embedding"}
                    ],
                    "model": "vector",
                    "usage": {"prompt_tokens": 2, "total_tokens": 2},
                },
            )
        seen.append(payload["max_tokens"])
        if oversized:
            return httpx.Response(
                400,
                json={
                    "error": {
                        "code": "context_length_exceeded",
                        "message": "maximum context length exceeded",
                    }
                },
            )
        truncated = payload["max_tokens"] == 1700
        if truncated:
            assert payload["thinking"] == {"type": "enabled"}
        elif payload["max_tokens"] == 8192:
            assert payload["thinking"] == {"type": "disabled"}
            if payload["model"] == "deepseek-v4.1-flash-eco":
                system, user = payload["messages"]
                assert system == {"role": "system", "content": "固定提取规则"}
                assert user["role"] == "user" and "陶艺课" in user["content"]
        else:
            assert "thinking" not in payload
        return httpx.Response(
            200,
            json={
                "id": "local",
                "model": "chat",
                "object": "chat.completion",
                "created": 1,
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": None if truncated else "{}",
                            "reasoning_content": "pending" if truncated else None,
                        },
                        "index": 0,
                        "finish_reason": "length" if truncated else "stop",
                    }
                ],
                "usage": {
                    "prompt_tokens": 3,
                    "completion_tokens": 1,
                    "total_tokens": 4,
                },
            },
        )

    @asynccontextmanager
    async def rerank_post(url, **kwargs):
        assert url == "https://mock.invalid/v1/rerank"
        assert kwargs["timeout"] == seconds
        seen.append("rank")

        async def read():
            return {
                "results": [
                    {"index": 1, "relevance_score": 0.9},
                    {"index": 0, "relevance_score": 0.3},
                ]
            }

        yield SimpleNamespace(raise_for_status=lambda: None, json=read)

    try:
        for source in (chat, embed):
            original = source.client
            source.client = original.with_options(
                http_client=httpx.AsyncClient(transport=httpx.MockTransport(respond))
            )
            await original.close()
        assert await service.complete("test", persona_id="demo", lab=True) == "{}"
        assert await service.deep("test", persona_id="demo", lab=True) == "{}"
        previous = service.deep_fingerprint()
        chat.set_model("deepseek-v4.1-flash-eco")
        assert previous and service.deep_fingerprint() != previous
        window = '固定提取规则\n【本窗说明与示例】\n[{"n":1,"text":"陶艺课"}]'
        assert await service.complete(window, persona_id="demo", lab=True) == "{}"
        assert await service.embed(
            ["input"], query=True, persona_id="demo", lab=True
        ) == [[0.25, 0.75]]
        assert await service.embed(
            ["input"], query=False, persona_id="demo", lab=True
        ) == [[0.25, 0.75]]
        with patch.object(type(ranker.client), "post", side_effect=rerank_post):
            assert await service.rerank(
                "test", ["a", "b"], persona_id="demo", lab=True
            ) == [0.3, 0.9]
        assert seen == [8192, 768, 8192, "embedding", "embedding", "rank"], seen
        assert chat.provider_config["custom_extra_body"] == {"max_tokens": 9000}
        custom = {"max_tokens": 1700, "thinking": {"type": "enabled"}}
        chat.provider_config["custom_extra_body"] = custom.copy()
        try:
            await service.complete("test", persona_id="demo", lab=True)
        except RuntimeError as exc:
            assert type(exc).__name__ == "OutputTruncated"
        else:
            raise AssertionError("Accepted a truncated reasoning-only response")
        assert seen[-1] == 1700
        assert chat.provider_config["custom_extra_body"] == custom
        # Native chat recovery removes the oldest user turn on overflow.
        # This structured request has only one turn, so no replay is valid.
        oversized = True
        try:
            await service.complete("oversized", persona_id="demo", lab=True)
        except RuntimeError as exc:
            assert type(exc).__name__ == "ContextLimit"
        else:
            raise AssertionError("Accepted an extraction without its evidence")
        assert len(seen) == 8 and "_handle_api_error" not in vars(chat)
        oversized = False
        assert (
            ranker.client.timeout.total
            == chat.client.timeout
            == embed.client.timeout
            == 3
        )
        try:
            await service.complete("blocked", persona_id="demo", lab=True)
        except RuntimeError as exc:
            assert "quota" in str(exc)
        else:
            raise AssertionError("Daily quota bypassed")
        print(
            "Provider SDK timeouts, token caps, reranking, quota and client isolation: OK"
        )
    finally:
        for source in (chat, embed, ranker):
            await source.terminate()
