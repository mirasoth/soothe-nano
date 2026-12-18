"""Conformance test for WeaviateVectorStore multi-filter search."""

from __future__ import annotations

import asyncio
import sys
import types
from unittest.mock import MagicMock

from soothe_nano.backends.vector_store.weaviate import WeaviateVectorStore


class _FakeFilter:
    """Minimal stand-in for weaviate.classes.query.Filter."""

    def __init__(self, name: str = "") -> None:
        self.name = name
        self.children: list[_FakeFilter] = []

    @classmethod
    def by_property(cls, name: str) -> _FakeFilter:
        return cls(name)

    def contains_any(self, values: list[str]) -> _FakeFilter:
        self.name = f"{self.name}:{values[0]}"
        return self

    @classmethod
    def all_of(cls, conditions: list[_FakeFilter]) -> _FakeFilter:
        combined = cls("all_of")
        combined.children = conditions
        return combined


def test_search_combines_all_filters() -> None:
    """Multiple payload filters must be ANDed, not silently dropped."""
    query_module = types.ModuleType("weaviate.classes.query")
    query_module.Filter = _FakeFilter
    query_module.MetadataQuery = MagicMock(return_value=MagicMock())

    classes_module = types.ModuleType("weaviate.classes")
    classes_module.query = query_module
    weaviate_module = types.ModuleType("weaviate")
    weaviate_module.classes = classes_module

    result = MagicMock(objects=[])
    collection = MagicMock()

    async def _near_vector(**_kwargs: object) -> object:
        return result

    collection.query.near_vector = MagicMock(side_effect=_near_vector)
    client = MagicMock()
    client.collections.get = MagicMock(return_value=collection)

    store = WeaviateVectorStore(collection="Docs")
    store._client = client

    original_modules = {
        name: sys.modules.get(name)
        for name in ("weaviate", "weaviate.classes", "weaviate.classes.query")
    }
    sys.modules.update(
        {
            "weaviate": weaviate_module,
            "weaviate.classes": classes_module,
            "weaviate.classes.query": query_module,
        }
    )
    try:
        asyncio.run(
            store.search(
                "q",
                [1.0, 0.0],
                filters={"kind": "doc", "lang": "en"},
            )
        )
    finally:
        for name, module in original_modules.items():
            if module is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = module

    applied = collection.query.near_vector.call_args.kwargs["filters"]
    assert isinstance(applied, _FakeFilter)
    assert applied.name == "all_of"
    assert [child.name for child in applied.children] == [
        'payload_json:{"kind": "doc"}',
        'payload_json:{"lang": "en"}',
    ]
