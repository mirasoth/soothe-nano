"""Conformance tests for PGVectorStore query construction."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from soothe_nano.backends.vector_store.pgvector import PGVectorStore, _validated_filter_key


class _FakeCursor:
    """Minimal async cursor recording the SQL passed to execute."""

    def __init__(self, sql: str, params: Any) -> None:
        self.sql = sql
        self.params = params

    async def fetchall(self) -> list[dict[str, Any]]:
        return []


class _FakeConnection:
    """Minimal async connection recording executed SQL."""

    def __init__(self, calls: list[tuple[str, Any]]) -> None:
        self.calls = calls

    async def __aenter__(self) -> _FakeConnection:
        return self

    async def __aexit__(self, *_args: object) -> None:
        return None

    async def execute(self, sql: str, params: Any = None) -> _FakeCursor:
        self.calls.append((sql, params))
        return _FakeCursor(sql, params)


class _FakePool:
    """Minimal pool returning a recording connection."""

    def __init__(self, calls: list[tuple[str, Any]]) -> None:
        self.calls = calls

    def connection(self) -> _FakeConnection:
        return _FakeConnection(self.calls)


def _search_sql(*, distance: str, filters: dict[str, Any] | None = None) -> str:
    """Run search against a fake pool and return the generated SQL."""
    calls: list[tuple[str, Any]] = []
    store = PGVectorStore(collection="test_vectors")

    async def _fake_pool() -> _FakePool:
        return _FakePool(calls)

    store._ensure_pool = _fake_pool  # type: ignore[method-assign]
    store._distance = distance
    asyncio.run(store.search("query", [1.0, 0.0], limit=5, filters=filters))
    return calls[0][0]


def test_filter_keys_are_validated() -> None:
    assert _validated_filter_key("valid_key_1") == "valid_key_1"
    for malicious in ["x' OR '1'='1", "key; DROP TABLE t", "", "a-b", 123]:
        with pytest.raises(ValueError, match="Invalid payload filter key"):
            _validated_filter_key(malicious)


def test_search_rejects_injected_filter_key_before_sql() -> None:
    calls: list[tuple[str, Any]] = []
    store = PGVectorStore(collection="test_vectors")

    async def _fake_pool() -> _FakePool:
        return _FakePool(calls)

    store._ensure_pool = _fake_pool  # type: ignore[method-assign]

    async def _run() -> None:
        with pytest.raises(ValueError, match="Invalid payload filter key"):
            await store.search("q", [1.0], filters={"x' OR '1'='1": "v"})

    asyncio.run(_run())
    assert calls == []


def test_list_records_rejects_injected_filter_key_before_sql() -> None:
    calls: list[tuple[str, Any]] = []
    store = PGVectorStore(collection="test_vectors")

    async def _fake_pool() -> _FakePool:
        return _FakePool(calls)

    store._ensure_pool = _fake_pool  # type: ignore[method-assign]

    async def _run() -> None:
        with pytest.raises(ValueError, match="Invalid payload filter key"):
            await store.list_records(filters={"bad'key": "v"})

    asyncio.run(_run())
    assert calls == []


@pytest.mark.parametrize(
    ("distance", "operator"),
    [("cosine", "<=>"), ("l2", "<->"), ("ip", "<#>")],
)
def test_search_uses_configured_distance_operator(distance: str, operator: str) -> None:
    sql = _search_sql(distance=distance)
    assert f"embedding {operator} %s" in sql
    assert f"ORDER BY embedding {operator} %s" in sql


def test_ip_distance_uses_negative_inner_product_as_score() -> None:
    sql = _search_sql(distance="ip")
    assert "- (embedding <#> %s) as score" in sql


def test_search_uses_validated_filter_key_in_where_clause() -> None:
    sql = _search_sql(distance="cosine", filters={"kind": "doc"})
    assert "payload->>'kind' = %s" in sql
