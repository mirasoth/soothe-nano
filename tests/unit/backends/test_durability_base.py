"""Tests for BasePersistStoreDurability thread index updates."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from soothe_nano.backends.durability.base import BasePersistStoreDurability
from soothe_nano.protocols.durability import ThreadMetadata


class _InMemoryStore:
    """Async KV store that yields control between load and save."""

    def __init__(self) -> None:
        self.data: dict[str, Any] = {}

    async def load(self, key: str) -> Any:
        await asyncio.sleep(0)
        return self.data.get(key)

    async def save(self, key: str, value: Any) -> None:
        await asyncio.sleep(0)
        self.data[key] = value


@pytest.mark.asyncio
async def test_concurrent_create_thread_keeps_all_ids() -> None:
    store = _InMemoryStore()
    durability = BasePersistStoreDurability(store)  # type: ignore[arg-type]

    await asyncio.gather(
        *(durability.create_thread(ThreadMetadata(), thread_id=f"t{i}") for i in range(20))
    )

    assert set(store.data["thread_index"]) == {f"t{i}" for i in range(20)}
    assert len(await durability.list_threads()) == 20
