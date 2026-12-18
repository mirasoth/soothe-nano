"""Forwarding tests for the direct-call LLMClient."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import MagicMock

from pydantic import BaseModel

from soothe_nano.llm.base import LLMClient


class _Response(BaseModel):
    """Structured completion result shape."""

    answer: str


def _make_client() -> tuple[LLMClient, MagicMock]:
    """Build a client whose litellm module is a mock."""
    client = object.__new__(LLMClient)
    client.model = "test-model"
    client.embed_model = "embed-model"
    client.api_base = "http://localhost"
    client.api_key = "secret"
    client.temperature = 0.7
    litellm = MagicMock()
    client._litellm = litellm
    return client, litellm


def _completion_result(text: str) -> MagicMock:
    """Return a litellm-shaped completion result."""
    return MagicMock(choices=[MagicMock(message=MagicMock(content=text))])


def test_completion_forwards_single_model_and_temperature() -> None:
    client, litellm = _make_client()
    litellm.completion.return_value = _completion_result("hello")

    assert client.completion([{"role": "user", "content": "hi"}]) == "hello"
    kwargs = litellm.completion.call_args.kwargs
    assert kwargs["model"] == "test-model"
    assert kwargs["temperature"] == 0.7
    assert kwargs["api_base"] == "http://localhost"
    assert kwargs["api_key"] == "secret"


def test_completion_caller_overrides_forwarded_kwargs() -> None:
    client, litellm = _make_client()
    litellm.completion.return_value = _completion_result("hello")

    client.completion(
        [{"role": "user", "content": "hi"}],
        temperature=0.2,
        model="override-model",
    )
    kwargs = litellm.completion.call_args.kwargs
    assert kwargs["temperature"] == 0.2
    assert kwargs["model"] == "override-model"


def test_acompletion_forwards_single_model_and_temperature() -> None:
    client, litellm = _make_client()

    async def _fake_acompletion(**kwargs: object) -> MagicMock:
        assert kwargs["model"] == "test-model"
        assert kwargs["temperature"] == 0.3
        return _completion_result("async hello")

    litellm.acompletion = _fake_acompletion
    result = asyncio.run(client.acompletion([{"role": "user", "content": "hi"}], temperature=0.3))
    assert result == "async hello"


def test_structured_completion_forwards_single_model_and_temperature() -> None:
    client, litellm = _make_client()
    litellm.completion.return_value = _completion_result(json.dumps({"answer": "yes"}))

    result = client.structured_completion(
        [{"role": "user", "content": "hi"}], _Response, temperature=0.4
    )
    assert result == _Response(answer="yes")
    kwargs = litellm.completion.call_args.kwargs
    assert kwargs["model"] == "test-model"
    assert kwargs["temperature"] == 0.4


def test_embed_and_embed_batch_use_embed_model_once() -> None:
    client, litellm = _make_client()
    litellm.embedding.return_value = SimpleNamespace(
        data=[{"embedding": [1.0]}, {"embedding": [2.0]}]
    )

    assert client.embed("hi") == [1.0]
    kwargs = litellm.embedding.call_args.kwargs
    assert kwargs["model"] == "embed-model"
    assert kwargs["input"] == ["hi"]

    assert client.embed_batch(["a", "b"]) == [[1.0], [2.0]]
    kwargs = litellm.embedding.call_args.kwargs
    assert kwargs["model"] == "embed-model"
    assert kwargs["input"] == ["a", "b"]


def test_rerank_uses_embed_model_once() -> None:
    client, litellm = _make_client()
    litellm.rerank.return_value = SimpleNamespace(
        results=[
            SimpleNamespace(relevance_score=0.5, index=0),
            SimpleNamespace(relevance_score=0.9, index=1),
        ]
    )

    result = client.rerank("query", ["a", "b"])
    assert result == [(0.9, 1, "b"), (0.5, 0, "a")]
    kwargs = litellm.rerank.call_args.kwargs
    assert kwargs["model"] == "embed-model"
    assert kwargs["query"] == "query"
    assert kwargs["documents"] == ["a", "b"]
